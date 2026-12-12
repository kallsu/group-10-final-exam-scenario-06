"""PR 10 rule boundaries, deterministic arbitration and candidate history."""
from datetime import datetime, timezone
from pathlib import Path
import sys
import unittest
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend-api"))

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.routes.s06_control_routes import S06ControlRoutes
from app.services.s06_automation import S06RuleEngine, arbitrate
from app.services.s06_control_service import S06ControlError, S06ControlService


ACTOR = UUID("13000000-0000-4000-8000-000000000001")


class Identity:
    class Actor:
        actor_id = ACTOR

    def resolve_actor(self, headers):
        return self.Actor() if headers == ["Bearer authorized"] else None


class Repository:
    def __init__(self):
        self.commands = []
        self.reports = {}

    def record_command(self, payload, *, metadata=None, recorded_at=None):
        self.commands.append({"payload": dict(payload), "metadata": dict(metadata or {})})
        return True

    def command_history(self, run_id, *, device_id=None, command_event_id=None, limit=100):
        rows = []
        for item in self.commands:
            payload = item["payload"]
            if (payload["run_id"], payload["device_id"], payload["event_id"]) == (run_id, device_id, command_event_id):
                report = self.reports.get((device_id, command_event_id))
                rows.append({"command": payload["command"], "metadata": item["metadata"],
                             "report_count": int(report is not None),
                             "report_status": report["status"] if report else "awaiting_report",
                             "latest_report": report})
        return rows[:limit]


class Publisher:
    def __init__(self):
        self.published = []

    def publish(self, payload):
        self.published.append(dict(payload))
        return True


class S06RuleTests(unittest.TestCase):
    def test_environmental_rules_use_strict_thresholds(self):
        now = datetime(2026, 12, 12, 12, tzinfo=timezone.utc)
        cases = [
            ({"room_temperature": 28}, "cool", False),
            ({"room_temperature": 28.1}, "cool", True),
            ({"room_humidity": 70}, "ventilate", False),
            ({"room_humidity": 70.1}, "ventilate", True),
            ({"motion_status": False}, "turn lights on", False),
            ({"motion_status": True}, "turn lights on", True),
            ({"electricity_consumption": 1000}, "switch non-essential load off", False),
            ({"electricity_consumption": 1000.1}, "switch non-essential load off", True),
        ]
        for reading, command, expected in cases:
            with self.subTest(reading=reading):
                result = S06RuleEngine.evaluate({"SITE-01": reading}, utc_time=now)
                self.assertEqual(any(row[0] == command for row in result["SITE-01"]), expected)

    def test_utc_schedule_runs_from_nine_until_before_seventeen(self):
        for hour, minute, expected in ((8, 59, True), (9, 0, False), (16, 59, False), (17, 0, True), (17, 30, True), (18, 0, True)):
            with self.subTest(hour=hour, minute=minute):
                now = datetime(2026, 12, 12, hour, minute, tzinfo=timezone.utc)
                rows = S06RuleEngine.evaluate({"SITE-01": {}}, utc_time=now)["SITE-01"]
                self.assertEqual(any(row[2] == "outside_09_00_to_17_00_utc" for row in rows), expected)

    def test_vacancy_off_occurs_at_sixty_seconds_not_fifty_nine(self):
        now = datetime(2026, 12, 12, 12, tzinfo=timezone.utc)
        at_59 = S06RuleEngine.evaluate({"SITE-01": {}}, utc_time=now, vacancy_seconds=59)
        at_60 = S06RuleEngine.evaluate({"SITE-01": {}}, utc_time=now, vacancy_seconds=60)
        self.assertNotIn("turn lights off", [row[0] for row in at_59["SITE-01"]])
        self.assertIn("turn lights off", [row[0] for row in at_60["SITE-01"]])

    def test_safety_off_wins_independent_of_candidate_arrival_order(self):
        safety = ("switch non-essential load off", "automatic", "power_above_1000")
        manual = ("switch non-essential load on", "manual", "manual_request")
        self.assertEqual(arbitrate([safety, manual]), [safety])
        self.assertEqual(arbitrate([manual, safety]), [safety])

    def test_equal_priority_candidates_have_deterministic_reason(self):
        power = ("switch non-essential load off", "automatic", "power_above_1000")
        schedule = ("switch non-essential load off", "automatic", "outside_09_00_to_17_00_utc")
        self.assertEqual(arbitrate([power, schedule]), arbitrate([schedule, power]))

    def test_tick_publishes_only_one_when_two_safety_rules_match(self):
        repository, publisher = Repository(), Publisher()
        service = S06ControlService(
            Identity(), repository, repository, publisher, run_id="run-pr10",
            group_actor_allowlist={"GROUP-01": frozenset({ACTOR})})
        result = service.run_automation_tick(["Bearer authorized"], "GROUP-01", {
            "tick_id": "tick-both", "utc_time": "2026-12-12T18:00:00Z",
            "readings": {"SITE-01": {"electricity_consumption": 1200}},
        })
        result = service.finalize_tick(["Bearer authorized"], "GROUP-01", result["tick_id"])
        self.assertEqual(len(repository.commands), 2)
        self.assertEqual(len(publisher.published), 1)
        self.assertEqual(sum(c["selected"] for c in result["devices"][0]["candidates"]), 1)

    def test_tick_records_both_candidates_and_dispatches_only_safety_off(self):
        repository, publisher = Repository(), Publisher()
        service = S06ControlService(
            Identity(), repository, repository, publisher, run_id="run-pr10",
            group_actor_allowlist={"GROUP-01": frozenset({ACTOR})})
        result = service.run_automation_tick(["Bearer authorized"], "GROUP-01", {
            "tick_id": "tick-09", "utc_time": "2026-12-12T12:00:00Z",
            "readings": {"SITE-01": {"electricity_consumption": 1200}},
            "manual_command": "switch non-essential load on",
        })
        result = service.finalize_tick(["Bearer authorized"], "GROUP-01", result["tick_id"])
        device = result["devices"][0]
        self.assertEqual(len(repository.commands), 2)
        self.assertEqual(len(publisher.published), 1)
        self.assertEqual(publisher.published[0]["command"], "switch non-essential load off")
        self.assertEqual({row["payload"]["command"] for row in repository.commands},
                         {"switch non-essential load off", "switch non-essential load on"})
        self.assertEqual({row["metadata"]["automation"]["selected_command"]
                          for row in repository.commands}, {"switch non-essential load off"})
        self.assertEqual(sum(candidate["selected"] for candidate in device["candidates"]), 1)

    def test_tick_api_preserves_authorization_and_actual_report_flow(self):
        repository, publisher = Repository(), Publisher()
        service = S06ControlService(Identity(), repository, repository, publisher,
            run_id="run-pr10", group_actor_allowlist={"GROUP-01": frozenset({ACTOR})})
        app = FastAPI()
        app.include_router(S06ControlRoutes(service).router)
        client = TestClient(app)
        path = "/api/v1/s06/control/groups/GROUP-01/ticks"
        request = {"tick_id": "tick-api", "utc_time": "2026-12-12T12:00:00Z",
                   "readings": {"SITE-01": {"electricity_consumption": 1200}},
                   "manual_command": "switch non-essential load on"}
        self.assertEqual(client.post(path, json=request).status_code, 401)
        headers = {"Authorization": "Bearer authorized"}
        response = client.post(path, headers=headers, json=request)
        self.assertEqual(response.status_code, 202)
        self.assertEqual(publisher.published, [])
        response = client.post(path + "/tick-api/finalize", headers=headers)
        candidates = response.json()["devices"][0]["candidates"]
        winner = next(c for c in candidates if c["selected"])
        loser = next(c for c in candidates if not c["selected"])
        result_path = "/api/v1/s06/control/devices/SITE-01/commands/"
        pending = client.get(result_path + winner["command_event_id"], headers=headers).json()
        self.assertEqual(pending["report_status"], "awaiting_report")
        self.assertIsNone(pending["report"])
        lost = client.get(result_path + loser["command_event_id"], headers=headers).json()
        self.assertFalse(lost["selected"])
        self.assertEqual(lost["automation"]["selected_command"], winner["command"])
        repository.reports[("SITE-01", winner["command_event_id"])] = {
            "event_id": "actual-report", "status": "applied", "command": winner["command"]}
        actual = client.get(result_path + winner["command_event_id"], headers=headers).json()
        self.assertEqual(actual["report"]["event_id"], "actual-report")
        self.assertEqual(actual["report_status"], "applied")
        self.assertEqual(len(publisher.published), 1)

    def test_denied_tick_never_records_or_publishes(self):
        repository, publisher = Repository(), Publisher()
        service = S06ControlService(Identity(), repository, repository, publisher,
            run_id="run-pr10", group_actor_allowlist={"GROUP-01": frozenset()})
        with self.assertRaises(S06ControlError) as error:
            service.run_automation_tick(["Bearer authorized"], "GROUP-01", {
                "tick_id": "tick-denied", "utc_time": "2026-12-12T12:00:00Z",
                "readings": {"SITE-01": {"room_temperature": 31}}})
        self.assertEqual(error.exception.status, 403)
        self.assertEqual(repository.commands, [])
        self.assertEqual(publisher.published, [])


if __name__ == "__main__":
    unittest.main()

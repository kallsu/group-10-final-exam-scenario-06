"""Server authorization, group dispatch and actual PR 08 report aggregation."""
from datetime import datetime, timezone
from pathlib import Path
import sys
import unittest
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend-api"))

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.entities.personal_access import Actor
from app.routes.s06_control_routes import S06ControlRoutes
from app.services.s06_control_service import S06ControlService


AUTHORIZED = UUID("13000000-0000-4000-8000-000000000001")
OTHER = UUID("13000000-0000-4000-8000-000000000002")
COMMAND_ID = UUID("c6000000-0000-4000-8000-000000000001")
ACTUATORS = {"air_conditioner": "on", "ventilation_fan": "off",
             "lighting": "off", "smart_power_switch": "on"}


class Identity:
    def resolve_actor(self, headers):
        if headers == ["Bearer authorized"]:
            return Actor(AUTHORIZED)
        if headers == ["Bearer other"]:
            return Actor(OTHER)
        return None


class Repository:
    def __init__(self):
        self.commands = []
        self.reports = {}
        self.fail_device = None
        self.read_fails = False

    def record_command(self, payload, *, metadata=None, recorded_at=None):
        if payload["device_id"] == self.fail_device:
            raise RuntimeError("SQL details must not leave the repository")
        self.commands.append({"payload": dict(payload), "metadata": dict(metadata or {}),
                              "recorded_at": recorded_at})
        return True

    def command_history(self, run_id, *, device_id=None, command_event_id=None, limit=100):
        if self.read_fails:
            raise RuntimeError("SQL details must not leave the repository")
        rows = []
        for item in self.commands:
            command = item["payload"]
            if (command["run_id"] == run_id and command["device_id"] == device_id
                    and command["event_id"] == command_event_id):
                report = self.reports.get((device_id, command_event_id))
                rows.append({"command": command["command"], "report_count": int(report is not None),
                             "report_status": report["status"] if report else "awaiting_report",
                             "latest_report": report})
        return rows[:limit]


class Publisher:
    def __init__(self):
        self.published = []
        self.unconfirmed_device = None

    def publish(self, payload):
        self.published.append(dict(payload))
        if payload["device_id"] == self.unconfirmed_device:
            return False
        return True


class S06ControlApiTests(unittest.TestCase):
    def setUp(self):
        self.repository = Repository()
        self.publisher = Publisher()
        self.service = S06ControlService(
            Identity(), self.repository, self.repository, self.publisher,
            run_id="run-control-09",
            group_actor_allowlist={"GROUP-01": frozenset({AUTHORIZED})},
            command_id_factory=lambda: COMMAND_ID,
            utcnow=lambda: datetime(2026, 12, 11, tzinfo=timezone.utc),
        )
        app = FastAPI()
        app.include_router(S06ControlRoutes(self.service).router)
        self.client = TestClient(app)

    def headers(self, token="authorized"):
        return {"Authorization": f"Bearer {token}"}

    def test_unauthenticated_or_non_allowlisted_actor_never_records_or_publishes(self):
        path = "/api/v1/s06/control/groups/GROUP-01/commands"
        self.assertEqual(self.client.post(path, json={"command": "cool"}).status_code, 401)
        denied = self.client.post(path, headers=self.headers("other"), json={"command": "cool"})
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(self.repository.commands, [])
        self.assertEqual(self.publisher.published, [])

    def open_tick(self):
        response = self.client.post("/api/v1/s06/control/groups/GROUP-01/ticks",
            headers=self.headers(), json={"tick_id": "tick", "utc_time": "2026-12-12T12:00:00Z",
                                         "readings": {"SITE-01": {}, "SITE-02": {}}})
        self.assertEqual(response.status_code, 202)

    def test_manual_routes_cannot_dispatch_without_open_tick(self):
        for target in ("groups/GROUP-01", "devices/SITE-01"):
            path = "/api/v1/s06/control/" + target + "/commands"
            self.assertEqual(self.client.post(path, headers=self.headers(), json={"command": "cool"}).status_code, 409)
            self.assertEqual(self.client.post(path, headers=self.headers(), json={"command": "cool", "tick_id": "absent"}).status_code, 409)
        self.assertEqual(self.publisher.published, [])
        self.assertEqual(self.repository.commands, [])

    def test_group_manual_is_buffered_until_finalization(self):
        self.open_tick()
        response = self.client.post("/api/v1/s06/control/groups/GROUP-01/commands",
            headers=self.headers(), json={"command": "cool", "tick_id": "tick"})
        self.assertEqual(response.status_code, 202)
        self.assertEqual(self.publisher.published, [])
        response = self.client.post("/api/v1/s06/control/groups/GROUP-01/ticks/tick/finalize", headers=self.headers())
        self.assertEqual(response.status_code, 202)
        self.assertEqual([r["device_id"] for r in self.publisher.published], ["SITE-01", "SITE-02"])
        self.assertEqual(len(self.repository.commands), 2)
        self.assertTrue(all(r["metadata"]["selected"] for r in self.repository.commands))

    def test_single_device_targets_only_that_device(self):
        self.open_tick()
        response = self.client.post("/api/v1/s06/control/devices/SITE-01/commands",
            headers=self.headers(), json={"command": "cool", "tick_id": "tick"})
        self.assertEqual(response.status_code, 202)
        self.client.post("/api/v1/s06/control/groups/GROUP-01/ticks/tick/finalize", headers=self.headers())
        self.assertEqual([r["device_id"] for r in self.publisher.published], ["SITE-01"])

    def test_record_failure_prevents_every_publication(self):
        self.open_tick()
        self.repository.fail_device = "SITE-02"
        self.client.post("/api/v1/s06/control/groups/GROUP-01/commands",
            headers=self.headers(), json={"command": "cool", "tick_id": "tick"})
        response = self.client.post("/api/v1/s06/control/groups/GROUP-01/ticks/tick/finalize", headers=self.headers())
        self.assertEqual(response.status_code, 503)
        self.assertEqual(self.publisher.published, [])

    def test_extra_permission_fields_are_rejected(self):
        self.open_tick()
        response = self.client.post("/api/v1/s06/control/groups/GROUP-01/commands",
            headers=self.headers(), json={"command": "cool", "tick_id": "tick", "role": "admin"})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.repository.commands, [])
        self.assertEqual(self.publisher.published, [])

    def finalize_manual_group(self):
        self.open_tick()
        response = self.client.post("/api/v1/s06/control/groups/GROUP-01/commands",
            headers=self.headers(), json={"command": "cool", "tick_id": "tick"})
        self.assertEqual(response.status_code, 202)
        return self.client.post("/api/v1/s06/control/groups/GROUP-01/ticks/tick/finalize",
                                headers=self.headers())

    def test_group_read_aggregates_real_per_device_reports(self):
        self.finalize_manual_group()
        command_id = str(COMMAND_ID)
        for device_id in ("SITE-01", "SITE-02"):
            self.repository.reports[(device_id, command_id)] = {
                "event_id": f"{command_id}-state-{device_id}",
                "command_event_id": command_id,
                "command": "cool",
                "status": "applied",
                "reason": None,
                "reported_state": "on",
                "effect": {"field": "room_temperature", "value": 29, "unit": "deg C"},
                "actuators": dict(ACTUATORS),
                "reported_at": "2026-12-11T00:00:00Z",
            }
        response = self.client.get(
            f"/api/v1/s06/control/groups/GROUP-01/commands/{command_id}", headers=self.headers())
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertTrue(result["complete"])
        self.assertEqual([device["device_id"] for device in result["devices"]], ["SITE-01", "SITE-02"])
        self.assertTrue(all(device["report_status"] == "applied" for device in result["devices"]))
        self.assertTrue(all(device["report"]["actuators"] == ACTUATORS for device in result["devices"]))

    def test_missing_report_stays_awaiting_and_does_not_fabricate_state(self):
        self.finalize_manual_group()
        response = self.client.get(
            f"/api/v1/s06/control/groups/GROUP-01/commands/{str(COMMAND_ID)}", headers=self.headers())
        result = response.json()
        self.assertFalse(result["complete"])
        self.assertEqual([device["report_status"] for device in result["devices"]],
                         ["awaiting_report", "awaiting_report"])
        self.assertTrue(all(device["report"] is None for device in result["devices"]))

    def test_partial_mqtt_ack_is_explicitly_unconfirmed(self):
        self.publisher.unconfirmed_device = "SITE-02"
        response = self.finalize_manual_group()
        self.assertEqual(response.status_code, 202)
        self.assertEqual([row["candidates"][0]["dispatch_status"] for row in response.json()["devices"]],
                         ["acknowledged", "unconfirmed"])

    def test_report_read_failure_returns_safe_service_unavailable(self):
        self.finalize_manual_group()
        self.repository.read_fails = True
        response = self.client.get(
            f"/api/v1/s06/control/groups/GROUP-01/commands/{str(COMMAND_ID)}", headers=self.headers())
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("SQL details", response.text)


class S06ControlLifecycleTests(unittest.TestCase):
    def application(self, transport):
        from unittest.mock import Mock
        from app.application import Application
        identity = Identity()
        identity.repository = Mock()
        actuator = Mock()
        app = Application(repository=Mock(), actuator_service=actuator,
            personal_service=identity, s06_control_repository=Repository(),
            s06_control_transport=transport, s06_run_id="run-control-09",
            s06_control_group_actors={"GROUP-01": frozenset({AUTHORIZED})})
        return app.app, actuator

    def test_broker_failure_keeps_api_available_and_dispatch_unconfirmed(self):
        from unittest.mock import Mock
        transport = Mock()
        transport.start.side_effect = ConnectionError("private broker details")
        transport.publish.return_value = False
        app, actuator = self.application(transport)
        with TestClient(app) as client:
            self.assertEqual(client.get("/api/v1/health").status_code, 200)
            headers = {"Authorization": "Bearer authorized"}
            client.post("/api/v1/s06/control/groups/GROUP-01/ticks", headers=headers,
                json={"tick_id": "offline", "utc_time": "2026-12-12T12:00:00Z",
                      "readings": {"SITE-01": {}}, "manual_command": "cool"})
            response = client.post("/api/v1/s06/control/groups/GROUP-01/ticks/offline/finalize", headers=headers)
            self.assertEqual(response.status_code, 202)
            self.assertEqual(response.json()["devices"][0]["candidates"][0]["dispatch_status"], "unconfirmed")
            self.assertNotIn("private broker details", response.text)
        transport.stop.assert_called_once()
        actuator.stop.assert_called_once()

    def test_other_services_are_stopped_when_s06_shutdown_raises(self):
        from unittest.mock import Mock
        transport = Mock()
        transport.stop.side_effect = RuntimeError("stop failed")
        app, actuator = self.application(transport)
        with self.assertRaises(RuntimeError):
            with TestClient(app) as client:
                self.assertEqual(client.get("/api/v1/health").status_code, 200)
        actuator.stop.assert_called_once()

    def test_fatal_startup_failure_still_cleans_up_started_services(self):
        from unittest.mock import Mock
        transport = Mock()
        transport.start.side_effect = ValueError("invalid configuration")
        app, actuator = self.application(transport)
        with self.assertRaises(ValueError):
            with TestClient(app):
                pass
        actuator.stop.assert_called_once()
        transport.stop.assert_called_once()

    def test_connection_starts_without_waiting_and_recovers_on_connect(self):
        from threading import Event
        from unittest.mock import Mock, patch
        from app.data.s06_control_mqtt import S06ControlMqtt
        connection = Mock()
        connection.connected = Event()
        with patch("app.data.s06_control_mqtt.MqttConnection", return_value=connection) as factory, \
                patch("app.data.s06_control_mqtt.transport.connect", side_effect=AssertionError("blocking connection")), \
                patch("app.data.s06_control_mqtt.transport.publish") as publish:
            mqtt = S06ControlMqtt("run-control-09")
            mqtt.start()
            mqtt.start()
            connection.start.assert_called_once()
            factory.assert_called_once()
            payload = {"device_id": "SITE-01", "event_id": "cmd", "command": "cool"}
            self.assertFalse(mqtt.publish(payload))
            publish.assert_not_called()
            connection.connected.set()
            self.assertTrue(mqtt.publish(payload))
            publish.assert_called_once_with(connection, "128-354/s06/run-control-09/command/SITE-01", payload)
            mqtt.stop()
            mqtt.stop()
            connection.stop.assert_called_once()

    def test_partial_connection_start_is_cleaned_up(self):
        from unittest.mock import Mock, patch
        from app.data.s06_control_mqtt import S06ControlMqtt
        connection = Mock()
        connection.start.side_effect = OSError("startup failed")
        with patch("app.data.s06_control_mqtt.MqttConnection", return_value=connection):
            mqtt = S06ControlMqtt("run-control-09")
            with self.assertRaises(OSError):
                mqtt.start()
            self.assertIsNone(mqtt.connection)
            connection.stop.assert_called_once()


if __name__ == "__main__":
    unittest.main()

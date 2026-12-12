"""S06 fixture runner and scoped reset (PR 12): known state, run isolation and
independent capture.

Opt-in tests:

    S06_RESET_TEST_DATABASE_URL=<disposable PostgreSQL URL> python -m unittest tests.test_s06_runner -v
    S06_LIVE_MQTT=1 python -m unittest tests.test_s06_runner.LiveRunnerTests -v
"""

from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import UUID, uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from s06_simulator import inject, reset, runner, transport

MATRIX = inject.load_matrix()


def run_quiet(function, argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = function(argv)
    return code, out.getvalue(), err.getvalue()


class PlanTests(unittest.TestCase):
    def test_case_plan_reuses_the_injection_rules(self):
        [(fixture_id, topic_name, message)] = runner.plan_run(MATRIX, "runA", case_id="S06-C20")
        self.assertEqual((fixture_id, topic_name), ("S06-X20", "128-354/s06/runA/telemetry/SITE-01"))
        self.assertEqual((message["event_id"], message["run_id"]), ("s06-trace-01", "runA"))
        self.assertEqual(len(runner.plan_run(MATRIX, "runA", case_id="S06-C05")), 2)

    def test_follow_up_publishes_the_c24_fresh_event_only(self):
        [(fixture_id, topic_name, message)] = runner.plan_run(MATRIX, "runA", case_id="S06-C24",
                                                              follow_up=True)
        fresh = next(f for f in MATRIX["fixtures"] if f["id"] == "S06-X24")["payload"]["fresh_payload"]
        self.assertEqual(fixture_id, "S06-X24")
        self.assertEqual(topic_name, "128-354/s06/runA/telemetry/SITE-01")
        self.assertEqual(message, dict(fresh, run_id="runA"))
        self.assertEqual(fresh["run_id"], "synthetic-run-01")  # matrix not changed
        [(_, _, renamed)] = runner.plan_run(MATRIX, "runA", case_id="S06-C24", follow_up=True, fresh=True)
        self.assertEqual(str(UUID(renamed["event_id"])), renamed["event_id"])
        with self.assertRaises(ValueError):
            runner.plan_run(MATRIX, "runA", case_id="S06-C20", follow_up=True)

    def test_command_fixtures_are_still_refused(self):
        with self.assertRaises(inject.RefusedFixture):
            runner.plan_run(MATRIX, "runA", case_id="S06-C22")


class ObservedCountTests(unittest.TestCase):
    def test_counts_only_the_published_topic_and_event_of_this_run(self):
        published = runner.plan_run(MATRIX, "runA", case_id="S06-C23")
        topic_a = "128-354/s06/runA/telemetry/SITE-01"
        records = [
            {"topic": topic_a, "event_id": "s06-failure-01"},
            {"topic": topic_a, "event_id": "s06-failure-01"},
            {"topic": "128-354/s06/runB/telemetry/SITE-01", "event_id": "s06-failure-01"},
            {"topic": "128-354/s06/runA/state/SITE-01", "event_id": "x-state-SITE-01"},
        ]
        self.assertEqual(runner.observed_counts(records, published), {(topic_a, "s06-failure-01"): 2})


def raw_event(run_id, event_id):
    from ingestion.s06_data import RawEvent

    moment = datetime(2026, 11, 25, 12, 1, tzinfo=timezone.utc)
    payload = {"event_id": event_id, "run_id": run_id, "device_id": "SITE-01",
               "timestamp": "2026-11-25T12:01:00Z", "sensor_field": "room_temperature",
               "value": 31, "unit": "deg C"}
    return RawEvent(run_id, event_id, "SITE-01", moment, moment, payload)


class RawJournalResetTests(unittest.TestCase):
    """Uses James's SQLiteRawStore to create the real raw journal schema."""

    def setUp(self):
        from ingestion.s06_raw_store import SQLiteRawStore

        self.folder = tempfile.TemporaryDirectory()
        self.path = Path(self.folder.name) / "raw.sqlite3"
        store = SQLiteRawStore(self.path)
        for run_id, event_id in (("runA", "e1"), ("runA", "e2"), ("runB", "e1")):
            store.insert(raw_event(run_id, event_id))

    def tearDown(self):
        self.folder.cleanup()

    def test_counts_are_per_run_and_event(self):
        self.assertEqual(reset.raw_count(self.path, "runA"), 2)
        self.assertEqual(reset.raw_count(self.path, "runB"), 1)
        self.assertEqual(reset.raw_count(self.path, "runA", ["e2", "zz"]), 1)
        self.assertEqual(reset.raw_count(self.path, "runA", []), 0)

    def test_reset_deletes_only_the_given_run(self):
        code, out, _ = run_quiet(reset.main, ["--run-id", "runA", "--raw-db", str(self.path), "--dry-run"])
        self.assertEqual(code, 0)
        self.assertIn("before raw journal raw_events: 2", out)
        self.assertEqual(reset.raw_count(self.path, "runA"), 2)  # dry run changed nothing
        code, out, _ = run_quiet(reset.main, ["--run-id", "runA", "--raw-db", str(self.path)])
        self.assertEqual(code, 0)
        self.assertIn("deleted raw journal raw_events: 2", out)
        self.assertIn("after raw journal raw_events: 0", out)
        self.assertEqual(reset.raw_count(self.path, "runA"), 0)
        self.assertEqual(reset.raw_count(self.path, "runB"), 1)

    def test_missing_journal_is_reported_and_not_created(self):
        missing = Path(self.folder.name) / "none.sqlite3"
        self.assertIsNone(reset.raw_count(missing, "runA"))
        self.assertEqual(reset.raw_delete(missing, "runA"), 0)
        self.assertFalse(missing.exists())

    def test_known_state(self):
        self.assertEqual(runner.known_state("runA", ["e9"], str(self.path), None)[0], True)
        self.assertEqual(runner.known_state("runA", ["e1"], str(self.path), None)[0], False)
        self.assertEqual(runner.known_state("runC", ["e1"], str(self.path), None)[0], True)
        self.assertIsNone(runner.known_state("runA", ["e1"], None, None)[0])

    def test_runner_refuses_a_stored_event_before_connecting(self):
        from ingestion.s06_raw_store import SQLiteRawStore

        SQLiteRawStore(self.path).insert(raw_event("runA", "s06-trace-01"))
        with patch.dict(os.environ, {"S06_RAW_DB": str(self.path)}, clear=False), \
                patch.object(transport, "connect", side_effect=AssertionError("must not connect")):
            code, out, err = run_quiet(runner.main, ["--case", "S06-C20", "--run-id", "runA"])
        self.assertEqual(code, 2)
        self.assertIn("raw journal: 1 stored", out)
        self.assertIn("reset --run-id runA", err)


class ResetCommandLineTests(unittest.TestCase):
    def test_run_id_must_be_explicit_and_safe(self):
        with patch.dict(os.environ, {"S06_RUN_ID": "runA", "S06_RAW_DB": "x"}):
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as stop:
                reset.main([])
            self.assertEqual(stop.exception.code, 2)
            self.assertEqual(run_quiet(reset.main, ["--run-id", "a%"])[0], 2)
        with patch.dict(os.environ, {}, clear=True):
            code, _, err = run_quiet(reset.main, ["--run-id", "runA"])
        self.assertEqual(code, 2)
        self.assertIn("set S06_RAW_DB", err)


@unittest.skipUnless(os.getenv("S06_RESET_TEST_DATABASE_URL"), "requires a disposable PostgreSQL URL")
class SQLResetTests(unittest.TestCase):
    """Applies James's migrations and resets one run in all four S06 tables."""

    @classmethod
    def setUpClass(cls):
        import psycopg
        from ingestion.s06_schema import ensure_schema as telemetry_schema
        from ingestion.s06_state_schema import ensure_schema as state_schema

        cls.url = os.environ["S06_RESET_TEST_DATABASE_URL"]
        with psycopg.connect(cls.url) as connection:
            telemetry_schema(connection)
            state_schema(connection)

    def setUp(self):
        import psycopg
        from psycopg.types.json import Jsonb

        self.run_a, self.run_b = "ra" + uuid4().hex[:12], "rb" + uuid4().hex[:12]
        with psycopg.connect(self.url) as connection, connection.transaction():
            for run_id in (self.run_a, self.run_b):
                for event_id in ("s06-trace-01", "s06-event-01"):
                    payload = {"event_id": event_id, "run_id": run_id, "device_id": "SITE-01",
                               "timestamp": "2026-11-25T12:01:00Z", "sensor_field": "room_temperature",
                               "value": 31, "unit": "deg C"}
                    connection.execute(
                        "INSERT INTO s06_raw_events (run_id,event_id,device_id,observed_at,payload) "
                        "VALUES (%s,%s,'SITE-01','2026-11-25T12:01:00Z',%s)", (run_id, event_id, Jsonb(payload)))
                    connection.execute(
                        "INSERT INTO s06_processed_readings (run_id,event_id,device_id,observed_at,"
                        "sensor_field,numeric_value,unit,status) VALUES "
                        "(%s,%s,'SITE-01','2026-11-25T12:01:00Z','room_temperature',31,'deg C','accepted')",
                        (run_id, event_id))
                command = {"event_id": "c1", "run_id": run_id, "device_id": "SITE-01", "command": "cool"}
                connection.execute(
                    "INSERT INTO s06_commands (run_id,device_id,command_event_id,command,recorded_at,payload) "
                    "VALUES (%s,'SITE-01','c1','cool',now(),%s)", (run_id, Jsonb(command)))
                report = {"event_id": "c1-state-SITE-01", "run_id": run_id, "device_id": "SITE-01",
                          "command_event_id": "c1", "status": "applied"}
                connection.execute(
                    "INSERT INTO s06_state_reports (run_id,device_id,event_id,payload_hash,command_event_id,"
                    "command,status,reported_at,received_at,payload) VALUES "
                    "(%s,'SITE-01','c1-state-SITE-01',%s,'c1','cool','applied',now(),now(),%s)",
                    (run_id, hashlib.sha256(json.dumps(report).encode()).hexdigest(), Jsonb(report)))

    def tearDown(self):
        for run_id in (self.run_a, self.run_b):
            reset.sql_delete(self.url, run_id)

    def test_reset_deletes_one_run_in_every_table_and_keeps_the_other(self):
        full = {"s06_processed_readings": 2, "s06_raw_events": 2, "s06_state_reports": 1, "s06_commands": 1}
        self.assertEqual(reset.sql_counts(self.url, self.run_a), full)
        self.assertEqual(reset.sql_counts(self.url, self.run_a, ["s06-trace-01"]),
                         {"s06_raw_events": 1, "s06_processed_readings": 1})
        with patch.dict(os.environ, {"DATABASE_URL": self.url}):
            code, out, _ = run_quiet(reset.main, ["--run-id", self.run_a, "--dry-run"])
            self.assertEqual(code, 0)
            self.assertIn("before postgres s06_commands: 1", out)
            self.assertEqual(reset.sql_counts(self.url, self.run_a), full)
            code, out, _ = run_quiet(reset.main, ["--run-id", self.run_a])
        self.assertEqual(code, 0)
        self.assertIn("deleted postgres s06_raw_events: 2", out)
        self.assertEqual(reset.sql_counts(self.url, self.run_a), dict.fromkeys(full, 0))
        self.assertEqual(reset.sql_counts(self.url, self.run_b), full)
        self.assertEqual(runner.known_state(self.run_a, ["s06-trace-01"], None, self.url)[0], True)
        self.assertEqual(runner.known_state(self.run_b, ["s06-trace-01"], None, self.url)[0], False)


@unittest.skipUnless(os.getenv("S06_LIVE_MQTT") == "1", "set S06_LIVE_MQTT=1 to use a real broker")
class LiveRunnerTests(unittest.TestCase):
    def test_runner_captures_both_deliveries_and_nothing_from_another_run(self):
        run_a, run_b = "ta" + uuid4().hex, "tb" + uuid4().hex
        # Python buffers a child's output when it goes to a pipe; leave that on, as on a
        # normal machine, so the test checks that the runner shows each line at once.
        env = {k: v for k, v in os.environ.items()
               if k not in ("S06_RAW_DB", "DATABASE_URL", "PYTHONUNBUFFERED")}
        env["S06_RUN_ID"] = run_a
        # Connect the other run's publisher first, so it can publish as soon as run A captures.
        other = transport.connect(run_b, "test-other")
        try:
            with tempfile.TemporaryDirectory() as folder:
                output = Path(folder) / "capture.jsonl"
                process = subprocess.Popen(
                    [sys.executable, "-m", "s06_simulator.runner", "--case", "S06-C23", "--deliveries", "2",
                     "--linger", "10", "--output", str(output)],
                    cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
                lines = []
                try:
                    for line in process.stdout:  # wait until run A's subscriber is capturing
                        lines.append(line)
                        if line.startswith("capturing "):
                            break
                    # While run A is capturing, another run publishes the same event ID.
                    other_started = datetime.now(timezone.utc)
                    for _ in range(10):
                        transport.publish(other, transport.topic(run_b, "telemetry", "SITE-01"),
                                          {"event_id": "s06-failure-01", "run_id": run_b,
                                           "device_id": "SITE-01", "timestamp": "2026-11-25T12:11:00Z",
                                           "sensor_field": "room_temperature", "value": 31, "unit": "deg C"})
                    lines.append(process.stdout.read())  # same reader to the end, so nothing is lost
                    process.wait(timeout=300)
                finally:
                    if process.poll() is None:
                        process.kill()
                        process.wait()
                    process.stdout.close()
                out = "".join(lines)
                records = [json.loads(line) for line in output.read_text().splitlines()]
        finally:
            other.stop()
        self.assertEqual(process.returncode, 0, out)
        # Run A keeps capturing for at least 10 s (--linger) after its own publish, so the
        # other run's publishing overlapped the capture only if it began before then.
        published_at = min(datetime.fromisoformat(line.split(" at=")[1].split()[0].replace("Z", "+00:00"))
                           for line in out.splitlines() if line.startswith("published "))
        self.assertLess((other_started - published_at).total_seconds(), 10,
                        "the other run must publish while run A is still capturing\n" + out)
        self.assertIn("copies=2", out)
        self.assertIn("result=pass", out)
        self.assertEqual(len(records), 2)
        for record in records:
            self.assertEqual(record["topic"], f"128-354/s06/{run_a}/telemetry/SITE-01")
            self.assertEqual((record["event_id"], record["qos"]), ("s06-failure-01", 1))


if __name__ == "__main__":
    unittest.main()

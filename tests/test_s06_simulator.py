"""S06 device simulator: registry, SUP-A/SUP-B adapters (S06-C05), MQTT
topics/IDs/QoS, fixture injection and the independent observer.

The live broker test is opt-in. It runs the real observer and injector
commands against S06_MQTT_HOST (default test.mosquitto.org):

    S06_LIVE_MQTT=1 python -m unittest tests.test_s06_simulator -v
"""

from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
from uuid import UUID, uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from s06_simulator import inject, observe, registry, suppliers, transport

TIME = "2026-11-25T12:05:00Z"
CORE_FIELDS = ("run_id", "device_id", "timestamp", "sensor_field", "value", "unit")


def both_suppliers(field="room_temperature", value=31, site="SITE-01"):
    raw_a = suppliers.sup_a_sample(site, field, value, TIME)
    raw_b = suppliers.sup_b_sample(site, field, value, TIME)
    event_a = suppliers.normalise("SUP-A", raw_a, event_id="e-a", run_id="run1")
    event_b = suppliers.normalise("SUP-B", raw_b, event_id="e-b", run_id="run1")
    return raw_a, raw_b, event_a, event_b


class RegistryTests(unittest.TestCase):
    def test_group_01_spans_site_01_and_site_02(self):
        members = registry.group_members("GROUP-01")
        self.assertEqual(members, ("SITE-01", "SITE-02"))
        self.assertEqual({registry.device(m).site_id for m in members}, {"SITE-01", "SITE-02"})

    def test_each_device_has_the_four_sensors_and_four_actuators(self):
        for device in registry.DEVICES.values():
            self.assertEqual(device.sensor_fields, ("room_temperature", "room_humidity",
                                                    "motion_status", "electricity_consumption"))
            self.assertEqual(device.actuators, ("air_conditioner", "ventilation_fan",
                                                "lighting", "smart_power_switch"))

    def test_unknown_ids_are_rejected(self):
        for bad in ("SITE-99", "", None, ["SITE-01"]):
            with self.assertRaises(ValueError):
                registry.device(bad)
        with self.assertRaises(ValueError):
            registry.group_members("GROUP-99")


class SupplierAdapterTests(unittest.TestCase):
    """S06-C05: SUP-A and SUP-B both give 31 deg C and must produce one typed format."""

    def test_c05_both_suppliers_produce_the_same_typed_format(self):
        raw_a, raw_b, event_a, event_b = both_suppliers()
        self.assertNotEqual(set(raw_a), set(raw_b))  # the inputs really differ
        self.assertEqual(list(event_a), list(event_b))  # same fields, same order
        self.assertEqual({k: type(v) for k, v in event_a.items()},
                         {k: type(v) for k, v in event_b.items()})
        for field in CORE_FIELDS:
            self.assertEqual(event_a[field], event_b[field], field)
        self.assertEqual((event_a["value"], event_a["unit"]), (31, "deg C"))
        self.assertEqual(event_a["timestamp"], TIME)

    def test_sup_a_preserves_fractional_reading_times_in_utc(self):
        cases = (
            ("2026-11-25T12:05:00.875Z", "2026-11-25T12:05:00.875000Z"),
            ("2026-11-25T19:05:00.123456+07:00", "2026-11-25T12:05:00.123456Z"),
            ("2026-11-25T12:05:00Z", "2026-11-25T12:05:00Z"),
        )
        for source_time, expected in cases:
            with self.subTest(source_time=source_time):
                raw = suppliers.sup_a_sample("SITE-01", "room_temperature", 31, TIME)
                raw["read_at"] = source_time
                event = suppliers.normalise("SUP-A", raw, event_id="e", run_id="run1")
                self.assertEqual(event["timestamp"], expected)
                self.assertEqual(event["source_payload"]["read_at"], source_time)
                sample = suppliers.sup_a_sample("SITE-01", "room_temperature", 31, source_time)
                self.assertEqual(sample["read_at"], expected)

    def test_source_id_and_original_message_are_kept(self):
        raw_a, raw_b, event_a, event_b = both_suppliers()
        self.assertEqual((event_a["supplier"], event_a["source_id"]), ("SUP-A", "SUPA-SITE-01-TEMP"))
        self.assertEqual((event_b["supplier"], event_b["source_id"]), ("SUP-B", "SUPB-SITE-01-TEMP"))
        self.assertEqual(event_a["source_payload"], raw_a)
        self.assertEqual(event_b["source_payload"], raw_b)
        raw_a["reading"] = 99  # the event keeps its own copy
        self.assertEqual(event_a["source_payload"]["reading"], 31)

    def test_every_sensor_field_maps_the_same_way(self):
        for field, value in (("room_temperature", 31), ("room_humidity", 75),
                             ("motion_status", True), ("electricity_consumption", 1200)):
            with self.subTest(field=field):
                _, _, event_a, event_b = both_suppliers(field, value)
                for key in CORE_FIELDS:
                    self.assertEqual(event_a[key], event_b[key])
                self.assertEqual(event_a["unit"], registry.SENSOR_UNITS[field])
                self.assertIs(type(event_a["value"]), type(value))

    def test_values_pass_through_for_ingestion_to_validate(self):
        raw = suppliers.sup_a_sample("SITE-01", "room_temperature", "bad", TIME)
        event = suppliers.normalise("SUP-A", raw, event_id="e", run_id="run1")
        self.assertEqual(event["value"], "bad")

    def test_malformed_supplier_messages_are_rejected(self):
        good_a = suppliers.sup_a_sample("SITE-01", "room_temperature", 31, TIME)
        good_b = suppliers.sup_b_sample("SITE-01", "room_temperature", 31, TIME)
        bad_a = [{k: v for k, v in good_a.items() if k != "reading"},
                 {**good_a, "supplier": "SUP-B"}, {**good_a, "site": "SITE-99"},
                 {**good_a, "uom": "F"}, {**good_a, "read_at": "2026-11-25T12:05:00"},
                 {**good_a, "extra": 1}, "not a dict"]
        bad_b = [{**good_b, "data": {"type": "XYZ", "val": 31, "unit": "C"}},
                 {**good_b, "data": {"type": "TEMP", "val": 31, "unit": "W"}},
                 {**good_b, "epoch": True}, {**good_b, "epoch": -1}, {**good_b, "epoch": 10**30},
                 {**good_b, "loc": "SITE-01"}, {**good_b, "vendor": "SUP-A"}]
        for supplier, cases in (("SUP-A", bad_a), ("SUP-B", bad_b)):
            for payload in cases:
                with self.subTest(supplier=supplier, payload=payload), self.assertRaises(ValueError):
                    suppliers.normalise(supplier, payload, event_id="e", run_id="run1")
        with self.assertRaises(ValueError):
            suppliers.normalise("SUP-C", good_a, event_id="e", run_id="run1")


class TransportTests(unittest.TestCase):
    def test_required_broker_topics_client_ids_and_qos(self):
        self.assertEqual((transport.DEFAULT_HOST, transport.DEFAULT_PORT, transport.QOS),
                         ("test.mosquitto.org", 1883, 1))
        self.assertEqual(transport.namespace("abc123"), "128-354/s06/abc123")
        self.assertEqual(transport.topic("abc123", "telemetry", "SITE-01"),
                         "128-354/s06/abc123/telemetry/SITE-01")
        self.assertEqual(transport.topic("abc123", "command", "SITE-02"),
                         "128-354/s06/abc123/command/SITE-02")
        self.assertEqual(transport.topic("abc123", "state", "SITE-01"),
                         "128-354/s06/abc123/state/SITE-01")
        self.assertEqual(transport.observer_topics("abc123"),
                         ["128-354/s06/abc123/telemetry/+", "128-354/s06/abc123/command/+",
                          "128-354/s06/abc123/state/+"])
        self.assertEqual(transport.client_id("abc123", "observer"), "s06-abc123-observer")
        self.assertEqual(transport.client_id("abc123", "injector"), "s06-abc123-injector")

    def test_unsafe_run_ids_device_ids_and_kinds_are_rejected(self):
        for run_id in ("", "a/b", "a+b", "a#", "a b", "x" * 65, None):
            with self.subTest(run_id=run_id), self.assertRaises(ValueError):
                transport.check_run_id(run_id)
        for device_id in ("", "SITE/01", "+", "#", None):
            with self.subTest(device_id=device_id), self.assertRaises(ValueError):
                transport.topic("abc123", "telemetry", device_id)
        with self.assertRaises(ValueError):
            transport.topic("abc123", "other", "SITE-01")

    def test_run_id_and_broker_come_from_the_environment(self):
        with patch.dict(os.environ, {"S06_RUN_ID": "run9", "S06_MQTT_HOST": "localhost",
                                     "S06_MQTT_PORT": "1884"}):
            self.assertEqual(transport.run_id_from(None), "run9")
            self.assertEqual(transport.run_id_from("run10"), "run10")
            self.assertEqual(transport.broker(), ("localhost", 1884))
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(transport.broker(), ("test.mosquitto.org", 1883))
            with self.assertRaises(ValueError):
                transport.run_id_from(None)

    def test_connect_retries_quickly_and_gives_up_cleanly(self):
        class FakeClient:
            def reconnect_delay_set(self, min_delay, max_delay):
                self.delays = (min_delay, max_delay)

        class FakeConnection:
            def __init__(self, client_id, on_connect, on_message, *, host, port):
                self.client_id, self.host, self.port = client_id, host, port
                self.client, self.stopped = FakeClient(), False
                self.connected = Mock(wait=Mock(return_value=False))
                made.append(self)

            def start(self):
                pass

            def stop(self):
                self.stopped = True

        made = []
        with patch.object(transport, "MqttConnection", FakeConnection), \
                patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ConnectionError):
                transport.connect("abc123", "injector")
        (connection,) = made
        self.assertEqual((connection.client_id, connection.host, connection.port),
                         ("s06-abc123-injector", "test.mosquitto.org", 1883))
        self.assertEqual(connection.client.delays, (1, 4))
        connection.connected.wait.assert_called_once_with(60)
        self.assertTrue(connection.stopped)

    def test_messages_are_utf8_json_with_an_event_id(self):
        data = transport.encode({"event_id": "s06-trace-01", "unit": "°C"})
        self.assertIn("°".encode("utf-8"), data)
        self.assertEqual(json.loads(data.decode("utf-8"))["event_id"], "s06-trace-01")
        for bad in ({"value": 31}, ["event_id"]):
            with self.assertRaises(ValueError):
                transport.encode(bad)


class InjectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.matrix = inject.load_matrix()

    def plan_case(self, case_id, **kwargs):
        (fixture,) = inject.fixtures_for(self.matrix, case_id=case_id)
        return fixture, inject.plan(fixture, "run1", **kwargs)

    def test_c20_keeps_trace_id_and_device_and_sets_the_run(self):
        fixture, messages = self.plan_case("S06-C20")
        self.assertEqual(len(messages), 1)
        topic_name, event = messages[0]
        self.assertEqual(topic_name, "128-354/s06/run1/telemetry/SITE-01")
        self.assertEqual(event["event_id"], "s06-trace-01")
        self.assertEqual(event["run_id"], "run1")
        self.assertEqual({k: v for k, v in event.items() if k != "run_id"},
                         {k: v for k, v in fixture["payload"].items() if k != "run_id"})
        self.assertEqual(fixture["payload"]["run_id"], "synthetic-run-01")  # matrix not changed

    def test_invalid_fixtures_are_sent_unchanged_for_ingestion_to_reject(self):
        for case_id in ("S06-C21", "S06-C25"):
            with self.subTest(case_id=case_id):
                fixture, [(_, event)] = self.plan_case(case_id)
                self.assertEqual({k: v for k, v in event.items() if k != "run_id"},
                                 {k: v for k, v in fixture["payload"].items() if k != "run_id"})

    def test_c05_publishes_one_typed_event_per_supplier(self):
        _, messages = self.plan_case("S06-C05")
        events = [event for _, event in messages]
        self.assertEqual([e["event_id"] for e in events], ["s06-rule-05-sup-a", "s06-rule-05-sup-b"])
        self.assertEqual([e["supplier"] for e in events], ["SUP-A", "SUP-B"])
        self.assertEqual(list(events[0]), list(events[1]))
        for field in CORE_FIELDS:
            self.assertEqual(events[0][field], events[1][field])
        self.assertEqual((events[0]["value"], events[0]["unit"]), (31, "deg C"))

    def test_fresh_gives_new_uuid_event_ids(self):
        ids = [event["event_id"] for _, event in self.plan_case("S06-C05", fresh=True)[1]]
        ids.append(self.plan_case("S06-C20", fresh=True)[1][0][1]["event_id"])
        self.assertEqual(len(set(ids)), 3)
        for event_id in ids:
            self.assertEqual(str(UUID(event_id)), event_id)

    def test_every_telemetry_fixture_keeps_its_event_and_device_ids(self):
        for fixture in self.matrix["fixtures"]:
            if fixture["kind"] not in inject.TELEMETRY_KINDS or "supplier_profiles" in fixture["payload"]:
                continue
            with self.subTest(fixture=fixture["id"]):
                [(topic_name, event)] = inject.plan(fixture, "run1")
                self.assertEqual(event["event_id"], fixture["event_id"])
                self.assertEqual(event["device_id"], fixture["payload"]["device_id"])
                self.assertTrue(topic_name.endswith("/telemetry/" + event["device_id"]))

    def test_command_and_stopwatch_fixtures_are_refused(self):
        for case_id in ("S06-C22", "S06-C30"):
            for fixture in inject.fixtures_for(self.matrix, case_id=case_id):
                with self.subTest(fixture=fixture["id"]), self.assertRaises(inject.RefusedFixture):
                    inject.plan(fixture, "run1")

    def test_cli_dry_run_and_errors(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(inject.main(["--case", "S06-C20", "--run-id", "run1", "--dry-run"]), 0)
            self.assertEqual(inject.main(["--case", "S06-C99", "--run-id", "run1", "--dry-run"]), 2)
            self.assertEqual(inject.main(["--case", "S06-C22", "--run-id", "run1", "--dry-run"]), 2)
            self.assertEqual(inject.main(["--fixture", "S06-X20", "--run-id", "a/b", "--dry-run"]), 2)
        line = json.loads(out.getvalue().splitlines()[0])
        self.assertEqual((line["topic"], line["qos"], line["payload"]["event_id"]),
                         ("128-354/s06/run1/telemetry/SITE-01", 1, "s06-trace-01"))


class ObserverRecordTests(unittest.TestCase):
    def test_json_message_record(self):
        moment = datetime(2026, 11, 25, 12, 1, 0, 123000, tzinfo=timezone.utc)
        payload = json.dumps({"event_id": "s06-trace-01", "value": 31}).encode("utf-8")
        rec = observe.record("128-354/s06/run1/telemetry/SITE-01", payload, 1, False, moment)
        self.assertEqual(rec, {"observed_at": "2026-11-25T12:01:00.123Z",
                               "topic": "128-354/s06/run1/telemetry/SITE-01", "qos": 1,
                               "retain": False, "event_id": "s06-trace-01",
                               "payload": {"event_id": "s06-trace-01", "value": 31}})

    def test_non_json_and_invalid_utf8_payloads_are_kept_as_text(self):
        for payload in (b"not json", b"\xff\xfe", b"[1, 2]"):
            with self.subTest(payload=payload):
                rec = observe.record("t", payload, 1, False)
                self.assertIsNone(rec["event_id"])
                self.assertTrue(rec["observed_at"].endswith("Z"))


@unittest.skipUnless(os.getenv("S06_LIVE_MQTT") == "1", "set S06_LIVE_MQTT=1 to use a real broker")
class LiveBrokerTests(unittest.TestCase):
    """Run the real observer and injector commands as separate processes."""

    def test_observer_captures_injected_events_with_qos_1(self):
        run_id = "t" + uuid4().hex
        env = dict(os.environ, S06_RUN_ID=run_id)
        with tempfile.TemporaryDirectory() as folder:
            output, errors = Path(folder) / "observer.jsonl", Path(folder) / "observer.err"
            with errors.open("w") as err:
                observer = subprocess.Popen(
                    [sys.executable, "-m", "s06_simulator.observe", "--count", "3",
                     "--timeout", "240", "--output", str(output)],
                    cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=err)
            try:
                # The public broker can take several connection attempts.
                deadline = time.monotonic() + 90
                while "subscribed" not in errors.read_text() and time.monotonic() < deadline:
                    time.sleep(0.2)
                self.assertIn("granted_qos=[1, 1, 1]", errors.read_text())
                for case_id in ("S06-C20", "S06-C05"):
                    result = subprocess.run([sys.executable, "-m", "s06_simulator.inject",
                                             "--case", case_id], cwd=ROOT, env=env,
                                            capture_output=True, text=True, timeout=150)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn("broker_ack=yes", result.stdout)
                observer.wait(timeout=120)
            finally:
                if observer.poll() is None:
                    observer.kill()
                observer.wait()
            records = [json.loads(line) for line in output.read_text().splitlines()]
        self.assertEqual(sorted(r["event_id"] for r in records),
                         ["s06-rule-05-sup-a", "s06-rule-05-sup-b", "s06-trace-01"])
        for rec in records:
            self.assertEqual(rec["topic"], f"128-354/s06/{run_id}/telemetry/SITE-01")
            self.assertEqual(rec["qos"], 1)
            self.assertEqual(rec["payload"]["run_id"], run_id)


if __name__ == "__main__":
    unittest.main()

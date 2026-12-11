"""S06 device simulator (PR 07): commands, four effects, separate correlated
state reports and duplicate command protection.

The live broker test is opt-in. It runs the real device and observer
processes against S06_MQTT_HOST (default test.mosquitto.org):

    S06_LIVE_MQTT=1 python -m unittest tests.test_s06_device -v
"""

import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from s06_simulator import device, inject, registry, transport

RUN = "run1"


def command_topic(device_id, run_id=RUN):
    return transport.topic(run_id, "command", device_id)


def command(event_id, name, device_id="SITE-01", run_id=RUN, **extra):
    return json.dumps({"event_id": event_id, "run_id": run_id, "device_id": device_id,
                       "command": name, **extra}).encode("utf-8")


class CommandTableTests(unittest.TestCase):
    def test_every_actuator_has_an_on_and_an_off_command(self):
        pairs = {(actuator, state) for actuator, state, _ in device.COMMANDS.values()}
        for actuator in registry.ACTUATORS:
            self.assertIn((actuator, "on"), pairs)
            self.assertIn((actuator, "off"), pairs)
        self.assertEqual(set(device.INITIAL_STATES), set(registry.ACTUATORS))

    def test_fixture_commands_report_the_expected_state_and_effect(self):
        """S06-C01 to S06-C04: the four fixture commands and their effects."""
        fixtures = {f["id"]: f for f in inject.load_matrix()["fixtures"]}
        for fixture_id in ("S06-X01", "S06-X02", "S06-X03", "S06-X04"):
            fixture = fixtures[fixture_id]
            with self.subTest(fixture=fixture_id):
                simulator = device.DeviceSimulator(RUN)
                topic_name, report = simulator.handle(
                    command_topic("SITE-01"), command(f"cmd-{fixture_id}", fixture["payload"]["command"]))
                expected = fixture["expected"]
                self.assertEqual(topic_name, "128-354/s06/run1/state/SITE-01")
                self.assertEqual(report["status"], "applied")
                self.assertEqual(report["reported_state"], expected["reported_state"])
                self.assertEqual((report["effect"]["value"], report["effect"]["unit"]),
                                 (expected["effect_value"], expected["effect_unit"]))
                self.assertEqual(report["actuators"][report["actuator"]], expected["reported_state"])


class StateReportTests(unittest.TestCase):
    def setUp(self):
        self.simulator = device.DeviceSimulator(RUN)

    def test_c22_report_is_separate_and_names_the_command_it_answers(self):
        x22 = next(f for f in inject.load_matrix()["fixtures"] if f["id"] == "S06-X22")
        payload = json.dumps(dict(x22["payload"], run_id=RUN)).encode("utf-8")
        topic_name, report = self.simulator.handle(command_topic("SITE-01"), payload)
        self.assertEqual(topic_name, transport.topic(RUN, "state", "SITE-01"))
        self.assertEqual(report["command_event_id"], "s06-command-01")
        self.assertEqual(report["event_id"], "s06-command-01-state-SITE-01")
        self.assertNotEqual(report["event_id"], x22["event_id"])
        self.assertEqual((report["command"], report["actuator"], report["reported_state"]),
                         ("cool", "air_conditioner", x22["expected"]["reported_state"]))
        self.assertEqual(report["effect"], {"field": "room_temperature", "value": 29, "unit": "deg C"})
        self.assertEqual((report["run_id"], report["device_id"], report["reason"]), (RUN, "SITE-01", None))

    def test_report_is_utf8_json_with_a_utc_time(self):
        _, report = self.simulator.handle(command_topic("SITE-01"), command("c1", "cool"))
        self.assertEqual(json.loads(transport.encode(report)), report)
        self.assertRegex(report["reported_at"],
                         r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?Z$")

    def test_duplicate_command_is_not_applied_or_reported_twice(self):
        topic_name = command_topic("SITE-01")
        self.assertIsNotNone(self.simulator.handle(topic_name, command("c1", "cool")))
        self.assertIsNotNone(self.simulator.handle(topic_name, command("c2", "stop cooling")))
        with self.assertLogs("s06.device", "INFO") as logs:
            self.assertIsNone(self.simulator.handle(topic_name, command("c1", "cool")))
        self.assertIn("duplicate command ignored", logs.output[0])
        self.assertEqual(self.simulator.states["SITE-01"]["air_conditioner"], "off")

    def test_group_devices_report_separately_and_keep_separate_state(self):
        """S06-C06: one group command ID sent to each GROUP-01 device."""
        reports = [self.simulator.handle(command_topic(d), command("g1", "turn lights on", d))[1]
                   for d in registry.group_members("GROUP-01")]
        self.assertEqual([r["device_id"] for r in reports], ["SITE-01", "SITE-02"])
        self.assertEqual([r["event_id"] for r in reports], ["g1-state-SITE-01", "g1-state-SITE-02"])
        self.assertTrue(all(r["reported_state"] == "on" for r in reports))
        self.simulator.handle(command_topic("SITE-02"), command("g2", "turn lights off", "SITE-02"))
        self.assertEqual(self.simulator.states["SITE-01"]["lighting"], "on")
        self.assertEqual(self.simulator.states["SITE-02"]["lighting"], "off")

    def test_invalid_commands_are_reported_as_rejected_without_a_change(self):
        topic_name = command_topic("SITE-01")
        cases = [
            ("r1", command("r1", "explode"), 1, "unknown_command"),
            ("r2", command("r2", "cool", run_id="other-run"), 1, "run_mismatch"),
            ("r3", command("r3", "cool", device_id="SITE-02"), 1, "device_mismatch"),
            ("r4", command("r4", "cool"), 0, "qos_1_required"),
        ]
        for event_id, payload, qos, reason in cases:
            with self.subTest(reason=reason), self.assertLogs("s06.device", "WARNING"):
                _, report = self.simulator.handle(topic_name, payload, qos)
                self.assertEqual((report["status"], report["reason"], report["command_event_id"]),
                                 ("rejected", reason, event_id))
                self.assertIsNone(report["reported_state"])
                self.assertIsNone(report["effect"])
        self.assertEqual(self.simulator.states["SITE-01"], device.INITIAL_STATES)

    def test_non_string_commands_are_rejected_without_consuming_the_id(self):
        for name in ([], {}, None, True, 12):
            with self.subTest(command=name):
                simulator = device.DeviceSimulator(RUN)
                _, report = simulator.handle(command_topic("SITE-01"), command("correctable", name))
                self.assertEqual((report["status"], report["reason"]), ("rejected", "unknown_command"))
                self.assertEqual(simulator.states["SITE-01"], device.INITIAL_STATES)
                self.assertNotIn("correctable", simulator.handled["SITE-01"])
                _, valid = simulator.handle(command_topic("SITE-01"), command("correctable", "cool"))
                self.assertEqual(valid["status"], "applied")
                self.assertIn("correctable", simulator.handled["SITE-01"])

    def test_scope_and_qos_rejections_do_not_block_a_valid_command(self):
        cases = (({"run_id": "other-run"}, 1, "run_mismatch"),
                 ({"device_id": "SITE-02"}, 1, "device_mismatch"),
                 ({}, 0, "qos_1_required"))
        for changes, qos, reason in cases:
            with self.subTest(reason=reason):
                simulator = device.DeviceSimulator(RUN)
                _, rejected = simulator.handle(command_topic("SITE-01"),
                    command("same-id", "cool", **changes), qos)
                self.assertEqual(rejected["reason"], reason)
                self.assertNotIn("same-id", simulator.handled["SITE-01"])
                _, valid = simulator.handle(command_topic("SITE-01"), command("same-id", "cool"))
                self.assertEqual(valid["status"], "applied")
                self.assertEqual(simulator.states["SITE-01"]["air_conditioner"], "on")
                self.assertIsNone(simulator.handle(command_topic("SITE-01"), command("same-id", "cool")))

    def test_mqtt_callback_continues_after_a_malformed_command(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        client = Mock()
        client.publish.return_value.rc = 0
        def receive(**kwargs):
            for payload in (command("same-id", []), command("same-id", "cool")):
                message = SimpleNamespace(topic=command_topic("SITE-01"), payload=payload, qos=1)
                client.on_message(client, None, message)
        client.loop_forever.side_effect = receive
        with patch.object(device.mqtt, "Client", return_value=client), \
                patch.object(device.signal, "signal"), patch.object(device.logging, "basicConfig"):
            self.assertEqual(device.main(["--run-id", RUN]), 0)
        reports = [json.loads(call.args[1]) for call in client.publish.call_args_list]
        self.assertEqual([report["status"] for report in reports], ["rejected", "applied"])
        self.assertEqual(reports[-1]["reported_state"], "on")

    def test_unreadable_messages_and_foreign_topics_produce_no_report(self):
        cases = [
            (command_topic("SITE-01"), b"not json"),
            (command_topic("SITE-01"), b"\xff\xfe"),
            (command_topic("SITE-01"), json.dumps({"command": "cool"}).encode("utf-8")),
            (command_topic("SITE-01"), command("", "cool")),
            (command_topic("SITE-01"), command("bad\nid", "cool")),
            (command_topic("SITE-99"), command("c1", "cool", "SITE-99")),
            (command_topic("SITE-01", "other-run"), command("c1", "cool", run_id="other-run")),
            (transport.topic(RUN, "telemetry", "SITE-01"), command("c1", "cool")),
        ]
        for topic_name, payload in cases:
            with self.subTest(topic=topic_name, payload=payload), self.assertLogs("s06.device", "WARNING"):
                self.assertIsNone(self.simulator.handle(topic_name, payload))
        self.assertEqual(self.simulator.states["SITE-01"], device.INITIAL_STATES)


@unittest.skipUnless(os.getenv("S06_LIVE_MQTT") == "1", "set S06_LIVE_MQTT=1 to use a real broker")
class LiveDeviceTests(unittest.TestCase):
    """Real device and observer processes; commands are published by this test."""

    def test_device_reports_commands_once_over_mqtt(self):
        run_id = "t" + uuid4().hex
        env = dict(os.environ, S06_RUN_ID=run_id)
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            device_log, observer_log = folder / "device.log", folder / "observer.err"
            observed = folder / "observer.jsonl"
            with device_log.open("w") as d_err, observer_log.open("w") as o_err:
                dev = subprocess.Popen([sys.executable, "-m", "s06_simulator.device"],
                                       cwd=ROOT, env=env, stderr=d_err)
                obs = subprocess.Popen([sys.executable, "-m", "s06_simulator.observe", "--count", "7",
                                        "--timeout", "240", "--output", str(observed)],
                                       cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=o_err)
            try:
                deadline = time.monotonic() + 90  # the public broker can need several attempts
                while time.monotonic() < deadline and not (
                        "subscribed" in device_log.read_text() and "subscribed" in observer_log.read_text()):
                    time.sleep(0.2)
                self.assertIn("granted_qos=[1]", device_log.read_text())
                connection = transport.connect(run_id, "test-controller")
                try:
                    x22 = next(f for f in inject.load_matrix()["fixtures"] if f["id"] == "S06-X22")
                    c22 = dict(x22["payload"], run_id=run_id)
                    sends = [("SITE-01", c22), ("SITE-01", c22)]  # second copy is a duplicate
                    for device_id in registry.group_members("GROUP-01"):
                        sends.append((device_id, {"event_id": "g-load-off", "run_id": run_id,
                                                  "device_id": device_id,
                                                  "command": "switch non-essential load off"}))
                    for device_id, message in sends:
                        transport.publish(connection, transport.topic(run_id, "command", device_id), message)
                finally:
                    connection.stop()
                obs.wait(timeout=180)
                time.sleep(3)  # give a wrongly repeated report time to appear in the device log
            finally:
                for process in (dev, obs):
                    if process.poll() is None:
                        process.send_signal(signal.SIGTERM)
                    try:
                        process.wait(timeout=20)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
            records = [json.loads(line) for line in observed.read_text().splitlines()]
            log = device_log.read_text()
        states = sorted((r["payload"]["device_id"], r["payload"]["command_event_id"],
                         r["payload"]["reported_state"]) for r in records if "/state/" in r["topic"])
        self.assertEqual(states, [("SITE-01", "g-load-off", "off"), ("SITE-01", "s06-command-01", "on"),
                                  ("SITE-02", "g-load-off", "off")])
        self.assertEqual(sum("/command/" in r["topic"] for r in records), 4)
        self.assertTrue(all(r["qos"] == 1 for r in records))
        c22_report = next(r["payload"] for r in records if r["event_id"] == "s06-command-01-state-SITE-01")
        self.assertEqual(c22_report["effect"], {"field": "room_temperature", "value": 29, "unit": "deg C"})
        self.assertEqual(len(re.findall(r" applied ", log)), 3)
        self.assertEqual(log.count("duplicate command ignored"), 1)

    def test_command_sent_while_device_is_offline_arrives_after_restart(self):
        """The persistent session keeps a QoS 1 command while the device is away."""
        run_id = "t" + uuid4().hex
        env = dict(os.environ, S06_RUN_ID=run_id)

        def start_device(log_path):
            with log_path.open("w") as err:
                return subprocess.Popen([sys.executable, "-m", "s06_simulator.device"],
                                        cwd=ROOT, env=env, stderr=err)

        def stop(process):
            process.send_signal(signal.SIGTERM)
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()

        def wait_for(path, text, seconds=90):
            deadline = time.monotonic() + seconds
            while text not in path.read_text() and time.monotonic() < deadline:
                time.sleep(0.2)
            return path.read_text()

        with tempfile.TemporaryDirectory() as folder:
            first_log, second_log = Path(folder) / "first.log", Path(folder) / "second.log"
            first = start_device(first_log)
            try:
                self.assertIn("granted_qos=[1]", wait_for(first_log, "subscribed"))
            finally:
                stop(first)
            connection = transport.connect(run_id, "test-controller")
            try:
                transport.publish(connection, transport.topic(run_id, "command", "SITE-01"),
                                  {"event_id": "offline-1", "run_id": run_id,
                                   "device_id": "SITE-01", "command": "ventilate"})
            finally:
                connection.stop()
            second = start_device(second_log)
            try:
                log = wait_for(second_log, "event_id=offline-1-state-SITE-01")
            finally:
                stop(second)
        self.assertIn("applied", log)
        self.assertIn("command_event_id=offline-1 command='ventilate'", log)
        self.assertIn("event_id=offline-1-state-SITE-01", log)


if __name__ == "__main__":
    unittest.main()

"""Simulated S06 site devices: commands, effects and separate state reports.

Run one device process per run ID (it simulates SITE-01 and SITE-02):

    python -m s06_simulator.device

It subscribes with QoS 1 to 128-354/s06/{run_id}/command/+ as
s06-{run_id}-device. For each command it changes the addressed actuator,
applies the simulated effect from the S06 fixtures and publishes a separate
state report on 128-354/s06/{run_id}/state/{device_id}. The report names the
command it answers (command_event_id).

The device does not authorise commands. The application server checks
permissions before it publishes a command. The device never publishes
telemetry, so original readings in raw storage and SQL are never replaced by
simulated effects.
"""

from __future__ import annotations

import argparse
import copy
import json
import logging
import signal
import sys
from datetime import datetime, timezone

import paho.mqtt.client as mqtt

from s06_simulator import transport
from s06_simulator.registry import DEVICES
from s06_simulator.suppliers import iso_utc

LOGGER = logging.getLogger("s06.device")

# Command -> (actuator, reported state, simulated effect or None).
# The first four rows and their effects come from fixtures S06-X01 to S06-X04.
COMMANDS = {
    "cool": ("air_conditioner", "on",
             {"field": "room_temperature", "value": 29, "unit": "deg C"}),
    "stop cooling": ("air_conditioner", "off", None),
    "ventilate": ("ventilation_fan", "on",
                  {"field": "room_humidity", "value": 70, "unit": "%RH"}),
    "stop ventilation": ("ventilation_fan", "off", None),
    "turn lights on": ("lighting", "on", {"field": "light_state", "value": "on", "unit": "enum"}),
    "turn lights off": ("lighting", "off", {"field": "light_state", "value": "off", "unit": "enum"}),
    "switch non-essential load off": ("smart_power_switch", "off",
                                      {"field": "electricity_consumption", "value": 900, "unit": "W"}),
    "switch non-essential load on": ("smart_power_switch", "on", None),
}

# The non-essential load starts switched on; everything else starts off.
INITIAL_STATES = {
    "air_conditioner": "off",
    "ventilation_fan": "off",
    "lighting": "off",
    "smart_power_switch": "on",
}


class DeviceSimulator:
    """In-memory state of the registered site devices for one run."""

    def __init__(self, run_id: str):
        self.run_id = transport.check_run_id(run_id)
        self.states = {device_id: dict(INITIAL_STATES) for device_id in DEVICES}
        # Command IDs already handled, per device: a repeat is never applied twice.
        self.handled: dict[str, set[str]] = {device_id: set() for device_id in DEVICES}

    def handle(self, topic_name: str, payload: bytes, qos: int = transport.QOS):
        """Handle one command message.

        Returns (state topic, report) to publish, or None when there is
        nothing to report (unknown topic, unreadable message or duplicate).
        """
        prefix = f"{transport.namespace(self.run_id)}/command/"
        device_id = topic_name[len(prefix):] if topic_name.startswith(prefix) else None
        if device_id not in DEVICES:
            LOGGER.warning("rejected command run=%s reason=unknown_device_topic", self.run_id)
            return None
        try:
            command = json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            command = None
        event_id = command.get("event_id") if isinstance(command, dict) else None
        if type(event_id) is not str or not event_id.strip() or not event_id.isprintable() \
                or len(event_id) > 200:
            LOGGER.warning("rejected command run=%s device=%s reason=no_valid_event_id",
                           self.run_id, device_id)
            return None
        name = command.get("command")
        reason = None
        if qos != transport.QOS:
            reason = "qos_1_required"
        elif command.get("run_id") != self.run_id:
            reason = "run_mismatch"
        elif command.get("device_id") != device_id:
            reason = "device_mismatch"
        elif type(name) is not str or name not in COMMANDS:
            reason = "unknown_command"

        if reason is None:
            # Only a validated command may reserve an ID for this run/device.
            # Rejected messages must not suppress a later valid command.
            if event_id in self.handled[device_id]:
                LOGGER.info("duplicate command ignored run=%s device=%s command_event_id=%s",
                            self.run_id, device_id, event_id)
                return None
            self.handled[device_id].add(event_id)
            actuator, state, effect = COMMANDS[name]
            self.states[device_id][actuator] = state
            LOGGER.info("applied run=%s device=%s command_event_id=%s command=%r actuator=%s "
                        "state=%s effect=%s", self.run_id, device_id, event_id, name, actuator,
                        state, f"{effect['field']}={effect['value']} {effect['unit']}" if effect else None)
        else:
            actuator = state = effect = None
            LOGGER.warning("rejected command run=%s device=%s command_event_id=%s reason=%s",
                           self.run_id, device_id, event_id, reason)

        report = {
            "event_id": f"{event_id}-state-{device_id}",
            "run_id": self.run_id,
            "device_id": device_id,
            "command_event_id": event_id,
            "command": name if type(name) is str else None,
            "status": "rejected" if reason else "applied",
            "reason": reason,
            "actuator": actuator,
            "reported_state": state,
            "effect": copy.deepcopy(effect),
            "actuators": dict(self.states[device_id]),
            "reported_at": iso_utc(datetime.now(timezone.utc)),
        }
        return transport.topic(self.run_id, "state", device_id), report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the simulated S06 site devices.")
    parser.add_argument("--run-id", help="run ID (default: S06_RUN_ID)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    try:
        run_id = transport.run_id_from(args.run_id)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    simulator = DeviceSimulator(run_id)
    host, port = transport.broker()
    command_topic = f"{transport.namespace(run_id)}/command/+"
    # A persistent session (clean_session=False) lets the broker keep QoS 1
    # commands while the public broker has dropped this connection.
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                         client_id=transport.client_id(run_id, "device"), clean_session=False)
    client.reconnect_delay_set(transport.RETRY_MIN_DELAY, transport.RETRY_MAX_DELAY)

    def on_connect(client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            LOGGER.warning("connection refused run=%s code=%s", run_id, reason_code)
            return
        client.subscribe(command_topic, qos=transport.QOS)

    def on_subscribe(client, userdata, mid, reason_codes, properties):
        LOGGER.info("subscribed to %s on %s:%s as %s granted_qos=%s", command_topic, host, port,
                    transport.client_id(run_id, "device"), [code.value for code in reason_codes])

    def on_disconnect(client, userdata, flags, reason_code, properties):
        LOGGER.warning("disconnected run=%s reason=%s", run_id, reason_code)

    def on_message(client, userdata, message):
        result = simulator.handle(message.topic, message.payload, message.qos)
        if result is None:
            return
        state_topic, report = result
        info = client.publish(state_topic, transport.encode(report), qos=transport.QOS)
        LOGGER.info("reported run=%s device=%s event_id=%s command_event_id=%s status=%s rc=%s",
                    run_id, report["device_id"], report["event_id"], report["command_event_id"],
                    report["status"], info.rc)

    client.on_connect = on_connect
    client.on_subscribe = on_subscribe
    client.on_disconnect = on_disconnect
    client.on_message = on_message
    signal.signal(signal.SIGTERM, lambda *args: client.disconnect())
    LOGGER.info("starting run=%s broker=%s:%s", run_id, host, port)
    client.connect_async(host, port, keepalive=60)
    try:
        client.loop_forever(retry_first_connection=True)
    except KeyboardInterrupt:
        client.disconnect()
    LOGGER.info("stopped run=%s", run_id)
    return 0


if __name__ == "__main__":
    sys.exit(main())

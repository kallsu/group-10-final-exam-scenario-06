"""S06 MQTT transport settings: broker, run namespace, topics, client IDs, QoS.

Required by SCENARIO.md: test.mosquitto.org:1883, QoS 1, UTF-8 JSON with an
event_id field, namespace 128-354/s06/{run_id}, client IDs s06-{run_id}-{role}
and topic suffixes /telemetry/{device_id}, /command/{device_id} and
/state/{device_id}.
"""

from __future__ import annotations

import json
import os
import re

import paho.mqtt.client as mqtt

from mqtt_connection import MqttConnection

DEFAULT_HOST = "test.mosquitto.org"
DEFAULT_PORT = 1883
QOS = 1
# The public test broker sometimes drops a new connection before the MQTT
# handshake, so retry every 1 to 4 s and allow up to 60 s to connect.
CONNECT_TIMEOUT = 60
RETRY_MIN_DELAY, RETRY_MAX_DELAY = 1, 4
ACK_TIMEOUT = 30
TOPIC_KINDS = ("telemetry", "command", "state")

# Letters, digits and hyphens only, so the run ID is safe in topics and client IDs.
_RUN_ID = re.compile(r"[A-Za-z0-9-]{1,64}")
_ROLE = re.compile(r"[a-z0-9-]{1,32}")


def check_run_id(run_id: object) -> str:
    if type(run_id) is not str or not _RUN_ID.fullmatch(run_id):
        raise ValueError("run_id must be 1-64 letters, digits or hyphens")
    return run_id


def run_id_from(value: str | None) -> str:
    """Use the given run ID, else S06_RUN_ID from the environment."""
    run_id = value or os.getenv("S06_RUN_ID")
    if not run_id:
        raise ValueError("Set S06_RUN_ID or pass --run-id (use a fresh random value per run)")
    return check_run_id(run_id)


def broker() -> tuple[str, int]:
    """Broker host and port; S06_MQTT_HOST/S06_MQTT_PORT override the default."""
    host = os.getenv("S06_MQTT_HOST") or DEFAULT_HOST
    port = int(os.getenv("S06_MQTT_PORT") or DEFAULT_PORT)
    return host, port


def namespace(run_id: str) -> str:
    return f"128-354/s06/{check_run_id(run_id)}"


def topic(run_id: str, kind: str, device_id: object) -> str:
    if kind not in TOPIC_KINDS:
        raise ValueError(f"Unknown topic kind: {kind!r}")
    if type(device_id) is not str or not device_id or any(c in device_id for c in "/+#"):
        raise ValueError(f"device_id cannot be used in a topic: {device_id!r}")
    return f"{namespace(run_id)}/{kind}/{device_id}"


def observer_topics(run_id: str) -> list[str]:
    """One-level wildcard (+) for every device under each topic kind."""
    return [f"{namespace(run_id)}/{kind}/+" for kind in TOPIC_KINDS]


def client_id(run_id: str, role: str) -> str:
    if not _ROLE.fullmatch(role):
        raise ValueError(f"Invalid client role: {role!r}")
    return f"s06-{check_run_id(run_id)}-{role}"


def encode(message: dict) -> bytes:
    """UTF-8 JSON; every S06 message carries an event_id field."""
    if not isinstance(message, dict) or "event_id" not in message:
        raise ValueError("MQTT messages must be JSON objects with an event_id")
    return json.dumps(message, ensure_ascii=False).encode("utf-8")


def connect(run_id: str, role: str, *, on_connect=None, on_message=None,
            on_subscribe=None, timeout: float = CONNECT_TIMEOUT) -> MqttConnection:
    """Start one MQTT client (the starter's MqttConnection) and wait until connected."""
    host, port = broker()
    connection = MqttConnection(client_id(run_id, role), on_connect, on_message,
                                host=host, port=port)
    # The starter backs off up to 30 s between attempts; retry sooner here.
    connection.client.reconnect_delay_set(min_delay=RETRY_MIN_DELAY, max_delay=RETRY_MAX_DELAY)
    if on_subscribe is not None:
        connection.client.on_subscribe = on_subscribe
    connection.start()
    if not connection.connected.wait(timeout):
        connection.stop()
        raise ConnectionError(f"Could not connect to MQTT broker {host}:{port} within {timeout:g} s")
    return connection


def publish(connection: MqttConnection, topic_name: str, message: dict,
            timeout: float = ACK_TIMEOUT) -> None:
    """Publish with QoS 1 and wait for the broker's acknowledgement (PUBACK)."""
    info = connection.client.publish(topic_name, encode(message), qos=QOS)
    if info.rc != mqtt.MQTT_ERR_SUCCESS:
        raise ConnectionError(f"Publish was not queued (rc={info.rc})")
    info.wait_for_publish(timeout)
    if not info.is_published():
        raise TimeoutError(f"No broker acknowledgement within {timeout:g} s")

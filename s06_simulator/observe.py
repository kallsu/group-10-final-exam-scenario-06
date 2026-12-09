"""Independent MQTT observer for one S06 run.

Subscribes with its own client ID (s06-{run_id}-observer) to the run's
telemetry, command and state topics and writes one JSON line per message with
the topic, the UTC time it was observed, the event ID and the payload.

    python -m s06_simulator.observe --output observer.jsonl
    python -m s06_simulator.observe --count 3 --timeout 60

It only reads. It never publishes, so it cannot change what it observes.
"""

from __future__ import annotations

import argparse
import json
import logging
import queue
import sys
import time
from datetime import datetime, timezone

from s06_simulator import transport


def record(topic_name: str, payload: bytes, qos: int, retain: bool,
           observed_at: datetime | None = None) -> dict:
    """Describe one received MQTT message as a JSON-serialisable record."""
    moment = observed_at or datetime.now(timezone.utc)
    text = payload.decode("utf-8", errors="replace")
    try:
        body = json.loads(text)
    except json.JSONDecodeError:
        body = text  # keep non-JSON payloads as text
    event_id = body.get("event_id") if isinstance(body, dict) else None
    return {
        "observed_at": moment.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "topic": topic_name,
        "qos": qos,
        "retain": retain,
        "event_id": event_id if isinstance(event_id, str) else None,
        "payload": body,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Observe one S06 run's MQTT topics.")
    parser.add_argument("--run-id", help="run ID (default: S06_RUN_ID)")
    parser.add_argument("--output", help="also append each JSON line to this file")
    parser.add_argument("--count", type=int, help="stop after this many messages")
    parser.add_argument("--timeout", type=float, help="stop after this many seconds")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")

    try:
        run_id = transport.run_id_from(args.run_id)
        topics = transport.observer_topics(run_id)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    received: queue.Queue = queue.Queue()

    def on_connect(client):
        # Runs on every (re)connection, so the subscriptions are restored.
        client.subscribe([(name, transport.QOS) for name in topics])

    def on_message(client, message):
        received.put(record(message.topic, message.payload, message.qos, bool(message.retain)))

    host, port = transport.broker()

    def on_subscribe(client, userdata, mid, reason_codes, properties):
        granted = [code.value for code in reason_codes]  # 1 means QoS 1 granted
        print(f"subscribed to {', '.join(topics)} on {host}:{port} as "
              f"{transport.client_id(run_id, 'observer')} granted_qos={granted}",
              file=sys.stderr, flush=True)

    try:
        connection = transport.connect(run_id, "observer", on_connect=on_connect,
                                       on_message=on_message, on_subscribe=on_subscribe)
    except ConnectionError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    output = open(args.output, "a", encoding="utf-8") if args.output else None
    deadline = time.monotonic() + args.timeout if args.timeout else None
    seen = 0
    try:
        while args.count is None or seen < args.count:
            wait = 0.5 if deadline is None else min(0.5, deadline - time.monotonic())
            if wait <= 0:
                break
            try:
                line = json.dumps(received.get(timeout=wait), ensure_ascii=False)
            except queue.Empty:
                continue
            print(line, flush=True)
            if output:
                output.write(line + "\n")
                output.flush()
            seen += 1
    except KeyboardInterrupt:
        pass
    finally:
        connection.stop()
        if output:
            output.close()
    print(f"observed {seen} message(s)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Inject a synthetic S06 case or fixture as telemetry over MQTT.

Examples (from the repository root, with S06_RUN_ID set):

    python -m s06_simulator.inject --case S06-C20
    python -m s06_simulator.inject --case S06-C05 --fresh
    python -m s06_simulator.inject --fixture S06-X21 --dry-run

Fixture event IDs and device IDs are kept unless --fresh is given, which
replaces each event ID with a new UUID for a rerun. run_id in the payload is
set to the active run so it matches the topic namespace. Invalid fixtures are
sent unchanged so that ingestion validation can reject them. Command fixtures
are refused here: commands must go through the authorised control path.
"""

from __future__ import annotations

import argparse
import copy
import json
import logging
import sys
from pathlib import Path
from uuid import uuid4

from s06_simulator import suppliers, transport
from s06_simulator.registry import SENSOR_UNITS

FIXTURE_FILE = Path(__file__).resolve().parents[1] / "fixtures" / "scenario-cases.yml"
TELEMETRY_KINDS = {"valid_telemetry", "invalid_telemetry", "recovery"}


class RefusedFixture(ValueError):
    """The fixture is not telemetry, so this tool does not publish it."""


def load_matrix(path: Path = FIXTURE_FILE) -> dict:
    # The course matrix is written as JSON, which is also valid YAML.
    with path.open(encoding="utf-8") as stream:
        return json.load(stream)


def fixtures_for(matrix: dict, *, case_id: str | None = None,
                 fixture_id: str | None = None) -> list[dict]:
    """Return the fixtures for one case ID or one fixture ID."""
    by_id = {fixture["id"]: fixture for fixture in matrix["fixtures"]}
    if fixture_id is not None:
        if fixture_id not in by_id:
            raise ValueError(f"Unknown fixture ID: {fixture_id}")
        return [by_id[fixture_id]]
    cases = {case["id"]: case for case in matrix["public_cases"]}
    if case_id not in cases:
        raise ValueError(f"Unknown case ID: {case_id}")
    return [by_id[item] for item in cases[case_id]["fixture_ids"]]


def plan(fixture: dict, run_id: str, *, fresh: bool = False) -> list[tuple[str, dict]]:
    """Return the (topic, message) pairs that injecting this fixture publishes."""
    if fixture["kind"] not in TELEMETRY_KINDS:
        raise RefusedFixture(
            f"{fixture['id']} is a {fixture['kind']} fixture, not telemetry. "
            "Commands go through the authorised control path, and stopwatch "
            "records are not published.")
    payload = fixture["payload"]

    if "supplier_profiles" in payload:
        # S06-C05: one reading per supplier profile, each normalised by its adapter.
        field = next((name for name, unit in SENSOR_UNITS.items() if unit == payload["unit"]), None)
        if field is None:
            raise ValueError(f"No sensor field uses unit {payload['unit']!r}")
        messages = []
        for supplier in payload["supplier_profiles"]:
            raw = suppliers.SAMPLES[supplier](payload["device_id"], field,
                                              payload["sensor_value"], payload["timestamp"])
            event_id = str(uuid4()) if fresh else f"{payload['event_id']}-{supplier.lower()}"
            event = suppliers.normalise(supplier, raw, event_id=event_id, run_id=run_id)
            messages.append((transport.topic(run_id, "telemetry", event["device_id"]), event))
        return messages

    event = copy.deepcopy(payload)
    event["run_id"] = run_id
    if fresh:
        event["event_id"] = str(uuid4())
    return [(transport.topic(run_id, "telemetry", event.get("device_id")), event)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inject an S06 case or fixture over MQTT.")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--case", help="case ID, for example S06-C20")
    target.add_argument("--fixture", help="fixture ID, for example S06-X20")
    parser.add_argument("--run-id", help="run ID (default: S06_RUN_ID)")
    parser.add_argument("--fresh", action="store_true", help="use a new UUID for each event ID")
    parser.add_argument("--dry-run", action="store_true", help="print the messages without publishing")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")

    try:
        run_id = transport.run_id_from(args.run_id)
        chosen = fixtures_for(load_matrix(), case_id=args.case, fixture_id=args.fixture)
        messages = [(fixture["id"], topic_name, message)
                    for fixture in chosen
                    for topic_name, message in plan(fixture, run_id, fresh=args.fresh)]
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.dry_run:
        for fixture_id, topic_name, message in messages:
            print(json.dumps({"fixture_id": fixture_id, "topic": topic_name,
                              "qos": transport.QOS, "payload": message}, ensure_ascii=False))
        return 0

    host, port = transport.broker()
    try:
        connection = transport.connect(run_id, "injector")
    except ConnectionError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    try:
        print(f"connected to {host}:{port} as {transport.client_id(run_id, 'injector')}")
        for fixture_id, topic_name, message in messages:
            transport.publish(connection, topic_name, message)
            print(f"published {fixture_id} event_id={message.get('event_id')} "
                  f"topic={topic_name} qos={transport.QOS} broker_ack=yes")
    except (ConnectionError, TimeoutError, RuntimeError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        connection.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())

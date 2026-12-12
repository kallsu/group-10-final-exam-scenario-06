"""Repeatable S06 fixture runner: known state, injection and independent capture.

    python -m s06_simulator.runner --case S06-C20
    python -m s06_simulator.runner --case S06-C23 --deliveries 2 --linger 10
    python -m s06_simulator.runner --case S06-C24 --follow-up
    python -m s06_simulator.runner --case S06-C20 --fresh --output capture.jsonl

1. Known state: if S06_RAW_DB and/or DATABASE_URL are set, the event IDs about
   to be published must be absent for this run, otherwise nothing is published
   (run `python -m s06_simulator.reset` first, or use --fresh).
2. Its own subscriber (s06-{run_id}-runner) listens to the run's telemetry,
   command and state topics, separately from the publisher.
3. The fixtures are published with the PR 02 injection rules (client
   s06-{run_id}-injector, QoS 1), each one --deliveries times.
4. It waits until the broker has delivered every published copy back to the
   subscriber, then keeps listening for --linger seconds for commands and
   state reports.

Exit status: 0 when every copy was observed, 1 when not, 2 for a refused run.
"""

from __future__ import annotations

import argparse
import copy
import json
import logging
import os
import queue
import sys
import threading
import time
from datetime import datetime, timezone
from uuid import uuid4

from s06_simulator import inject, observe, reset, transport


def plan_run(matrix: dict, run_id: str, *, case_id: str | None = None,
             fixture_id: str | None = None, fresh: bool = False,
             follow_up: bool = False) -> list[tuple[str, str, dict]]:
    """Return (fixture ID, topic, message) for every message the run publishes."""
    fixtures = inject.fixtures_for(matrix, case_id=case_id, fixture_id=fixture_id)
    messages = []
    for fixture in fixtures:
        if not follow_up:
            messages += [(fixture["id"], topic_name, message)
                         for topic_name, message in inject.plan(fixture, run_id, fresh=fresh)]
            continue
        # S06-X24: the fresh event that is published after writes are restored.
        follow = fixture["payload"].get("fresh_payload")
        if not isinstance(follow, dict):
            raise ValueError(f"{fixture['id']} has no follow-up (fresh_payload) event")
        message = copy.deepcopy(follow)
        message["run_id"] = run_id
        if fresh:
            message["event_id"] = str(uuid4())
        messages.append((fixture["id"], transport.topic(run_id, "telemetry", message["device_id"]),
                         message))
    return messages


def known_state(run_id: str, event_ids: list[str], raw_db: str | None,
                database_url: str | None) -> tuple[bool | None, list[str]]:
    """Check that the event IDs are absent for this run.

    Returns (True, notes) when absent, (False, notes) when any is stored and
    (None, notes) when no storage is configured, so nothing was checked.
    """
    if not raw_db and not database_url:
        return None, ["storage check skipped: S06_RAW_DB and DATABASE_URL are not set"]
    notes, clean = [], True
    if raw_db:
        count = reset.raw_count(raw_db, run_id, event_ids)
        notes.append(f"raw journal: {'no journal file yet' if count is None else f'{count} stored'}")
        clean = clean and not count
    if database_url:
        for table, count in reset.sql_counts(database_url, run_id, event_ids).items():
            notes.append(f"postgres {table}: {'no such table' if count is None else f'{count} stored'}")
            clean = clean and not count
    return clean, notes


def observed_counts(records: list[dict], published: list[tuple[str, str, dict]]) -> dict:
    """Count how many times the broker delivered each published (topic, event ID)."""
    wanted = {(topic_name, message.get("event_id")) for _, topic_name, message in published}
    counts = dict.fromkeys(wanted, 0)
    for record in records:
        key = (record["topic"], record["event_id"])
        if key in counts:
            counts[key] += 1
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run one S06 case or fixture from a known state.")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--case", help="case ID, for example S06-C20")
    target.add_argument("--fixture", help="fixture ID, for example S06-X20")
    parser.add_argument("--run-id", help="run ID (default: S06_RUN_ID)")
    parser.add_argument("--fresh", action="store_true", help="use a new UUID for each event ID")
    parser.add_argument("--follow-up", action="store_true", help="publish the fixture's fresh_payload (S06-X24)")
    parser.add_argument("--deliveries", type=int, default=1, choices=range(1, 6),
                        help="publish each message this many times (2 for S06-C23)")
    parser.add_argument("--linger", type=float, default=0, help="keep capturing this many seconds")
    parser.add_argument("--timeout", type=float, default=90, help="seconds to wait for the broker")
    parser.add_argument("--output", help="also write every captured message to this JSON-lines file")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)  # show each line at once, even in a pipe or log

    try:
        run_id = transport.run_id_from(args.run_id)
        published = plan_run(inject.load_matrix(), run_id, case_id=args.case,
                             fixture_id=args.fixture, fresh=args.fresh, follow_up=args.follow_up)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    label = args.case or args.fixture
    event_ids = sorted({message.get("event_id") for _, _, message in published
                        if isinstance(message.get("event_id"), str)})
    print(f"run_id={run_id} target={label} events={','.join(event_ids)} deliveries={args.deliveries}")

    # 1. Known state.
    try:
        clean, notes = known_state(run_id, event_ids, os.getenv("S06_RAW_DB"), os.getenv("DATABASE_URL"))
    except Exception as exc:  # type only, never connection details
        print(f"error: storage check failed ({type(exc).__name__})", file=sys.stderr)
        return 2
    for note in notes:
        print(f"known state: {note}")
    if clean is False:
        print("error: these event IDs are already stored for this run; run "
              f"`python -m s06_simulator.reset --run-id {run_id}` first or use --fresh", file=sys.stderr)
        return 2

    # 2. Independent subscriber.
    received: queue.Queue = queue.Queue()
    subscribed = threading.Event()
    topics = transport.observer_topics(run_id)
    try:
        capture = transport.connect(
            run_id, "runner",
            on_connect=lambda client: client.subscribe([(name, transport.QOS) for name in topics]),
            on_message=lambda client, message: received.put(observe.record(
                message.topic, message.payload, message.qos, bool(message.retain))),
            on_subscribe=lambda *details: subscribed.set(), timeout=args.timeout)
    except ConnectionError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    records: list[dict] = []
    result = "fail"
    try:
        if not subscribed.wait(args.timeout):
            print("error: subscription was not confirmed", file=sys.stderr)
            return 1
        print(f"capturing {', '.join(topics)} as {transport.client_id(run_id, 'runner')}")

        # 3. Publish.
        publisher = transport.connect(run_id, "injector", timeout=args.timeout)
        try:
            for _ in range(args.deliveries):
                for fixture_id, topic_name, message in published:
                    transport.publish(publisher, topic_name, message)
                    print(f"published {fixture_id} event_id={message.get('event_id')} "
                          f"topic={topic_name} at={datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')} broker_ack=yes")
        finally:
            publisher.stop()

        # 4. Wait for every copy, then linger.
        deadline = time.monotonic() + args.timeout
        while time.monotonic() < deadline:
            counts = observed_counts(records, published)
            if all(count >= args.deliveries for count in counts.values()):
                break
            try:
                records.append(received.get(timeout=0.5))
            except queue.Empty:
                pass
        linger_end = time.monotonic() + args.linger
        while time.monotonic() < linger_end:
            try:
                records.append(received.get(timeout=0.2))
            except queue.Empty:
                pass
        while not received.empty():
            records.append(received.get())
        counts = observed_counts(records, published)
        result = "pass" if all(count >= args.deliveries for count in counts.values()) else "fail"
    except (ConnectionError, TimeoutError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        capture.stop()
        if args.output:
            with open(args.output, "a", encoding="utf-8") as stream:
                for record in records:
                    stream.write(json.dumps(record, ensure_ascii=False) + "\n")

    for (topic_name, event_id), count in sorted(counts.items(), key=lambda item: item[0][1] or ""):
        first = next((r["observed_at"] for r in records
                      if r["topic"] == topic_name and r["event_id"] == event_id), None)
        print(f"observed event_id={event_id} topic={topic_name} copies={count} first_at={first}")
    others = [r for r in records if "/telemetry/" not in r["topic"]]
    for record in others:
        print(f"also captured topic={record['topic']} event_id={record['event_id']}")
    print(f"result={result} captured={len(records)} storage_check="
          f"{'skipped' if clean is None else 'absent'}")
    return 0 if result == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())

"""Scoped reset: delete one synthetic run's stored data and nothing else.

    python -m s06_simulator.reset --run-id <run> --dry-run   # count only
    python -m s06_simulator.reset --run-id <run>             # delete

The run ID must be given on the command line; S06_RUN_ID is deliberately
ignored so a reset cannot hit the wrong run by accident. Only rows whose
run_id equals that value are deleted, from:

- the raw journal file (S06_RAW_DB or --raw-db), table raw_events
- PostgreSQL (DATABASE_URL): s06_processed_readings, s06_raw_events,
  s06_state_reports and s06_commands, in one transaction

Schemas are never changed. Deleting is permanent. The device keeps its
state in memory, so restarting `python -m s06_simulator.device` resets it.
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from pathlib import Path

from s06_simulator import transport

RAW_TABLE = "raw_events"
# Child table first: s06_processed_readings references s06_raw_events.
SQL_TABLES = ("s06_processed_readings", "s06_raw_events", "s06_state_reports", "s06_commands")
# Tables that hold telemetry event IDs (used by the runner's known-state check).
SQL_EVENT_TABLES = ("s06_raw_events", "s06_processed_readings")


def _raw_connection(path: str | Path, mode: str) -> sqlite3.Connection:
    # mode=ro / mode=rw never create a missing file.
    return sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode={mode}", uri=True, timeout=5)


def raw_count(path: str | Path, run_id: str, event_ids: list[str] | None = None) -> int | None:
    """Rows for the run (optionally only these event IDs); None if there is no journal."""
    run_id = transport.check_run_id(run_id)
    if not Path(path).is_file():
        return None
    if event_ids == []:
        return 0
    connection = _raw_connection(path, "ro")
    try:
        if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                              (RAW_TABLE,)).fetchone() is None:
            return 0
        query, params = f"SELECT count(*) FROM {RAW_TABLE} WHERE run_id = ?", [run_id]
        if event_ids is not None:
            query += f" AND event_id IN ({','.join('?' * len(event_ids))})"
            params += list(event_ids)
        return connection.execute(query, params).fetchone()[0]
    finally:
        connection.close()


def raw_delete(path: str | Path, run_id: str) -> int:
    """Delete the run's rows from the raw journal; return how many were deleted."""
    run_id = transport.check_run_id(run_id)
    if not Path(path).is_file():
        return 0
    connection = _raw_connection(path, "rw")
    try:
        with connection:
            if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                                  (RAW_TABLE,)).fetchone() is None:
                return 0
            return connection.execute(f"DELETE FROM {RAW_TABLE} WHERE run_id = ?", (run_id,)).rowcount
    finally:
        connection.close()


def _existing_tables(connection, tables) -> list[str]:
    return [table for table in tables
            if connection.execute("SELECT to_regclass(%s)", (f"public.{table}",)).fetchone()[0]]


def sql_counts(database_url: str, run_id: str,
               event_ids: list[str] | None = None) -> dict[str, int | None]:
    """Rows per S06 table for the run; None for a table that does not exist yet.

    With event_ids, only the telemetry tables are counted, for those IDs only.
    """
    import psycopg

    run_id = transport.check_run_id(run_id)
    tables = SQL_EVENT_TABLES if event_ids is not None else SQL_TABLES
    counts: dict[str, int | None] = dict.fromkeys(tables)
    with psycopg.connect(database_url, connect_timeout=5) as connection:
        for table in _existing_tables(connection, tables):
            if event_ids is None:
                row = connection.execute(f"SELECT count(*) FROM {table} WHERE run_id = %s",
                                         (run_id,)).fetchone()
            else:
                row = connection.execute(
                    f"SELECT count(*) FROM {table} WHERE run_id = %s AND event_id = ANY(%s)",
                    (run_id, list(event_ids))).fetchone()
            counts[table] = row[0]
    return counts


def sql_delete(database_url: str, run_id: str) -> dict[str, int]:
    """Delete the run's rows from every existing S06 table in one transaction."""
    import psycopg

    run_id = transport.check_run_id(run_id)
    deleted: dict[str, int] = {}
    with psycopg.connect(database_url, connect_timeout=5) as connection:
        with connection.transaction():
            for table in _existing_tables(connection, SQL_TABLES):
                deleted[table] = connection.execute(
                    f"DELETE FROM {table} WHERE run_id = %s", (run_id,)).rowcount
    return deleted


def _show(label: str, counts: dict) -> None:
    for name, value in counts.items():
        print(f"{label} {name}: {'no such table/file' if value is None else value}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Delete one synthetic run's stored S06 data.")
    parser.add_argument("--run-id", required=True, help="the run to reset (required, not read from S06_RUN_ID)")
    parser.add_argument("--raw-db", default=os.getenv("S06_RAW_DB"), help="raw journal (default: S06_RAW_DB)")
    parser.add_argument("--dry-run", action="store_true", help="only count the run's rows")
    args = parser.parse_args(argv)
    database_url = os.getenv("DATABASE_URL")
    try:
        run_id = transport.check_run_id(args.run_id)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if not args.raw_db and not database_url:
        print("error: set S06_RAW_DB (or --raw-db) and/or DATABASE_URL", file=sys.stderr)
        return 2

    print(f"run_id={run_id} dry_run={'yes' if args.dry_run else 'no'}")
    try:
        before = {}
        if args.raw_db:
            before[f"raw journal {RAW_TABLE}"] = raw_count(args.raw_db, run_id)
        if database_url:
            before.update({f"postgres {t}": n for t, n in sql_counts(database_url, run_id).items()})
        _show("before", before)
        if args.dry_run:
            return 0
        if args.raw_db:
            print(f"deleted raw journal {RAW_TABLE}: {raw_delete(args.raw_db, run_id)}")
        if database_url:
            for table, count in sql_delete(database_url, run_id).items():
                print(f"deleted postgres {table}: {count}")
        after = {}
        if args.raw_db:
            after[f"raw journal {RAW_TABLE}"] = raw_count(args.raw_db, run_id)
        if database_url:
            after.update({f"postgres {t}": n for t, n in sql_counts(database_url, run_id).items()})
        _show("after", after)
    except Exception as exc:  # report the type only, never connection details
        print(f"error: reset failed ({type(exc).__name__}); nothing is reported as deleted "
              "unless a 'deleted' line was printed", file=sys.stderr)
        return 1
    print("device state: restart `python -m s06_simulator.device` to reset it")
    return 0


if __name__ == "__main__":
    sys.exit(main())

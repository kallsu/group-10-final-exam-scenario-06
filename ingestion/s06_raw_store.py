"""Durable, run-scoped SQLite acceptance journal, independent of PostgreSQL."""

from contextlib import contextmanager
from datetime import datetime
import json
from pathlib import Path
import sqlite3

from ingestion.s06_data import RawEvent


class SQLiteRawStore:
    def __init__(self, path: str | Path):
        if str(path) == ':memory:':
            raise ValueError('Raw storage requires a durable file')
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as connection:
            connection.execute('PRAGMA journal_mode=WAL')
            connection.execute('''CREATE TABLE IF NOT EXISTS raw_events (
                run_id TEXT NOT NULL, event_id TEXT NOT NULL,
                device_id TEXT NOT NULL, observed_at TEXT NOT NULL,
                received_at TEXT NOT NULL, payload TEXT NOT NULL,
                PRIMARY KEY (run_id, event_id))''')

    @contextmanager
    def _connection(self):
        connection = sqlite3.connect(self.path, timeout=5)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute('PRAGMA synchronous=FULL')
            with connection:
                yield connection
        finally:
            connection.close()

    def insert(self, event: RawEvent) -> bool:
        return self.insert_wire(event, json.dumps(event.payload, ensure_ascii=False,
                                                  allow_nan=False))

    def insert_wire(self, event: RawEvent, wire_json: str) -> bool:
        """Commit before returning true; never replace an existing event."""
        with self._connection() as connection:
            inserted = connection.execute('''INSERT INTO raw_events
                (run_id,event_id,device_id,observed_at,received_at,payload)
                VALUES (?,?,?,?,?,?) ON CONFLICT (run_id,event_id) DO NOTHING''',
                (event.run_id, event.event_id, event.device_id,
                 event.observed_at.isoformat(), event.received_at.isoformat(), wire_json)
            ).rowcount == 1
        return inserted

    def get(self, run_id: str, event_id: str) -> RawEvent | None:
        with self._connection() as connection:
            row = connection.execute('SELECT * FROM raw_events WHERE run_id=? AND event_id=?',
                                     (run_id, event_id)).fetchone()
        if row is None:
            return None
        return RawEvent(row['run_id'], row['event_id'], row['device_id'],
                        datetime.fromisoformat(row['observed_at']),
                        datetime.fromisoformat(row['received_at']), json.loads(row['payload']))

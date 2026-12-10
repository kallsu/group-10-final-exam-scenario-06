"""PR 05 write adapter for the existing PR 03 PostgreSQL schema."""

from dataclasses import asdict

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.types.json import Jsonb

from ingestion.s06_validation import ValidatedEvent


class StoredEventConflict(RuntimeError):
    """The SQL identity already belongs to a different accepted payload."""


class PostgreSQLSink:
    def __init__(self, database_url: str):
        self.database_url = database_url

    def _connection(self):
        options = conninfo_to_dict(self.database_url).get('options', '')
        return psycopg.connect(self.database_url, connect_timeout=5,
                               options=options + ' -c statement_timeout=5000')

    def write(self, event: ValidatedEvent) -> bool:
        raw = event.raw
        # Supply the original JSON to PostgreSQL, preserving numeric precision.
        payload = Jsonb(raw.payload, dumps=lambda _: event.wire_json)
        with self._connection() as connection:
            connection.execute('''INSERT INTO s06_raw_events
                (run_id,event_id,device_id,observed_at,received_at,payload)
                VALUES (%s,%s,%s,%s,%s,%s)
                ON CONFLICT (run_id,event_id) DO NOTHING''',
                (raw.run_id, raw.event_id, raw.device_id, raw.observed_at, raw.received_at, payload))
            matches = connection.execute('''SELECT device_id=%s AND observed_at=%s
                AND payload=%s FROM s06_raw_events WHERE run_id=%s AND event_id=%s''',
                (raw.device_id, raw.observed_at, payload, raw.run_id, raw.event_id)).fetchone()
            if matches is None or not matches[0]:
                raise StoredEventConflict('stored_event_conflict')
        # Raw SQL commit is separate too: processed rollback cannot remove it.
        row = asdict(event.reading())
        columns = ','.join(row)
        placeholders = ','.join(f'%({key})s' for key in row)
        with self._connection() as connection:
            inserted = connection.execute(
                f'INSERT INTO s06_processed_readings ({columns}) VALUES ({placeholders}) '
                'ON CONFLICT (run_id,event_id) DO NOTHING', row).rowcount == 1
        return inserted

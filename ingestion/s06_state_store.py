"""Append-only PR 08 SQL writes. Controller records and reports stay separate."""
from datetime import datetime, timezone
import json

from psycopg.types.json import Jsonb

from ingestion.s06_sql_store import PostgreSQLSink, StoredEventConflict
from ingestion.s06_state_validation import decode, validate_command


class StateRepository(PostgreSQLSink):
    def record_command(self, payload, *, metadata=None, recorded_at=None) -> bool:
        # Copy/check JSON at this boundary, including optional controller metadata.
        payload = decode(json.dumps(payload, ensure_ascii=False, allow_nan=False).encode('utf-8'))
        validate_command(payload)
        metadata = decode(json.dumps({} if metadata is None else metadata,
                                     ensure_ascii=False, allow_nan=False).encode('utf-8'))
        recorded_at = recorded_at or datetime.now(timezone.utc)
        if recorded_at.tzinfo is None:
            raise ValueError('recorded_at must include timezone')
        key = (payload['run_id'], payload['device_id'], payload['event_id'])
        with self._connection() as connection:
            inserted = connection.execute('''INSERT INTO s06_commands
                (run_id,device_id,command_event_id,command,recorded_at,payload,metadata)
                VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
                (*key, payload['command'], recorded_at, Jsonb(payload), Jsonb(metadata))).rowcount == 1
            matches = connection.execute('''SELECT payload=%s AND metadata=%s FROM s06_commands
                WHERE run_id=%s AND device_id=%s AND command_event_id=%s''',
                (Jsonb(payload), Jsonb(metadata), *key)).fetchone()
            if matches is None or not matches[0]:
                raise StoredEventConflict('command_record_conflict')
        return inserted

    def insert_report(self, report) -> bool:
        with self._connection() as connection:
            inserted = connection.execute('''INSERT INTO s06_state_reports
                (run_id,device_id,event_id,payload_hash,command_event_id,command,status,
                 reported_at,received_at,payload) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT DO NOTHING''',
                (report.run_id, report.device_id, report.event_id, report.payload_hash,
                 report.command_event_id, report.command, report.status, report.reported_at,
                 report.received_at, Jsonb(report.payload))).rowcount == 1
        return inserted

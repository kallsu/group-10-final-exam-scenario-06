"""PR 06 read-only adapter for the existing S06 processed-reading schema.

Consumes the read methods of ProcessedReadingStore. No schema or write logic
belongs here; canonical persistence remains with ingestion/storage.
"""
from contextlib import contextmanager
import re

import psycopg
from psycopg.rows import dict_row

from ingestion.s06_data import ProcessedReading
from s06_simulator.registry import DEVICES, SENSOR_UNITS


COLUMNS = ('run_id,event_id,device_id,observed_at,processed_at,sensor_field,'
           'numeric_value,boolean_value,unit,status,supplier,source_id,source_status')


class ReadUnavailable(RuntimeError):
    """Safe read-boundary failure, without connection or query details."""


class PostgreSQLReader:
    def __init__(self, database_url: str):
        self.database_url = database_url

    @contextmanager
    def _connection(self):
        with psycopg.connect(self.database_url, connect_timeout=5,
                             row_factory=dict_row) as connection:
            # First statement in this new transaction. Even accidental writes
            # against regular tables are rejected by PostgreSQL.
            connection.execute('SET TRANSACTION READ ONLY')
            connection.execute("SET LOCAL statement_timeout = '5s'")
            yield connection

    @staticmethod
    def _check_run(run_id):
        if not isinstance(run_id, str) or not re.fullmatch(r'[A-Za-z0-9-]{1,64}', run_id):
            raise ValueError('Invalid run ID')

    def get(self, run_id: str, event_id: str) -> ProcessedReading | None:
        self._check_run(run_id)
        if not isinstance(event_id, str) or not event_id.strip() or not event_id.isprintable():
            raise ValueError('Invalid event ID')
        try:
            with self._connection() as connection:
                row = connection.execute(
                    f'SELECT {COLUMNS} FROM s06_processed_readings '
                    'WHERE run_id=%s AND event_id=%s', (run_id, event_id)).fetchone()
            return ProcessedReading(**row) if row is not None else None
        except psycopg.Error:
            raise ReadUnavailable('Reading service unavailable') from None

    def list_readings(self, run_id: str, *, device_id: str | None = None,
                      sensor_field: str | None = None, limit: int = 100) -> list[ProcessedReading]:
        self._check_run(run_id)
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError('Limit must be 1–100')
        if device_id is not None and device_id not in DEVICES:
            raise ValueError('Unknown device')
        if sensor_field is not None and sensor_field not in SENSOR_UNITS:
            raise ValueError('Unknown sensor field')
        clauses, values = ['run_id=%s'], [run_id]
        if device_id is not None:
            clauses.append('device_id=%s')
            values.append(device_id)
        if sensor_field is not None:
            clauses.append('sensor_field=%s')
            values.append(sensor_field)
        values.append(limit)
        try:
            with self._connection() as connection:
                rows = connection.execute(
                    f'SELECT {COLUMNS} FROM s06_processed_readings WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY observed_at DESC,event_id ASC LIMIT %s', values).fetchall()
            return [ProcessedReading(**row) for row in rows]
        except psycopg.Error:
            raise ReadUnavailable('Reading service unavailable') from None

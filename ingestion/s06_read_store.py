"""Dashboard read adapters. Reuse Kai's PR 06 telemetry reader unchanged."""
import psycopg

from dashboard.sql_reader import PostgreSQLReader, ReadUnavailable
from s06_simulator.registry import DEVICES

CORRELATION = """CASE WHEN c.command_event_id IS NULL THEN 'unmatched'
    WHEN c.command IS NOT DISTINCT FROM r.command THEN 'matched'
    ELSE 'mismatch' END AS correlation_status"""
REPORT_ORDER = 'r.reported_at DESC,r.received_at DESC,r.event_id ASC,r.payload_hash ASC'


class MonitoringReadAdapter(PostgreSQLReader):
    """PR 03 get/list_readings contract, already consumed by PR 06."""


class ControlReadAdapter(PostgreSQLReader):
    @staticmethod
    def _scope(run_id, device_id=None, command_event_id=None, limit=100):
        PostgreSQLReader._check_run(run_id)
        if device_id is not None and (type(device_id) is not str or device_id not in DEVICES):
            raise ValueError('Unknown device')
        if command_event_id is not None and (type(command_event_id) is not str
                or not command_event_id.strip() or not command_event_id.isprintable()
                or len(command_event_id) > 200):
            raise ValueError('Invalid command ID')
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError('Limit must be 1–100')

    def _read(self, query, values):
        try:
            with self._connection() as connection:
                return connection.execute(query, values).fetchall()
        except psycopg.Error:
            raise ReadUnavailable('Read service unavailable') from None

    def reports(self, run_id, *, device_id=None, command_event_id=None, limit=100):
        self._scope(run_id, device_id, command_event_id, limit)
        clauses, values = ['r.run_id=%s'], [run_id]
        for field, value in (('device_id', device_id), ('command_event_id', command_event_id)):
            if value is not None:
                clauses.append('r.' + field + '=%s')
                values.append(value)
        return self._read('SELECT r.*,' + CORRELATION + ''' FROM s06_state_reports r
            LEFT JOIN s06_commands c ON (c.run_id,c.device_id,c.command_event_id)
              = (r.run_id,r.device_id,r.command_event_id) WHERE ''' + ' AND '.join(clauses)
            + ' ORDER BY ' + REPORT_ORDER + ' LIMIT %s', [*values, limit])

    def command_history(self, run_id, *, device_id=None, command_event_id=None, limit=100):
        self._scope(run_id, device_id, command_event_id, limit)
        clauses, values = ['c.run_id=%s'], [run_id]
        for field, value in (('device_id', device_id), ('command_event_id', command_event_id)):
            if value is not None:
                clauses.append('c.' + field + '=%s')
                values.append(value)
        rows = self._read('''SELECT c.*,COALESCE(h.n,0) AS report_count,
            h.payload AS latest_report,h.payload_hash AS latest_report_hash,
            CASE WHEN h.n IS NULL THEN 'awaiting_report'
              WHEN h.command IS DISTINCT FROM c.command THEN 'mismatch'
              ELSE h.status END AS report_status
            FROM s06_commands c LEFT JOIN LATERAL (
                SELECT r.*,count(*) OVER () AS n FROM s06_state_reports r
                WHERE (r.run_id,r.device_id,r.command_event_id)
                    = (c.run_id,c.device_id,c.command_event_id)
                ORDER BY ''' + REPORT_ORDER + ''' LIMIT 1
            ) h ON TRUE WHERE ''' + ' AND '.join(clauses)
            + ' ORDER BY c.recorded_at DESC,c.device_id ASC,c.command_event_id ASC LIMIT %s',
            [*values, limit])
        return rows

    def device_state(self, run_id, device_id):
        self._scope(run_id, device_id)
        query = 'SELECT r.*,' + CORRELATION + ''' FROM s06_state_reports r
            LEFT JOIN s06_commands c ON (c.run_id,c.device_id,c.command_event_id)
              = (r.run_id,r.device_id,r.command_event_id)
            WHERE r.run_id=%s AND r.device_id=%s'''
        # Read both in a single read-only transaction; no cached state on failure.
        try:
            with self._connection() as connection:
                connection.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
                latest = connection.execute(query + ' ORDER BY ' + REPORT_ORDER + ' LIMIT 1',
                                            (run_id, device_id)).fetchone()
                applied = connection.execute(query + " AND r.status='applied' ORDER BY "
                                             + REPORT_ORDER + ' LIMIT 1', (run_id, device_id)).fetchone()
        except psycopg.Error:
            raise ReadUnavailable('Read service unavailable') from None
        return {'run_id': run_id, 'device_id': device_id, 'latest_report': latest,
                'latest_applied_report': applied,
                'actuators': applied['payload']['actuators'] if applied else None}

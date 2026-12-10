"""Real SQL/browser contract checks in disposable, randomly named schemas."""
from decimal import Decimal
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen
import unittest
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from fastapi.testclient import TestClient

from dashboard.app import create_app
from dashboard.sql_reader import PostgreSQLReader
from ingestion.s06_fixtures import typed_fixtures
from ingestion.s06_schema import ensure_schema
from ingestion.s06_sql_store import PostgreSQLSink
from ingestion.s06_validation import validate_message

RUN = 'synthetic-run-01'


def seed_readings(url):
    """Tests only: write via James's existing sink and validation path."""
    sink = PostgreSQLSink(url)
    payloads = [dict(f.raw.payload) for f in typed_fixtures()]
    payloads += [dict(payloads[0], event_id='site2-event', device_id='SITE-02'),
                 dict(payloads[0], event_id='other-run-event', run_id='other-run'),
                 dict(payloads[0], event_id='source-event', value=31.125,
                      timestamp='2026-11-25T12:05:00.123456Z', supplier='SUP-A',
                      source_id='original-sensor', status='sensor-ok'),
                 dict(payloads[0], event_id='false-event', sensor_field='motion_status',
                      value=False, unit='boolean'),
                 dict(payloads[0], event_id='zero-event', value=0),
                 dict(payloads[0], event_id="quote-' OR 1=1 --")]
    for payload in payloads:
        topic = f"128-354/s06/{payload['run_id']}/telemetry/{payload['device_id']}"
        event = validate_message(json.dumps(payload).encode(), topic, payload['run_id'])
        sink.write(event)


@unittest.skipUnless(os.getenv('S06_DASHBOARD_TEST_DATABASE_URL'), 'requires disposable PostgreSQL URL')
class DashboardSQLTests(unittest.TestCase):
    def setUp(self):
        self.base_url = os.environ['S06_DASHBOARD_TEST_DATABASE_URL']
        self.schema = 's06_dashboard_test_' + uuid4().hex
        with psycopg.connect(self.base_url, autocommit=True) as connection:
            connection.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(self.schema)))
        self.addCleanup(self.drop_schema)
        self.url = make_conninfo(self.base_url, options='-c search_path=' + self.schema)
        with psycopg.connect(self.url) as connection:
            ensure_schema(connection)
        seed_readings(self.url)
        self.reader = PostgreSQLReader(self.url)

    def drop_schema(self):
        with psycopg.connect(self.base_url, autocommit=True) as connection:
            connection.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(self.schema)))

    def test_live_factory_and_original_sql_values_in_html(self):
        with TestClient(create_app(database_url=self.url, run_id=RUN)) as client:
            for f in typed_fixtures():
                response = client.get('/monitoring', params={'event_id': f.reading.event_id})
                self.assertEqual(response.status_code, 200)
                self.assertIn('<dd>' + f.reading.event_id + '</dd>', response.text)
                self.assertEqual(self.reader.get(RUN, f.reading.event_id).value, f.reading.value)
                self.assertIn('>' + f.reading.unit + '</small>', response.text)
            response = client.get('/monitoring?event_id=source-event')
            for text in ('31.125', 'original-sensor', 'sensor-ok', 'SUP-A', '2026-11-25T12:05:00.123456Z'):
                self.assertIn(text, response.text)
            self.assertNotIn('Temporary fixture', response.text)

    def test_run_site_field_filters_and_injection_resistance(self):
        rows = self.reader.list_readings(RUN, device_id='SITE-02', sensor_field='room_temperature')
        self.assertEqual([r.event_id for r in rows], ['site2-event'])
        self.assertIsNone(self.reader.get(RUN, 'other-run-event'))
        self.assertEqual(self.reader.get('other-run', 'other-run-event').run_id, 'other-run')
        self.assertEqual(self.reader.get(RUN, "quote-' OR 1=1 --").event_id, "quote-' OR 1=1 --")
        self.assertIsNone(self.reader.get(RUN, "' OR 1=1 --"))
        self.assertIs(self.reader.get(RUN, 'false-event').value, False)
        self.assertEqual(self.reader.get(RUN, 'zero-event').value, Decimal(0))

    def test_limit_order_and_lookup_outside_recent_window(self):
        rows = self.reader.list_readings(RUN, limit=2)
        self.assertEqual([r.event_id for r in rows], ['source-event', 's06-trace-01'])
        self.assertIsNotNone(self.reader.get(RUN, 's06-event-01'))
        all_rows = self.reader.list_readings(RUN)
        self.assertEqual(all_rows, sorted(all_rows, key=lambda r: (-r.observed_at.timestamp(), r.event_id)))
        for limit in (0, 101, True):
            with self.assertRaises(ValueError):
                self.reader.list_readings(RUN, limit=limit)
        sink = PostgreSQLSink(self.url)
        for index in range(105):
            payload = dict(typed_fixtures()[0].raw.payload, event_id=f'bulk-{index:03}',
                           timestamp=f'2026-11-25T12:06:00.{index:06}Z')
            sink.write(validate_message(json.dumps(payload).encode(),
                       f'128-354/s06/{RUN}/telemetry/SITE-01', RUN))
        recent = self.reader.list_readings(RUN)
        self.assertEqual(len(recent), 100)
        self.assertNotIn('s06-trace-01', [r.event_id for r in recent])
        with TestClient(create_app(self.reader, run_id=RUN)) as client:
            lookup = client.get('/monitoring?event_id=s06-trace-01')
            self.assertEqual(lookup.status_code, 200)
            self.assertIn('<dd>s06-trace-01</dd>', lookup.text)

    def test_database_enforces_read_only_and_timeout(self):
        with self.reader._connection() as connection:
            self.assertEqual(connection.execute('SHOW transaction_read_only').fetchone()['transaction_read_only'], 'on')
            self.assertEqual(connection.execute('SHOW statement_timeout').fetchone()['statement_timeout'], '5s')
            with self.assertRaises(psycopg.errors.ReadOnlySqlTransaction):
                connection.execute('DELETE FROM s06_processed_readings')
        self.assertEqual(len(self.reader.list_readings(RUN)), 10)

    def test_actual_connection_error_is_safe_and_same_event_recovers(self):
        valid_url = self.reader.database_url
        with TestClient(create_app(self.reader, run_id=RUN)) as client:
            self.reader.database_url = 'postgresql://telemetry@127.0.0.1:1/telemetry'
            failed = client.get('/monitoring?event_id=s06-trace-01')
            self.assertEqual(failed.status_code, 503)
            self.assertNotIn('127.0.0.1:1', failed.text)
            self.assertNotIn('<article class="reading-card">', failed.text)
            self.reader.database_url = valid_url
            restored = client.get('/monitoring?event_id=s06-trace-01')
            self.assertEqual(restored.status_code, 200)
            self.assertIn('<dd>s06-trace-01</dd>', restored.text)

    def test_empty_database_does_not_create_data(self):
        self.assertEqual(self.reader.list_readings('absent-run'), [])
        with TestClient(create_app(self.reader, run_id='absent-run')) as client:
            self.assertIn('No matching readings', client.get('/monitoring').text)

    @unittest.skipUnless(os.getenv('S06_DASHBOARD_SQL_BROWSER') == '1', 'enable real Edge browser check')
    def test_live_browser_agrees_with_sql(self):
        with psycopg.connect(self.url, row_factory=psycopg.rows.dict_row) as connection:
            rows = connection.execute('SELECT * FROM s06_processed_readings WHERE run_id=%s '
                                      'ORDER BY observed_at DESC,event_id ASC', (RUN,)).fetchall()
        for row in rows:
            row['value'] = str(row['boolean_value']).lower() if row['boolean_value'] is not None else format(row['numeric_value'], 'f')
            row['observed_at'] = row['observed_at'].isoformat().replace('+00:00', 'Z')
        with tempfile.TemporaryDirectory() as folder:
            expected = Path(folder) / 'rows.json'
            expected.write_text(json.dumps(rows, default=str), encoding='utf-8')
            with socket.socket() as sock:
                sock.bind(('127.0.0.1', 0))
                port = sock.getsockname()[1]
            environment = dict(os.environ, S06_DASHBOARD_TEST_DATABASE_URL=self.url,
                               S06_DASHBOARD_TEST_URL=f'http://127.0.0.1:{port}',
                               S06_DASHBOARD_EXPECTED_ROWS=str(expected))
            root = Path(__file__).resolve().parents[1]
            process = subprocess.Popen([sys.executable, '-m', 'uvicorn',
                'test_dashboard_sql:create_sql_browser_app', '--factory', '--app-dir', 'tests',
                '--host', '127.0.0.1', '--port', str(port)], cwd=root, env=environment,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                deadline = time.monotonic() + 15
                while True:
                    try:
                        with urlopen(environment['S06_DASHBOARD_TEST_URL'] + '/monitoring', timeout=1):
                            break
                    except OSError:
                        if process.poll() is not None or time.monotonic() >= deadline:
                            self.fail('SQL browser harness did not start')
                        time.sleep(0.1)
                result = subprocess.run(['node', 'tests/test_dashboard_sql_browser.cjs'],
                    cwd=root, env=environment, capture_output=True, text=True, timeout=90)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            finally:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


def create_sql_browser_app():
    """Opt-in browser harness; uses only actual rows from disposable SQL."""
    return create_app(database_url=os.environ['S06_DASHBOARD_TEST_DATABASE_URL'], run_id=RUN)

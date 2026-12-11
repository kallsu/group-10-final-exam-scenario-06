"""PR 08: actual PR 07 reports, correlation, reads and SQL restoration."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
from uuid import uuid4

from fastapi.testclient import TestClient
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from ingestion.s06_fixtures import typed_fixtures
from ingestion.s06_read_api import create_app
from ingestion.s06_read_store import ControlReadAdapter, MonitoringReadAdapter
from ingestion.s06_schema import ensure_schema as telemetry_schema
from ingestion.s06_state_main import StatePipeline, StateSubscriber
from ingestion.s06_state_schema import ensure_schema
from ingestion.s06_state_store import StateRepository
from ingestion.s06_state_validation import validate_report
from ingestion.s06_sql_store import PostgreSQLSink, StoredEventConflict
from ingestion.s06_validation import InvalidEvent, validate_message
from s06_simulator.device import DeviceSimulator
from s06_simulator import transport

ROOT = Path(__file__).resolve().parents[1]
RUN = 'state-test'


def command(event_id='command-1', device_id='SITE-01', name='cool', run_id=RUN):
    return {'event_id': event_id, 'device_id': device_id, 'command': name, 'run_id': run_id}


def actual_report(payload=None, *, simulator=None):
    payload = command() if payload is None else payload
    simulator = simulator or DeviceSimulator(payload['run_id'])
    return simulator.handle(transport.topic(payload['run_id'], 'command', payload['device_id']),
                            json.dumps(payload).encode())


def validated(payload=None):
    topic, report = actual_report(payload)
    return validate_report(json.dumps(report).encode(), topic, report['run_id'])


class StateValidationTests(unittest.TestCase):
    def test_all_actual_effects_and_off_reports(self):
        for name in ('cool', 'ventilate', 'turn lights on', 'switch non-essential load off',
                     'stop cooling', 'stop ventilation', 'turn lights off', 'switch non-essential load on'):
            result = validated(command(name=name))
            self.assertEqual(result.status, 'applied')
            self.assertEqual(result.command_event_id, 'command-1')
            self.assertEqual(result.payload['command'], name)

    def test_actual_rejections_and_applied_retry_share_id_but_have_versions(self):
        simulator = DeviceSimulator(RUN)
        bad = command()
        bad['run_id'] = 'wrong-run'
        topic, rejected = simulator.handle(transport.topic(RUN, 'command', 'SITE-01'), json.dumps(bad).encode())
        rejection = validate_report(json.dumps(rejected).encode(), topic, RUN)
        topic, applied = actual_report(command(), simulator=simulator)
        success = validate_report(json.dumps(applied).encode(), topic, RUN)
        self.assertEqual(rejection.event_id, success.event_id)
        self.assertNotEqual(rejection.payload_hash, success.payload_hash)
        self.assertEqual(rejection.status, 'rejected')
        self.assertEqual(success.status, 'applied')
        reordered = json.dumps(applied, sort_keys=True, indent=2).encode()
        self.assertEqual(success.payload_hash, validate_report(reordered, topic, RUN).payload_hash)

    def test_invalid_reports_rejected_without_sql_calls(self):
        topic, report = actual_report()
        changes = [{'event_id': 'unrelated'}, {'run_id': 'wrong'}, {'command_event_id': None},
                   {'reported_at': '2026-12-11T00:00:00'}, {'reported_at': '2026-02-30T00:00:00Z'},
                   {'status': 'accepted'}, {'actuator': 'lighting'}, {'reported_state': 'off'},
                   {'effect': {'field': 'room_temperature', 'value': True, 'unit': 'deg C'}},
                   {'actuators': {}}, {'reason': 'unexpected'}]
        store = Mock()
        pipeline = StatePipeline(RUN, store)
        for change in changes:
            payload = dict(report, **change)
            with self.subTest(change=change):
                self.assertEqual(pipeline.handle(json.dumps(payload).encode(), topic), 'rejected')
        for wire in (b'\xff', b'{}', b'[]', b'{"x":NaN}', b'{"x":1,"x":2}'):
            self.assertEqual(pipeline.handle(wire, topic), 'rejected')
        self.assertEqual(pipeline.handle(json.dumps(report).encode(), topic.replace('/state/', '/telemetry/')), 'rejected')
        store.insert_report.assert_not_called()

    def test_state_subscriber_session_and_commit_ack_boundary(self):
        store = Mock()
        store.insert_report.side_effect = psycopg.OperationalError('secret SQL password')
        subscriber = StateSubscriber(RUN, StatePipeline(RUN, store))
        self.assertEqual(subscriber.client._client_id.decode(), 's06-state-test-state-ingestion')
        client = Mock()
        client.subscribe.return_value = (0, 1)
        subscriber.on_connect(client, None, None, SimpleNamespace(is_failure=False), None)
        client.subscribe.assert_called_once_with('128-354/s06/state-test/state/+', qos=1)
        topic, payload = actual_report()
        with self.assertLogs('s06.state', 'ERROR') as logs:
            subscriber.on_message(client, None, SimpleNamespace(
                payload=json.dumps(payload).encode(), topic=topic, qos=1, mid=8))
        self.assertNotIn('secret', '\n'.join(logs.output))
        client.ack.assert_not_called()
        client.disconnect.assert_called_once()
        self.assertTrue(subscriber.failed)


class HTTPReadBoundaryTests(unittest.TestCase):
    def test_safe_503_for_every_read_and_recovery_without_cached_results(self):
        monitoring, control = Mock(), Mock()
        monitoring.list_readings.side_effect = RuntimeError('SELECT secret password=abc')
        control.reports.side_effect = RuntimeError('SQL credentials')
        control.command_history.side_effect = RuntimeError('connection string')
        control.device_state.side_effect = RuntimeError('internal host')
        client = TestClient(create_app(monitoring=monitoring, control=control))
        paths = ['readings', 'reports', 'commands', 'devices/SITE-01/state']
        for path in paths:
            result = client.get('/api/v1/s06/' + path, params={'run_id': RUN})
            self.assertEqual(result.status_code, 503)
            self.assertEqual(result.json(), {'error': 'Read service unavailable'})
            self.assertEqual(result.headers['cache-control'], 'no-store')
        monitoring.list_readings.side_effect = None
        monitoring.list_readings.return_value = []
        self.assertEqual(client.get('/api/v1/s06/readings', params={'run_id': RUN}).json(), {'readings': []})
        control.reports.side_effect = None
        control.reports.return_value = []
        self.assertEqual(client.get('/api/v1/s06/reports', params={'run_id': RUN}).json(), {'reports': []})

    def test_missing_configuration_validation_and_no_write_routes(self):
        client = TestClient(create_app(database_url=''))
        self.assertEqual(client.get('/api/v1/s06/readings', params={'run_id': RUN}).status_code, 503)
        monitoring = Mock()
        client = TestClient(create_app(monitoring=monitoring))
        self.assertEqual(client.get('/api/v1/s06/readings', params={'run_id': '../wrong'}).status_code, 400)
        self.assertEqual(client.get('/api/v1/s06/readings', params={'run_id': RUN, 'limit': 0}).status_code, 422)
        self.assertEqual(client.post('/api/v1/s06/commands', json=command()).status_code, 405)
        monitoring.list_readings.assert_not_called()


class _SQLStateCase(unittest.TestCase):
    def setUp(self):
        self.base_url = os.environ['S06_STATE_TEST_DATABASE_URL']
        self.schema = 's06_state_test_' + uuid4().hex
        with psycopg.connect(self.base_url, autocommit=True) as connection:
            connection.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(self.schema)))
        self.addCleanup(self.drop_schema)
        self.url = make_conninfo(self.base_url, options='-c search_path=' + self.schema)
        with psycopg.connect(self.url) as connection:
            telemetry_schema(connection)
            ensure_schema(connection)
        self.store = StateRepository(self.url)
        self.reader = ControlReadAdapter(self.url)
        self.monitor = MonitoringReadAdapter(self.url)
        self.client = TestClient(create_app(database_url=self.url))

    def drop_schema(self):
        with psycopg.connect(self.base_url, autocommit=True) as connection:
            connection.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(self.schema)))

    def seed(self):
        payload = typed_fixtures(RUN)[0].raw.payload
        PostgreSQLSink(self.url).write(validate_message(json.dumps(payload).encode(),
                                                       transport.topic(RUN, 'telemetry', 'SITE-01'), RUN))
        self.store.record_command(command(), metadata={'source': 'controller-test'})
        self.store.insert_report(validated())


@unittest.skipUnless(os.getenv('S06_STATE_TEST_DATABASE_URL'), 'requires isolated SQL URL')
class SQLStateTests(_SQLStateCase):
    def test_migration_is_additive_repeatable_and_preserves_readings(self):
        self.seed()
        with psycopg.connect(self.url) as connection:
            ensure_schema(connection)
            ensure_schema(connection)
        self.assertEqual(self.monitor.get(RUN, 's06-event-01').value, 31)
        self.assertEqual(len(self.reader.reports(RUN)), 1)
        self.assertEqual(len(self.reader.command_history(RUN)), 1)

    def test_correlation_group_device_run_isolation_and_pending_command(self):
        for device in ('SITE-01', 'SITE-02'):
            self.store.insert_report(validated(command(device_id=device)))
        self.assertEqual({r['correlation_status'] for r in self.reader.reports(RUN)}, {'unmatched'})
        self.store.record_command(command(device_id='SITE-01'))
        by_device = {r['device_id']: r['correlation_status'] for r in self.reader.reports(RUN)}
        self.assertEqual(by_device, {'SITE-01': 'matched', 'SITE-02': 'unmatched'})
        self.store.record_command(command(device_id='SITE-02'))
        self.assertEqual({r['correlation_status'] for r in self.reader.reports(RUN)}, {'matched'})
        self.store.record_command(command(run_id='other-run'))
        self.assertEqual(self.reader.command_history('other-run')[0]['report_status'], 'awaiting_report')
        self.assertEqual(self.reader.reports('other-run'), [])

    def test_mismatched_command_is_visible_but_not_marked_correlated(self):
        self.store.record_command(command(name='ventilate'))
        self.store.insert_report(validated(command(name='cool')))
        self.assertEqual(self.reader.reports(RUN)[0]['correlation_status'], 'mismatch')
        self.assertEqual(self.reader.command_history(RUN)[0]['report_status'], 'mismatch')

    def test_rejected_then_applied_versions_and_duplicates_survive_restart(self):
        simulator = DeviceSimulator(RUN)
        bad = dict(command(), run_id='incorrect-run')
        topic, report = simulator.handle(transport.topic(RUN, 'command', 'SITE-01'), json.dumps(bad).encode())
        rejected = validate_report(json.dumps(report).encode(), topic, RUN)
        self.store.record_command(command())
        self.assertTrue(self.store.insert_report(rejected))
        success = validated()
        self.assertTrue(self.store.insert_report(success))
        restarted = StateRepository(self.url)
        self.assertFalse(restarted.insert_report(success))
        reports = self.reader.reports(RUN)
        self.assertEqual(len(reports), 2)
        self.assertEqual({r['status'] for r in reports}, {'applied', 'rejected'})
        history = self.reader.command_history(RUN)[0]
        self.assertEqual(history['report_count'], 2)
        self.assertEqual(history['report_status'], 'applied')
        self.assertEqual(self.reader.device_state(RUN, 'SITE-01')['actuators']['air_conditioner'], 'on')

    def test_history_is_idempotent_preserves_metadata_and_rejects_conflicting_records(self):
        payload = command()
        self.assertTrue(self.store.record_command(payload, metadata={'candidate': 'manual'}))
        self.assertFalse(self.store.record_command(payload, metadata={'candidate': 'manual'}))
        with self.assertRaises(StoredEventConflict):
            self.store.record_command(dict(payload, command='ventilate'), metadata={'candidate': 'manual'})
        history = self.reader.command_history(RUN)[0]
        self.assertEqual(history['payload'], payload)
        self.assertEqual(history['metadata'], {'candidate': 'manual'})
        self.assertIsNone(history['latest_report'])
        self.assertEqual(history['report_status'], 'awaiting_report')

    def test_concurrent_report_redelivery_commits_only_one_version(self):
        report = validated()
        with ThreadPoolExecutor(max_workers=6) as executor:
            results = list(executor.map(lambda _: self.store.insert_report(report), range(12)))
        self.assertEqual(sum(results), 1)
        self.assertEqual(len(self.reader.reports(RUN)), 1)

    def test_history_ordering_filters_and_rejected_only_device_has_no_fake_state(self):
        from datetime import datetime, timezone
        for event_id, hour in [('early', 1), ('late', 2)]:
            self.store.record_command(command(event_id),
                                      recorded_at=datetime(2026, 12, 11, hour, tzinfo=timezone.utc))
        self.assertEqual([r['command_event_id'] for r in self.reader.command_history(RUN)], ['late', 'early'])
        self.assertEqual(len(self.reader.command_history(RUN, command_event_id='early', limit=1)), 1)
        bad = command('rejected-only', 'SITE-02', name='unknown-command')
        topic, payload = actual_report(bad)
        self.store.insert_report(validate_report(json.dumps(payload).encode(), topic, RUN))
        state = self.reader.device_state(RUN, 'SITE-02')
        self.assertEqual(state['latest_report']['status'], 'rejected')
        self.assertIsNone(state['actuators'])
        self.assertIsNone(state['latest_applied_report'])

    def test_original_readings_and_effects_remain_separate(self):
        for item, name, expected in zip(typed_fixtures(RUN)[:4],
                ('cool', 'ventilate', 'turn lights on', 'switch non-essential load off'), (29, 70, 'on', 900)):
            payload = item.raw.payload
            PostgreSQLSink(self.url).write(validate_message(json.dumps(payload).encode(),
                                          transport.topic(RUN, 'telemetry', 'SITE-01'), RUN))
            cmd = command(item.raw.event_id + '-cmd', name=name)
            self.store.record_command(cmd)
            self.store.insert_report(validated(cmd))
            self.assertEqual(self.monitor.get(RUN, item.raw.event_id).value, item.reading.value)
            report = self.reader.reports(RUN, command_event_id=cmd['event_id'])[0]
            self.assertEqual(report['payload']['effect']['value'], expected)
            self.assertEqual(report['correlation_status'], 'matched')

    def test_device_snapshot_uses_latest_applied_not_old_or_rejected_report(self):
        simulator = DeviceSimulator(RUN)
        for cid, name, timestamp in [('new', 'cool', '2026-12-11T03:00:00Z'),
                                     ('old', 'stop cooling', '2026-12-11T01:00:00Z')]:
            topic, payload = actual_report(command(cid, name=name), simulator=simulator)
            payload['reported_at'] = timestamp
            self.store.insert_report(validate_report(json.dumps(payload).encode(), topic, RUN))
        state = self.reader.device_state(RUN, 'SITE-01')
        self.assertEqual(state['actuators']['air_conditioner'], 'on')
        self.assertEqual(state['latest_applied_report']['command_event_id'], 'new')
        empty = self.reader.device_state(RUN, 'SITE-02')
        self.assertIsNone(empty['actuators'])
        self.assertIsNone(empty['latest_applied_report'])

    def test_readonly_filters_limits_and_http_shapes(self):
        self.seed()
        for limit in (0, 101, True):
            with self.assertRaises(ValueError):
                self.reader.reports(RUN, limit=limit)
        with self.assertRaises(ValueError):
            self.reader.device_state(RUN, 'unknown')
        self.assertEqual(self.reader.reports(RUN, command_event_id="' OR 1=1 --"), [])
        with self.reader._connection() as connection:
            with self.assertRaises(psycopg.errors.ReadOnlySqlTransaction):
                connection.execute('DELETE FROM s06_state_reports')
            connection.rollback()
        result = self.client.get('/api/v1/s06/readings', params={'run_id': RUN, 'event_id': 's06-event-01'})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()['readings'][0]['numeric_value'], '31')
        self.assertEqual(self.client.get('/api/v1/s06/commands', params={'run_id': RUN}).json()['commands'][0]['report_count'], 1)
        self.assertEqual(self.client.get('/api/v1/s06/reports', params={'run_id': RUN}).json()['reports'][0]['correlation_status'], 'matched')


def stop_test_process(process):
    """Stop the whole Windows launcher tree before deleting child log files."""
    if process.poll() is None:
        if sys.platform == 'win32':
            # A Windows virtual-environment launcher may own a Python child.
            # terminate() alone can return while that child still holds stdout.
            result = subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'],
                                    capture_output=True, timeout=10)
            if result.returncode and process.poll() is None:
                raise RuntimeError('Could not stop test subprocess tree')
        else:
            process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


@unittest.skipUnless(os.getenv('S06_STATE_TEST_DATABASE_URL') and os.getenv('S06_STATE_MQTT_TEST') == '1',
                     'requires isolated SQL and S06_STATE_MQTT_TEST=1')
class MQTTStateTests(_SQLStateCase):
    def test_actual_device_process_reports_persist_and_correlate(self):
        run = 'pr08-' + uuid4().hex
        env = dict(os.environ, DATABASE_URL=self.url, S06_RUN_ID=run)
        temp = tempfile.TemporaryDirectory(dir=ROOT.parent)
        self.addCleanup(temp.cleanup)
        processes = []
        for module in ('ingestion.s06_state_main', 's06_simulator.device'):
            log = Path(temp.name) / (module + '.log')
            # Popen duplicates the handle; close the parent's copy immediately,
            # including when starting the child fails.
            with log.open('w') as stream:
                process = subprocess.Popen([sys.executable, '-m', module], cwd=ROOT, env=env,
                                           stdout=stream, stderr=subprocess.STDOUT)
            self.addCleanup(stop_test_process, process)
            deadline = time.monotonic() + 75
            while 'subscribed' not in log.read_text():
                if process.poll() is not None or time.monotonic() >= deadline:
                    self.fail('MQTT subscription failed: ' + log.read_text()[-2000:])
                time.sleep(0.05)
            processes.append(process)
        publisher = transport.connect(run, 'pr08-test-publisher')
        self.addCleanup(publisher.stop)
        for dev in ('SITE-01', 'SITE-02'):
            cmd = command('shared-group-id', dev, run_id=run)
            self.store.record_command(cmd)
            transport.publish(publisher, transport.topic(run, 'command', dev), cmd)
            transport.publish(publisher, transport.topic(run, 'command', dev), cmd)
        deadline = time.monotonic() + 15
        while len(self.reader.reports(run)) < 2 and time.monotonic() < deadline:
            time.sleep(0.05)
        reports = self.reader.reports(run)
        self.assertEqual(len(reports), 2)
        self.assertEqual({r['device_id'] for r in reports}, {'SITE-01', 'SITE-02'})
        self.assertEqual({r['correlation_status'] for r in reports}, {'matched'})
        for report in reports:
            self.assertEqual(report['payload']['effect']['value'], 29)
        self.assertEqual(len(self.reader.command_history(run)), 2)


@unittest.skipUnless(os.getenv('S06_STATE_TEST_DATABASE_URL') and os.getenv('S06_STATE_TEST_CONTAINER'),
                     'requires dedicated disposable SQL container')
class SQLRestorationTests(_SQLStateCase):
    def test_safe_http_503_and_same_records_after_sql_service_restart(self):
        container = os.environ['S06_STATE_TEST_CONTAINER']
        if not container.startswith('s06-pr08-'):
            self.fail('SQL restart test requires a dedicated s06-pr08-* container')
        self.seed()
        from dashboard.app import create_app as dashboard_app
        browser_client = TestClient(dashboard_app(store=self.monitor, run_id=RUN))
        self.assertIn('s06-event-01', browser_client.get('/monitoring').text)
        paths = ['readings', 'reports', 'commands', 'devices/SITE-01/state']
        before = {path: self.client.get('/api/v1/s06/' + path, params={'run_id': RUN}).json() for path in paths}
        try:
            subprocess.run(['docker', 'stop', container], check=True, capture_output=True, timeout=25)
            for path in paths:
                result = self.client.get('/api/v1/s06/' + path, params={'run_id': RUN})
                self.assertEqual(result.status_code, 503)
                self.assertEqual(result.json(), {'error': 'Read service unavailable'})
            self.assertEqual(browser_client.get('/monitoring').status_code, 503)
        finally:
            subprocess.run(['docker', 'start', container], check=True, capture_output=True, timeout=25)
            deadline = time.monotonic() + 30
            while True:
                try:
                    with psycopg.connect(self.url, connect_timeout=1):
                        break
                except psycopg.Error:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.1)
        for path in paths:
            result = self.client.get('/api/v1/s06/' + path, params={'run_id': RUN})
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json(), before[path])
        restored = browser_client.get('/monitoring')
        self.assertEqual(restored.status_code, 200)
        self.assertIn('s06-event-01', restored.text)

"""PR 05 parsing, C21, durable acceptance, SQL and MQTT boundary tests."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import copy
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from ingestion.s06_fixtures import typed_fixtures
from ingestion.s06_main import TelemetrySubscriber
from ingestion.s06_pipeline import IngestionPipeline
from ingestion.s06_raw_store import SQLiteRawStore
from ingestion.s06_schema import ensure_schema
from ingestion.s06_sql_store import PostgreSQLSink
from ingestion.s06_validation import InvalidEvent, validate_message
from s06_simulator import suppliers, transport

ROOT = Path(__file__).resolve().parents[1]
RUN = 'synthetic-run-01'
TOPIC = transport.topic(RUN, 'telemetry', 'SITE-01')
MATRIX = json.loads((ROOT / 'fixtures/scenario-cases.yml').read_text())


def fixture(fixture_id='S06-X20'):
    return copy.deepcopy(next(f['payload'] for f in MATRIX['fixtures'] if f['id'] == fixture_id))


def encode(value):
    return json.dumps(value, ensure_ascii=False).encode('utf-8')


class ValidationTests(unittest.TestCase):
    def test_original_readings_false_zero_and_fractional_time(self):
        for item in typed_fixtures():
            event = validate_message(encode(item.raw.payload), TOPIC, RUN)
            self.assertEqual(event.reading().value, item.reading.value)
            self.assertEqual(event.raw.event_id, item.raw.event_id)
        for field, unit, value in [('motion_status', 'boolean', False),
                                   ('room_humidity', '%RH', 0)]:
            payload = fixture()
            payload.update(sensor_field=field, unit=unit, value=value,
                           timestamp='2026-11-25T12:00:00.123456Z')
            event = validate_message(encode(payload), TOPIC, RUN)
            self.assertEqual(event.reading().value, value)
            self.assertEqual(event.raw.observed_at.microsecond, 123456)
            if type(value) is bool:
                self.assertIs(event.reading().value, False)

    def test_suppliers_and_utf8_metadata_preserved(self):
        for supplier in suppliers.SUPPLIERS:
            source = suppliers.SAMPLES[supplier]('SITE-01', 'room_temperature', 31,
                                                 '2026-11-25T12:00:00Z')
            payload = suppliers.normalise(supplier, source, event_id='supplier-' + supplier, run_id=RUN)
            payload.update(status='normal', note='စမ်းသပ်ချက်')
            event = validate_message(encode(payload), TOPIC, RUN)
            self.assertEqual(event.raw.payload, payload)
            self.assertEqual(event.reading().source_id, payload['source_id'])
            self.assertEqual(event.reading().source_status, 'normal')
            self.assertEqual(event.raw.payload['source_payload'], source)

    def test_strict_wire_parsing(self):
        cases = [b'\xff', b'{', b'[]', b'null', b'1',
                 b'{"event_id":"one","event_id":"two"}',
                 b'{"extra":NaN}', b'{"extra":Infinity}',
                 b'{"extra":-Infinity}', b'{"extra":1e999}',
                 b'{"extra":"\\u0000"}', b'{"extra":"\\ud800"}']
        for wire in cases:
            with self.subTest(wire=wire):
                with self.assertRaises(InvalidEvent):
                    validate_message(wire, TOPIC, RUN)

    def test_invalid_fields_and_numeric_types(self):
        mutations = [
            {'value': None}, {'value': True}, {'value': '31'},
            {'value': []}, {'sensor_field': 'unknown'}, {'unit': '%RH'},
            {'device_id': 'unknown'}, {'run_id': 'other-run'},
            {'event_id': ''}, {'event_id': 'unsafe\nlog'},
            {'timestamp': '2026-11-25T12:00:00'},
            {'timestamp': '2026-11-25T12:00:00.1234567Z'},
            {'timestamp': '2026-02-30T12:00:00Z'},
            {'supplier': 1}, {'source_id': None}, {'source_payload': []},
            {'status': False},
            {'sensor_field': 'motion_status', 'unit': 'boolean', 'value': 1},
        ]
        for changes in mutations:
            payload = fixture()
            payload.update(changes)
            with self.subTest(changes=changes):
                with self.assertRaises(InvalidEvent):
                    validate_message(encode(payload), TOPIC, RUN)
        for missing in fixture():
            payload = fixture()
            del payload[missing]
            with self.subTest(missing=missing):
                with self.assertRaises(InvalidEvent):
                    validate_message(encode(payload), TOPIC, RUN)

    def test_scoped_telemetry_topics_only(self):
        for topic_name in [TOPIC + '/extra', TOPIC.replace('SITE-01', 'SITE-02'),
                           TOPIC.replace('/telemetry/', '/state/'),
                           TOPIC.replace('/telemetry/', '/command/')]:
            with self.assertRaises(InvalidEvent):
                validate_message(encode(fixture()), topic_name, RUN)


class _PipelineTestCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT.parent)
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'raw.sqlite3'
        self.raw = SQLiteRawStore(self.path)
        self.sink = Mock()
        self.sink.write.return_value = True
        self.pipeline = IngestionPipeline(RUN, self.raw, self.sink)


class DurablePipelineTests(_PipelineTestCase):
    def test_c21_rejected_before_any_storage(self):
        invalid = [fixture('S06-X21'), fixture('S06-X25')]
        missing = fixture()
        del missing['value']
        invalid.append(missing)
        for payload in invalid:
            with self.subTest(event=payload['event_id']):
                with self.assertLogs('s06.ingestion', 'WARNING') as logs:
                    self.assertEqual(self.pipeline.handle(encode(payload), TOPIC), 'rejected')
                self.assertIn('reason=', logs.output[0])
                self.assertIsNone(self.raw.get(RUN, payload['event_id']))
        self.sink.write.assert_not_called()
        with closing(sqlite3.connect(self.path)) as connection:
            self.assertEqual(connection.execute('SELECT count(*) FROM raw_events').fetchone()[0], 0)
        raw_spy = Mock()
        pipe = IngestionPipeline(RUN, raw_spy, self.sink)
        self.assertEqual(pipe.handle(b'\xff', TOPIC), 'rejected')
        raw_spy.insert_wire.assert_not_called()

    def test_restart_and_duplicate_never_overwrite_original(self):
        payload = fixture()
        wire = encode(payload)
        self.assertEqual(self.pipeline.handle(wire, TOPIC), 'stored')
        original = self.raw.get(RUN, payload['event_id'])
        payload['value'] = 29
        pipeline = IngestionPipeline(RUN, SQLiteRawStore(self.path), self.sink)
        with self.assertLogs('s06.ingestion', 'INFO') as logs:
            self.assertEqual(pipeline.handle(encode(payload), TOPIC), 'duplicate')
        self.assertIn('duplicate', logs.output[0])
        self.assertEqual(self.raw.get(RUN, payload['event_id']), original)
        self.sink.write.assert_called_once()

    def test_sql_failure_raw_survives_restart_and_no_automatic_replay(self):
        self.sink.write.side_effect = psycopg.OperationalError('secret-dsn')
        with self.assertLogs('s06.ingestion', 'ERROR') as logs:
            self.assertEqual(self.pipeline.handle(encode(fixture()), TOPIC), 'sql_failed')
        self.assertNotIn('secret-dsn', '\n'.join(logs.output))
        raw = SQLiteRawStore(self.path).get(RUN, 's06-trace-01')
        self.assertEqual(raw.payload, fixture())
        self.sink.write.side_effect = None
        self.assertEqual(self.pipeline.handle(encode(fixture()), TOPIC), 'duplicate')
        self.assertEqual(self.sink.write.call_count, 1)
        fresh = fixture()
        fresh['event_id'] = 'fresh-after-restore'
        self.assertEqual(self.pipeline.handle(encode(fresh), TOPIC), 'stored')

    def test_raw_commit_precedes_sql_and_raw_failure_prevents_sql(self):
        def write(event):
            self.assertIsNotNone(SQLiteRawStore(self.path).get(RUN, event.raw.event_id))
            return True
        self.sink.write.side_effect = write
        self.assertEqual(self.pipeline.handle(encode(fixture()), TOPIC), 'stored')
        failing_raw = Mock()
        failing_raw.insert_wire.side_effect = sqlite3.OperationalError('secret-path')
        sink = Mock()
        with self.assertLogs('s06.ingestion', 'ERROR') as logs:
            self.assertEqual(IngestionPipeline(RUN, failing_raw, sink).handle(encode(fixture()), TOPIC), 'raw_failed')
        sink.write.assert_not_called()
        self.assertNotIn('secret-path', '\n'.join(logs.output))

    def test_concurrent_duplicate_acceptance_and_run_isolation(self):
        wire = encode(fixture())
        with ThreadPoolExecutor(max_workers=6) as executor:
            outcomes = list(executor.map(lambda _: self.pipeline.handle(wire, TOPIC), range(12)))
        self.assertEqual(outcomes.count('stored'), 1)
        self.assertEqual(outcomes.count('duplicate'), 11)
        self.sink.write.assert_called_once()
        other = fixture()
        other['run_id'] = 'another-run'
        self.assertEqual(IngestionPipeline('another-run', self.raw, self.sink).handle(
            encode(other), transport.topic('another-run', 'telemetry', 'SITE-01')), 'stored')
        self.assertEqual(self.raw.get(RUN, 's06-trace-01').run_id, RUN)
        self.assertEqual(self.raw.get('another-run', 's06-trace-01').run_id, 'another-run')

    def test_verbatim_wire_json_and_full_sync(self):
        wire = encode(fixture()).replace(b'31', b'31.123456789123456789')
        self.assertEqual(self.pipeline.handle(wire, TOPIC), 'stored')
        with self.raw._connection() as connection:
            self.assertEqual(connection.execute('PRAGMA synchronous').fetchone()[0], 2)
            self.assertEqual(connection.execute('PRAGMA journal_mode').fetchone()[0], 'wal')
            self.assertEqual(connection.execute('SELECT payload FROM raw_events').fetchone()[0], wire.decode())
        self.assertEqual(str(self.sink.write.call_args.args[0].numeric_value), '31.123456789123456789')
        with self.assertRaises(ValueError):
            SQLiteRawStore(':memory:')


class SubscriberTests(unittest.TestCase):
    def test_run_topic_qos_client_and_reconnect_subscription(self):
        subscriber = TelemetrySubscriber(RUN, Mock())
        self.assertEqual(subscriber.client._client_id.decode(), 's06-synthetic-run-01-ingestion')
        self.assertFalse(subscriber.client._clean_session)
        self.assertTrue(subscriber.client._manual_ack)
        client = Mock()
        client.subscribe.return_value = (0, 1)
        subscriber.on_connect(client, None, None, SimpleNamespace(is_failure=False), None)
        client.subscribe.assert_called_once_with('128-354/s06/synthetic-run-01/telemetry/+', qos=1)
        subscriber.on_subscribe(client, None, 1, [SimpleNamespace(value=1)], None)
        self.assertFalse(subscriber.failed)
        with self.assertLogs('s06.ingestion', 'INFO') as logs:
            subscriber.on_disconnect(client, None, None, SimpleNamespace(value=128), None)
        self.assertIn('mqtt_disconnected', logs.output[0])

    def test_ack_only_after_handling_and_disconnect_on_raw_failure(self):
        for outcome in ['stored', 'duplicate', 'rejected', 'sql_failed', 'raw_failed']:
            pipeline = Mock()
            client = Mock()
            client.ack.return_value = 0
            def handle(payload, topic):
                client.ack.assert_not_called()
                return outcome
            pipeline.handle.side_effect = handle
            subscriber = TelemetrySubscriber(RUN, pipeline)
            subscriber.on_message(client, None, SimpleNamespace(payload=b'{}', topic=TOPIC, qos=1, mid=7))
            if outcome == 'raw_failed':
                client.ack.assert_not_called()
                client.disconnect.assert_called_once()
                self.assertTrue(subscriber.failed)
            else:
                client.ack.assert_called_once_with(7, 1)

    def test_wrong_qos_subscription_failure_and_ack_failure(self):
        pipeline = Mock()
        subscriber = TelemetrySubscriber(RUN, pipeline)
        client = Mock()
        subscriber.on_message(client, None, SimpleNamespace(qos=0))
        pipeline.handle.assert_not_called()
        subscriber.on_subscribe(client, None, 1, [SimpleNamespace(value=128)], None)
        self.assertTrue(subscriber.failed)
        client = Mock()
        client.ack.return_value = 1
        pipeline.handle.return_value = 'stored'
        subscriber = TelemetrySubscriber(RUN, pipeline)
        subscriber.on_message(client, None, SimpleNamespace(payload=b'{}', topic=TOPIC, qos=1, mid=8))
        self.assertTrue(subscriber.failed)
        client.disconnect.assert_called_once()


class _PostgreSQLTestCase(_PipelineTestCase):
    def setUp(self):
        super().setUp()
        self.schema = 's06_ingestion_test_' + uuid4().hex
        self.url = os.environ['S06_STORAGE_TEST_DATABASE_URL']
        with psycopg.connect(self.url, autocommit=True) as connection:
            connection.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(self.schema)))
        self.addCleanup(self.drop_schema)
        self.sink = PostgreSQLSink(self.url)
        def connect():
            connection = psycopg.connect(self.url, options='-c search_path=' + self.schema)
            return connection
        self.sink._connection = connect
        with connect() as connection:
            ensure_schema(connection)
        self.pipeline = IngestionPipeline(RUN, self.raw, self.sink)

    def drop_schema(self):
        with psycopg.connect(self.url, autocommit=True) as connection:
            connection.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(self.schema)))

    def counts(self):
        with self.sink._connection() as connection:
            return (connection.execute('SELECT count(*) FROM s06_raw_events').fetchone()[0],
                    connection.execute('SELECT count(*) FROM s06_processed_readings').fetchone()[0])


@unittest.skipUnless(os.getenv('S06_STORAGE_TEST_DATABASE_URL'), 'requires disposable PostgreSQL URL')
class PostgreSQLPipelineTests(_PostgreSQLTestCase):
    def test_c21_rejected_before_any_storage(self):
        for fixture_id in ['S06-X21', 'S06-X25']:
            payload = fixture(fixture_id)
            self.assertEqual(self.pipeline.handle(encode(payload), TOPIC), 'rejected')
            self.assertIsNone(self.raw.get(RUN, payload['event_id']))
        payload = fixture()
        del payload['value']
        self.assertEqual(self.pipeline.handle(encode(payload), TOPIC), 'rejected')
        self.assertEqual(self.counts(), (0, 0))

    def test_restart_and_duplicate_never_overwrite_original(self):
        payload = fixture()
        self.assertEqual(self.pipeline.handle(encode(payload), TOPIC), 'stored')
        payload['value'] = 29
        restarted = IngestionPipeline(RUN, SQLiteRawStore(self.path), self.sink)
        self.assertEqual(restarted.handle(encode(payload), TOPIC), 'duplicate')
        self.assertEqual(self.counts(), (1, 1))
        with self.sink._connection() as connection:
            self.assertEqual(connection.execute('SELECT numeric_value FROM s06_processed_readings').fetchone()[0], 31)

    def test_round_trip_all_original_readings_and_suppliers(self):
        payloads = [f.raw.payload for f in typed_fixtures()]
        for name in suppliers.SUPPLIERS:
            source = suppliers.SAMPLES[name]('SITE-01', 'room_temperature', 31, '2026-11-25T12:00:00.123456Z')
            payloads.append(suppliers.normalise(name, source, event_id=name, run_id=RUN))
        for payload in payloads:
            self.assertEqual(self.pipeline.handle(encode(payload), TOPIC), 'stored')
            with self.sink._connection() as connection:
                row = connection.execute('''SELECT r.payload,p.numeric_value,p.boolean_value,
                    p.event_id,p.source_id,p.observed_at FROM s06_raw_events r
                    JOIN s06_processed_readings p USING (run_id,event_id) WHERE r.event_id=%s''',
                    (payload['event_id'],)).fetchone()
            self.assertEqual(row[0], payload)
            self.assertEqual(row[1] if row[1] is not None else row[2], payload['value'])
            self.assertEqual(row[3], payload['event_id'])
            self.assertEqual(row[4], payload.get('source_id'))
        self.assertEqual(self.counts(), (7, 7))

    def test_processed_sql_failure_retains_raw_and_fresh_event_succeeds(self):
        with self.sink._connection() as connection:
            connection.execute("ALTER TABLE s06_processed_readings ADD CHECK (event_id <> 's06-trace-01')")
        self.assertEqual(self.pipeline.handle(encode(fixture()), TOPIC), 'sql_failed')
        self.assertEqual(self.counts(), (1, 0))
        self.assertEqual(SQLiteRawStore(self.path).get(RUN, 's06-trace-01').payload, fixture())
        fresh = fixture()
        fresh['event_id'] = 'fresh-after-error'
        self.assertEqual(self.pipeline.handle(encode(fresh), TOPIC), 'stored')
        self.assertEqual(self.counts(), (2, 1))

    def test_sql_raw_failure_retains_journal_and_rejects_sql_identity_conflict(self):
        with self.sink._connection() as connection:
            connection.execute("ALTER TABLE s06_raw_events ADD CHECK (event_id <> 's06-trace-01')")
        self.assertEqual(self.pipeline.handle(encode(fixture()), TOPIC), 'sql_failed')
        self.assertEqual(self.counts(), (0, 0))
        self.assertIsNotNone(self.raw.get(RUN, 's06-trace-01'))
        payload = fixture()
        payload['event_id'] = 'existing-key'
        event = validate_message(encode(payload), TOPIC, RUN)
        self.sink.write(event)
        payload['value'] = 29
        self.assertEqual(self.pipeline.handle(encode(payload), TOPIC), 'sql_failed')
        self.assertEqual(self.counts(), (1, 1))

    def test_verbatim_wire_json_and_full_sync(self):
        wire = encode(fixture()).replace(b'31', b'31.123456789123456789')
        self.assertEqual(self.pipeline.handle(wire, TOPIC), 'stored')
        with self.sink._connection() as connection:
            row = connection.execute("SELECT numeric_value, (SELECT payload->>'value' FROM s06_raw_events) FROM s06_processed_readings").fetchone()
        self.assertEqual(str(row[0]), '31.123456789123456789')
        self.assertEqual(row[1], '31.123456789123456789')

    def test_actual_sql_connection_failure_keeps_raw(self):
        unavailable = PostgreSQLSink('postgresql://telemetry:telemetry@127.0.0.1:1/telemetry')
        pipeline = IngestionPipeline(RUN, self.raw, unavailable)
        self.assertEqual(pipeline.handle(encode(fixture()), TOPIC), 'sql_failed')
        self.assertIsNotNone(SQLiteRawStore(self.path).get(RUN, 's06-trace-01'))
        self.assertEqual(self.counts(), (0, 0))

    def test_concurrent_duplicates_and_sql_idempotency(self):
        wire = encode(fixture())
        with ThreadPoolExecutor(max_workers=6) as executor:
            outcomes = list(executor.map(lambda _: self.pipeline.handle(wire, TOPIC), range(12)))
        self.assertEqual(outcomes.count('stored'), 1)
        self.assertEqual(outcomes.count('duplicate'), 11)
        self.assertEqual(self.counts(), (1, 1))
        # A second journal cannot create another processed SQL row either.
        other_raw = SQLiteRawStore(Path(self.temp.name) / 'second.sqlite3')
        self.assertEqual(IngestionPipeline(RUN, other_raw, self.sink).handle(wire, TOPIC), 'duplicate')
        self.assertEqual(self.counts(), (1, 1))


@unittest.skipUnless(os.getenv('S06_STORAGE_TEST_DATABASE_URL') and
                     os.getenv('S06_INGESTION_MQTT_TEST') == '1',
                     'requires disposable SQL URL and S06_INGESTION_MQTT_TEST=1')
class LiveMQTTIngestionTests(_PostgreSQLTestCase):
    def test_real_subscriber_c21_duplicate_restart_and_original_values(self):
        run = 'pr05-' + uuid4().hex
        environment = dict(os.environ, S06_RUN_ID=run, S06_RAW_DB=str(self.path),
                           DATABASE_URL=make_conninfo(self.url, options='-c search_path=' + self.schema))
        log_path = Path(self.temp.name) / 'subscriber.log'

        def wait_until(predicate, timeout=15):
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                if predicate():
                    return
                time.sleep(0.05)
            self.fail('MQTT test timed out. Subscriber log: ' + log_path.read_text()[-2000:])

        def start():
            stream = log_path.open('w')
            process = subprocess.Popen([sys.executable, '-m', 'ingestion.s06_main'],
                                       cwd=ROOT, env=environment, stdout=stream, stderr=subprocess.STDOUT)
            def stop():
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)
                stream.close()
            self.addCleanup(stop)
            def subscribed():
                if process.poll() is not None:
                    self.fail('Subscriber exited before subscription: ' + log_path.read_text()[-2000:])
                return 'subscribed run=' in log_path.read_text()
            wait_until(subscribed, timeout=75)
            return process, stop

        process, stop = start()
        publisher = transport.connect(run, 'test-publisher')
        self.addCleanup(publisher.stop)
        topic_name = transport.topic(run, 'telemetry', 'SITE-01')
        bad = fixture('S06-X21')
        bad['run_id'] = run
        transport.publish(publisher, topic_name, bad)
        wait_until(lambda: 'reason=missing_or_invalid_sensor_field' in log_path.read_text())
        self.assertEqual(self.counts(), (0, 0))
        self.assertIsNone(self.raw.get(run, bad['event_id']))
        for item in typed_fixtures(run):
            transport.publish(publisher, topic_name, item.raw.payload)
        wait_until(lambda: self.counts() == (5, 5))
        payload = fixture()
        payload['run_id'] = run
        transport.publish(publisher, topic_name, payload)
        wait_until(lambda: 'duplicate run=' in log_path.read_text())
        self.assertEqual(self.counts(), (5, 5))
        self.assertEqual(self.raw.get(run, 's06-event-04').payload['value'], 1200)
        stop()
        self.assertEqual(process.returncode, 0)
        _, stop_again = start()
        transport.publish(publisher, topic_name, payload)
        wait_until(lambda: 'duplicate run=' in log_path.read_text())
        self.assertEqual(self.counts(), (5, 5))
        stop_again()

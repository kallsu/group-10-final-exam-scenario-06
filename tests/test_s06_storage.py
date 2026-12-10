"""PR 03 contracts and opt-in PostgreSQL migration tests, no live ingestion.

S06_STORAGE_TEST_DATABASE_URL must point at a disposable test database.
Every test uses a new random schema and removes only that schema.
"""

import copy
from dataclasses import asdict, replace
from datetime import datetime, timezone
from decimal import Decimal
import os
from pathlib import Path
import unittest
from uuid import uuid4

from ingestion.s06_data import ProcessedReading
from ingestion.s06_fixtures import typed_fixtures
from ingestion.s06_schema import ensure_schema

ROOT = Path(__file__).resolve().parents[1]


class TypedFixtureTests(unittest.TestCase):
    def test_original_values_and_temporary_status(self):
        fixtures = typed_fixtures()
        self.assertEqual([f.reading.value for f in fixtures],
                         [Decimal(31), Decimal(75), True, Decimal(1200), Decimal(31)])
        self.assertIs(fixtures[2].reading.value, True)
        self.assertEqual([f.reading.unit for f in fixtures],
                         ['deg C', '%RH', 'boolean', 'W', 'deg C'])
        for f in fixtures:
            self.assertEqual(f.raw.event_id, f.reading.event_id)
            self.assertEqual(f.raw.payload['timestamp'], '2026-11-25T12:01:00Z'
                             if f.fixture_id == 'S06-X20' else '2026-11-25T12:00:00Z')
            self.assertEqual(f.reading.status, 'accepted')
            self.assertNotIn('simulated_effect', asdict(f.reading))

    def test_copies_and_run_scope(self):
        first, second = typed_fixtures('run-a'), typed_fixtures('run-b')
        first[0].raw.payload['value'] = 29
        self.assertEqual(second[0].raw.payload['value'], 31)
        self.assertEqual(typed_fixtures()[0].raw.payload['value'], 31)
        self.assertEqual(second[0].raw.payload['run_id'], 'run-b')
        self.assertEqual(second[0].reading.run_id, 'run-b')

    def test_false_and_zero_are_retained(self):
        reading = typed_fixtures()[0].reading
        self.assertEqual(replace(reading, numeric_value=Decimal(0)).value, Decimal(0))
        self.assertIs(replace(reading, numeric_value=None, boolean_value=False).value, False)


@unittest.skipUnless(os.getenv('S06_STORAGE_TEST_DATABASE_URL'),
                     'requires isolated PostgreSQL test URL')
class PostgreSQLStorageTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg import sql
        from psycopg.rows import dict_row

        self.psycopg = psycopg
        self.schema = 's06_storage_test_' + uuid4().hex
        self.connection = psycopg.connect(os.environ['S06_STORAGE_TEST_DATABASE_URL'],
                                           autocommit=True, row_factory=dict_row)
        self.addCleanup(self.connection.close)
        self.connection.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(self.schema)))
        self.addCleanup(lambda: self.connection.execute(
            sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(self.schema))))
        self.connection.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(self.schema)))
        ensure_schema(self.connection)

    def insert_raw(self, raw):
        from psycopg.types.json import Jsonb

        row = asdict(raw)
        row['payload'] = Jsonb(row['payload'])
        return self.connection.execute('''INSERT INTO s06_raw_events
            (run_id,event_id,device_id,observed_at,received_at,payload)
            VALUES (%(run_id)s,%(event_id)s,%(device_id)s,%(observed_at)s,
                    %(received_at)s,%(payload)s)''', row)

    def insert_reading(self, reading):
        row = asdict(reading)
        columns = ','.join(row)
        placeholders = ','.join(f'%({name})s' for name in row)
        return self.connection.execute(
            f'INSERT INTO s06_processed_readings ({columns}) VALUES ({placeholders})', row)

    def test_fresh_init_repeat_and_existing_baseline_upgrade(self):
        ensure_schema(self.connection)
        self.connection.execute((ROOT / 'database/init.sql').read_text())
        baseline_id = uuid4()
        self.connection.execute('''INSERT INTO telemetry_events
            (event_id,device_id,metric,observed_at,numeric_value,raw_event)
            VALUES (%s,'t1','temperature',now(),31,'{}')''', (baseline_id,))
        fixture = typed_fixtures()[0]
        self.insert_raw(fixture.raw)
        self.insert_reading(fixture.reading)
        # Recreate the S06 tables as an upgrade against the populated baseline.
        self.connection.execute('DROP TABLE s06_processed_readings, s06_raw_events')
        ensure_schema(self.connection)
        self.insert_raw(fixture.raw)
        self.insert_reading(fixture.reading)
        ensure_schema(self.connection)
        self.assertEqual(self.connection.execute('SELECT event_id FROM telemetry_events').fetchone()['event_id'], baseline_id)
        self.assertEqual(self.connection.execute('SELECT count(*) AS n FROM s06_processed_readings').fetchone()['n'], 1)

    def test_fixture_round_trip(self):
        for fixture in typed_fixtures():
            self.insert_raw(fixture.raw)
            self.insert_reading(fixture.reading)
            raw = self.connection.execute('SELECT * FROM s06_raw_events WHERE run_id=%s AND event_id=%s',
                                          (fixture.raw.run_id, fixture.raw.event_id)).fetchone()
            row = self.connection.execute('SELECT * FROM s06_processed_readings WHERE run_id=%s AND event_id=%s',
                                          (fixture.raw.run_id, fixture.raw.event_id)).fetchone()
            self.assertEqual(raw, asdict(fixture.raw))
            self.assertEqual(ProcessedReading(**row), fixture.reading)

    def test_supplier_source_status_and_fractional_time_round_trip(self):
        from s06_simulator import suppliers

        fixture = typed_fixtures()[0]
        for name in suppliers.SUPPLIERS:
            source = suppliers.SAMPLES[name]('SITE-01', 'room_temperature', 31,
                                            '2026-11-25T12:05:00.123456Z')
            payload = suppliers.normalise(name, source, event_id='source-' + name, run_id='supplier-run')
            payload['status'] = 'sensor-ok'
            moment = datetime.fromisoformat(payload['timestamp'].replace('Z', '+00:00'))
            receipt = datetime(2026, 11, 25, 12, 6, tzinfo=timezone.utc)
            raw = replace(fixture.raw, run_id='supplier-run', event_id=payload['event_id'],
                          observed_at=moment, received_at=receipt, payload=payload)
            reading = replace(fixture.reading, run_id=raw.run_id, event_id=raw.event_id,
                              observed_at=moment, processed_at=receipt,
                              supplier=name, source_id=payload['source_id'],
                              source_status=payload['status'])
            self.insert_raw(raw)
            self.insert_reading(reading)
            stored = self.connection.execute('SELECT * FROM s06_raw_events WHERE event_id=%s', (raw.event_id,)).fetchone()
            row = self.connection.execute('SELECT * FROM s06_processed_readings WHERE event_id=%s', (raw.event_id,)).fetchone()
            self.assertEqual(stored, asdict(raw))
            self.assertEqual(stored['payload']['source_payload'], source)
            self.assertEqual(ProcessedReading(**row), reading)

    def test_run_isolation_and_duplicate_keys(self):
        for run in ('run-a', 'run-b'):
            fixture = typed_fixtures(run)[0]
            self.insert_raw(fixture.raw)
            self.insert_reading(fixture.reading)
            for operation, record in ((self.insert_raw, fixture.raw),
                                      (self.insert_reading, fixture.reading)):
                with self.assertRaises(self.psycopg.errors.UniqueViolation):
                    operation(record)
        rows = self.connection.execute('SELECT run_id FROM s06_processed_readings ORDER BY run_id').fetchall()
        self.assertEqual(rows, [{'run_id': 'run-a'}, {'run_id': 'run-b'}])

    def test_processed_constraints_and_raw_retained_after_rollback(self):
        fixture = typed_fixtures()[0]
        self.insert_raw(fixture.raw)  # autocommit: separate raw acceptance
        invalid = [
            {'unit': '%RH'}, {'sensor_field': 'unknown'},
            {'numeric_value': None}, {'boolean_value': True},
            {'numeric_value': Decimal('NaN')},
            {'numeric_value': Decimal('Infinity')},
            {'numeric_value': Decimal('-Infinity')}, {'status': 'rejected'},
        ]
        for changes in invalid:
            with self.subTest(changes=changes):
                with self.assertRaises(self.psycopg.errors.CheckViolation):
                    with self.connection.transaction():
                        self.insert_reading(replace(fixture.reading, **changes))
        self.assertEqual(self.connection.execute('SELECT count(*) AS n FROM s06_raw_events').fetchone()['n'], 1)
        self.assertEqual(self.connection.execute('SELECT count(*) AS n FROM s06_processed_readings').fetchone()['n'], 0)
        self.insert_reading(fixture.reading)

    def test_boolean_false_zero_and_identity_constraints(self):
        for index, fixture in enumerate(typed_fixtures()[:4]):
            motion = fixture.reading.sensor_field == 'motion_status'
            reading = replace(fixture.reading, boolean_value=False if motion else None,
                              numeric_value=None if motion else Decimal('0'))
            payload = copy.deepcopy(fixture.raw.payload)
            payload['value'] = False if motion else 0
            raw = replace(fixture.raw, payload=payload)
            self.insert_raw(raw)
            with self.assertRaises(self.psycopg.errors.ForeignKeyViolation):
                self.insert_reading(replace(reading, device_id='SITE-02'))
            self.insert_reading(reading)
            stored = self.connection.execute('SELECT * FROM s06_processed_readings WHERE event_id=%s', (raw.event_id,)).fetchone()
            value = ProcessedReading(**stored).value
            self.assertIs(value, False) if motion else self.assertEqual(value, Decimal('0'))
        with self.assertRaises(self.psycopg.errors.CheckViolation):
            self.insert_raw(replace(typed_fixtures()[0].raw, event_id='mismatched'))
        with self.assertRaises(self.psycopg.errors.ForeignKeyViolation):
            self.insert_reading(replace(typed_fixtures()[0].reading, event_id='absent'))


if __name__ == '__main__':
    unittest.main()

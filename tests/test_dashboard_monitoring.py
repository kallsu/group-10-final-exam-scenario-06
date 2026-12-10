"""PR 06 read-contract tests. MemoryStore is test-only, never a runtime fallback."""
from dataclasses import replace
import unittest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from dashboard.app import create_app
from ingestion.s06_fixtures import typed_fixtures

RUN = 'synthetic-run-01'


class MemoryStore:
    def __init__(self, readings=None):
        self.readings = list(readings) if readings is not None else [f.reading for f in typed_fixtures()]
        self.failed = False
        self.calls = []

    def get(self, run_id, event_id):
        self.calls.append(('get', run_id, event_id))
        if self.failed:
            raise HTTPException(503, 'private database credentials')
        return next((r for r in self.readings if (r.run_id, r.event_id) == (run_id, event_id)), None)

    def list_readings(self, run_id, *, device_id=None, sensor_field=None, limit=100):
        self.calls.append(('list', run_id, device_id, sensor_field, limit))
        if self.failed:
            raise RuntimeError('private database credentials')
        rows = [r for r in self.readings if r.run_id == run_id
                and (device_id is None or r.device_id == device_id)
                and (sensor_field is None or r.sensor_field == sensor_field)]
        return sorted(rows, key=lambda r: (-r.observed_at.timestamp(), r.event_id))[:limit]


class MonitoringTests(unittest.TestCase):
    def test_no_runtime_fixture_fallback(self):
        with TestClient(create_app(run_id=RUN, database_url='')) as client:
            response = client.get('/monitoring')
        self.assertEqual(response.status_code, 503)
        self.assertIn('read service is not connected', response.text)
        self.assertNotIn('s06-trace-01', response.text)

    def test_site_field_run_scope_and_order(self):
        store = MemoryStore()
        store.readings += [replace(store.readings[0], device_id='SITE-02', event_id='site2'),
                           replace(store.readings[0], run_id='other-run', event_id='other')]
        with TestClient(create_app(store, run_id=RUN)) as client:
            page = client.get('/monitoring?device_id=SITE-02&sensor_field=room_temperature')
            self.assertEqual(page.status_code, 200)
            self.assertEqual(page.text.count('<article class="reading-card">'), 1)
            self.assertEqual(store.calls[-1], ('list', RUN, 'SITE-02', 'room_temperature', 100))
            page = client.get('/monitoring')
            self.assertLess(page.text.index('s06-trace-01'), page.text.index('s06-event-01'))
            self.assertNotIn('<dd>other</dd>', page.text)

    def test_event_lookup_empty_and_filter_combination(self):
        store = MemoryStore()
        with TestClient(create_app(store, run_id=RUN)) as client:
            page = client.get('/monitoring?event_id=s06-trace-01')
            self.assertEqual(page.text.count('<article class="reading-card">'), 1)
            self.assertEqual(store.calls[-1], ('get', RUN, 's06-trace-01'))
            for query in ('event_id=absent', 'event_id=s06-trace-01&device_id=SITE-02', 'run_id=other-run'):
                empty = client.get('/monitoring?' + query)
                self.assertEqual(empty.status_code, 200)
                self.assertIn('No matching readings', empty.text)

    def test_safe_503_and_same_event_after_restore(self):
        store = MemoryStore()
        with TestClient(create_app(store, run_id=RUN)) as client:
            for query in ('', '?event_id=s06-trace-01&device_id=SITE-01'):
                store.failed = True
                failed = client.get('/monitoring' + query)
                self.assertEqual(failed.status_code, 503)
                self.assertIn('role="alert"', failed.text)
                self.assertNotIn('private database credentials', failed.text)
                self.assertNotIn('No matching readings', failed.text)
                self.assertNotIn('<article class="reading-card">', failed.text)
                store.failed = False
                restored = client.get('/monitoring' + query)
                self.assertEqual(restored.status_code, 200)
                self.assertIn('<dd>s06-trace-01</dd>', restored.text)

    def test_invalid_filters_do_not_read(self):
        store = MemoryStore()
        with TestClient(create_app(store, run_id=RUN)) as client:
            for query in ('run_id=', 'run_id=invalid/run', 'device_id=unknown', 'sensor_field=unknown', 'event_id=%0A'):
                self.assertEqual(client.get('/monitoring?' + query).status_code, 400)
        self.assertEqual(store.calls, [])

    def test_escaped_filters_and_loading_hook(self):
        with TestClient(create_app(MemoryStore(), run_id=RUN)) as client:
            page = client.get('/monitoring', params={'event_id': '"><script>alert(1)</script>'})
            self.assertNotIn('<script>alert(1)</script>', page.text)
            self.assertIn('&lt;script&gt;', page.text)
            self.assertIn('role="status" hidden', page.text)
            self.assertEqual(client.get('/static/monitoring.js').status_code, 200)


# Explicit test harness only, launched with --app-dir tests for browser checks.
class BrowserStore(MemoryStore):
    def get(self, run_id, event_id):
        if event_id == 'unavailable':
            raise HTTPException(503, 'private test failure')
        return super().get(run_id, event_id)

browser_app = create_app(BrowserStore(), run_id=RUN)

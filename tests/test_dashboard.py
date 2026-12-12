"""PR 04 presentation checks; no SQL or broker required."""
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
import unittest
from fastapi.testclient import TestClient
from dashboard.app import create_app
from ingestion.s06_fixtures import typed_fixtures
from test_dashboard_monitoring import MemoryStore

def fixture_readings():
    return tuple(item.reading for item in typed_fixtures())
from dashboard.monitoring import reading_view


class DashboardTests(unittest.TestCase):
    def test_routes_and_fixtures(self):
        with TestClient(create_app(MemoryStore(), run_id='synthetic-run-01')) as client:
            response = client.get('/', follow_redirects=False)
            self.assertEqual((response.status_code, response.headers['location']), (303, '/monitoring'))
            page = client.get('/monitoring')
            self.assertEqual(page.status_code, 200)
            self.assertNotIn('Temporary fixture preview', page.text)
            self.assertEqual(page.text.count('<article class="reading-card">'), 5)
            for reading in fixture_readings():
                self.assertIn(reading.event_id, page.text)
                self.assertIn(reading.run_id, page.text)
            self.assertEqual(client.get('/static/styles.css').status_code, 200)
            self.assertEqual(client.get('/control').status_code, 200)

    def test_original_values_and_units(self):
        views = [reading_view(r) for r in fixture_readings()]
        self.assertEqual([v['value'] for v in views], ['31', '75', 'true', '1,200', '31'])
        self.assertEqual([v['unit'] for v in views], ['deg C', '%RH', 'boolean', 'W', 'deg C'])
        self.assertEqual(dict(views[0]['metadata'])['Source ID'], 'Not supplied')
        self.assertEqual(views[0]['status'], 'accepted')

    def test_zero_false_source_and_fractional_time(self):
        reading = replace(fixture_readings()[0], numeric_value=Decimal('0'), source_id='sensor-1',
                          source_status='sensor-ok', observed_at=datetime(2026,11,25,12,5,0,123456,tzinfo=timezone.utc))
        view = reading_view(reading)
        self.assertEqual(view['value'], '0')
        self.assertEqual(dict(view['metadata'])['Observed at (UTC)'], '2026-11-25T12:05:00.123456Z')
        self.assertEqual(dict(view['metadata'])['Source ID'], 'sensor-1')
        self.assertEqual(dict(view['metadata'])['Source status'], 'sensor-ok')
        self.assertEqual(reading_view(replace(reading, numeric_value=None, boolean_value=False))['value'], 'false')

    def test_metadata_escaping(self):
        reading = replace(fixture_readings()[0], source_id='<script>alert(1)</script>')
        with TestClient(create_app(MemoryStore([reading]), run_id='synthetic-run-01')) as client:
            html = client.get('/monitoring').text
        self.assertNotIn('<script>', html)
        self.assertIn('&lt;script&gt;', html)

    def test_empty_provider(self):
        with TestClient(create_app(MemoryStore([]), run_id='synthetic-run-01')) as client:
            html = client.get('/monitoring').text
        self.assertIn('No matching readings', html)
        self.assertNotIn('<article class="reading-card">', html)

    def test_fresh_fixture_records(self):
        self.assertIsNot(fixture_readings()[0], fixture_readings()[0])

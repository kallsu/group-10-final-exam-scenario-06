"""PR 11 presentation boundaries with the actual PR 09/10 controller routes."""
import json
from pathlib import Path
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import Mock, patch
from urllib.error import URLError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend-api'))

from fastapi import FastAPI
from fastapi.testclient import TestClient
from dashboard.app import create_app
from dashboard.control import ControlGateway
from app.routes.s06_control_routes import S06ControlRoutes
from app.services.s06_control_service import S06ControlService
from test_s06_control_api import Identity, AUTHORIZED
from test_s06_automation import Repository, Publisher


class BackendGateway:
    """In-process HTTP transport only; all decisions use the real service."""
    def __init__(self):
        self.store, self.publisher = Repository(), Publisher()
        self.service = S06ControlService(Identity(), self.store, self.store, self.publisher,
            run_id='control-ui-test', group_actor_allowlist={'GROUP-01': frozenset({AUTHORIZED})})
        app = FastAPI()
        app.include_router(S06ControlRoutes(self.service).router)
        self.client = TestClient(app)

    def call(self, method, path, *, authorization=None, payload=None, params=None):
        response = self.client.request(method, '/api/v1/s06/control' + path,
            headers={'Authorization': authorization} if authorization else {}, json=payload)
        return response.status_code, response.json()


class ControlPresentationTests(unittest.TestCase):
    def setUp(self):
        self.gateway = BackendGateway()
        self.client = TestClient(create_app(run_id='control-ui-test', control_gateway=self.gateway))

    def post(self, path, payload=None, credential='authorized'):
        return self.client.post('/control/api/' + path, json=payload,
                                headers={'Authorization': 'Bearer ' + credential})

    def open(self, **extra):
        return self.post('groups/GROUP-01/ticks', dict(tick_id='ui-test',
            utc_time='2026-12-12T12:00:00Z', readings={'SITE-01': {}, 'SITE-02': {}}, **extra))

    def test_page_navigation_no_fake_results_and_no_store(self):
        page = self.client.get('/control')
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.headers['cache-control'], 'no-store')
        self.assertIn('aria-current="page">Control', page.text)
        self.assertIn('No history loaded', page.text)
        self.assertNotIn('29 deg C', page.text)
        self.assertIn('type="password"', page.text)

    def test_denied_and_unauthenticated_never_publish_or_record(self):
        path = 'groups/GROUP-01/ticks'
        body = {'tick_id':'denied','utc_time':'2026-12-12T12:00:00Z','readings':{'SITE-01':{}}}
        self.assertEqual(self.post(path, body, 'other').status_code, 403)
        self.assertEqual(self.client.post('/control/api/' + path, json=body).status_code, 401)
        self.assertEqual(self.gateway.store.commands, [])
        self.assertEqual(self.gateway.publisher.published, [])

    def test_duplicate_credentials_are_not_collapsed_into_an_authorized_request(self):
        response = self.client.post('/control/api/groups/GROUP-01/ticks',
            json={'tick_id':'duplicate','utc_time':'2026-12-12T12:00:00Z','readings':{'SITE-01':{}}},
            headers=[('Authorization','Bearer authorized'),('Authorization','Bearer other')])
        self.assertEqual(response.status_code,400)
        self.assertEqual(self.gateway.store.commands,[])
        self.assertEqual(self.gateway.publisher.published,[])

    def test_device_and_group_queue_stay_buffered_and_return_real_candidates(self):
        self.assertEqual(self.open().status_code, 202)
        self.assertEqual(self.post('devices/SITE-01/commands', {'command':'cool','tick_id':'ui-test'}).status_code, 202)
        self.assertEqual(self.gateway.publisher.published, [])
        result = self.post('groups/GROUP-01/ticks/ui-test/finalize').json()
        self.assertEqual([row['device_id'] for row in result['devices']], ['SITE-01','SITE-02'])
        self.assertEqual([row['device_id'] for row in self.gateway.publisher.published], ['SITE-01'])
        cid = result['devices'][0]['candidates'][0]['command_event_id']
        pending = self.client.get('/control/api/devices/SITE-01/commands/' + cid,
            headers={'Authorization':'Bearer authorized'}).json()
        self.assertEqual(pending['report_status'], 'awaiting_report')
        self.assertIsNone(pending['report'])

    def test_c09_both_candidates_and_winner_are_from_backend(self):
        self.open(manual_command='switch non-essential load on')
        self.post('groups/GROUP-01/ticks', {'tick_id':'ui-test','utc_time':'2026-12-12T12:00:00Z',
            'readings': {'SITE-01':{'electricity_consumption':1200}, 'SITE-02':{'electricity_consumption':1200}}})
        result = self.post('groups/GROUP-01/ticks/ui-test/finalize').json()
        for device in result['devices']:
            self.assertEqual(len(device['candidates']), 2)
            winner = next(row for row in device['candidates'] if row['selected'])
            self.assertEqual(winner['command'], 'switch non-essential load off')
        self.assertTrue(all(row['command'] == 'switch non-essential load off' for row in self.gateway.publisher.published))

    def test_gateway_is_not_a_general_proxy_and_does_not_bypass_backend_validation(self):
        for path in ('http://example.com', '../commands', 'groups/GROUP-02/ticks', 'devices/SITE-01/state'):
            self.assertIn(self.post(path, {}).status_code, (400, 404))
        self.assertEqual(self.post('groups/GROUP-01/commands', {'command':'cool','actor_id':'spoofed'}).status_code, 409)
        self.assertEqual(self.post('groups/GROUP-01/ticks', ['wrong']).status_code, 400)
        self.assertEqual(self.client.post('/control/api/groups/GROUP-01/ticks',
            content='{"value":NaN}').status_code,400)
        self.assertEqual(self.client.get('/control/api/history?run_id=x&url=http://example.com').status_code, 400)

    def test_history_uses_existing_read_contract_and_bounded_filters(self):
        gateway = Mock()
        gateway.call.return_value = (200, {'commands':[]})
        client = TestClient(create_app(control_gateway=gateway))
        response = client.get('/control/api/history?run_id=test&device_id=SITE-02&command_event_id=id-1')
        self.assertEqual(response.json(), {'commands':[]})
        self.assertEqual(response.headers['cache-control'], 'no-store')
        self.assertEqual(gateway.call.call_args.kwargs['params'],
            {'run_id':'test','device_id':'SITE-02','command_event_id':'id-1','limit':100})


class GatewayHTTPTests(unittest.TestCase):
    def test_real_http_forwarding_safe_errors_and_redirect_not_followed(self):
        calls = []
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                calls.append((self.path, self.headers.get('Authorization'), json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
                self.send_response(202); self.end_headers(); self.wfile.write(b'{"status":"collecting"}')
            def do_GET(self):
                if self.path.endswith('/redirect'):
                    self.send_response(302); self.send_header('Location','/api/v1/s06/commands'); self.end_headers()
                elif self.path.startswith('/api/v1/s06/commands'):
                    calls.append((self.path, self.headers.get('Authorization')))
                    self.send_response(200); self.end_headers(); self.wfile.write(b'{"commands":[]}')
                else:
                    self.send_response(403); self.end_headers(); self.wfile.write(b'private SQL password details')
            def log_message(self, *args): pass
        server = ThreadingHTTPServer(('127.0.0.1',0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        try:
            origin = f'http://127.0.0.1:{server.server_port}'
            gateway = ControlGateway(origin, origin)
            self.assertEqual(gateway.call('POST','/groups/GROUP-01/ticks', authorization='Bearer test', payload={'tick_id':'a'})[0],202)
            self.assertEqual(calls[0],('/api/v1/s06/control/groups/GROUP-01/ticks','Bearer test',{'tick_id':'a'}))
            status, data = gateway.call('GET','/devices/SITE-01/commands/id',authorization='Bearer test')
            self.assertEqual(status,403); self.assertNotIn('password',str(data))
            self.assertEqual(gateway.call('GET','/devices/SITE-01/commands/redirect',authorization='Bearer secret')[0],503)
            self.assertEqual(len(calls),1)
            gateway.call('GET','/commands',authorization='Bearer secret',params={'run_id':'test','limit':100})
            self.assertIsNone(calls[-1][1])
        finally:
            server.shutdown(); server.server_close(); thread.join()

    def test_missing_service_timeout_and_network_errors_are_explicit(self):
        self.assertEqual(ControlGateway().call('GET','/commands',params={'run_id':'test'})[0],503)
        for exception, status in ((TimeoutError(),504),(URLError(TimeoutError()),504),(URLError('private host'),503)):
            with patch('dashboard.control.build_opener') as opener:
                opener.return_value.open.side_effect = exception
                code, body = ControlGateway('http://127.0.0.1:1').call('GET','/groups/GROUP-01/commands/id')
                self.assertEqual(code,status); self.assertNotIn('private host',str(body))

    def test_server_origins_reject_credentials_and_user_paths(self):
        for url in ('http://user:secret@example.com','file:///tmp','https://example.com/control','https://example.com?url=x'):
            with self.assertRaises(ValueError): ControlGateway(url)


if __name__ == '__main__': unittest.main()

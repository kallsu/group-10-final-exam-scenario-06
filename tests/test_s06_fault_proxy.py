"""Proxy control, isolation, and optional disposable PostgreSQL integration."""
import json
import os
from pathlib import Path
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.s06_fault_proxy import control


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def eventually(predicate, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(.02)
    raise AssertionError('condition not reached')


class Echo(socketserver.BaseRequestHandler):
    def handle(self):
        try:
            while data := self.request.recv(4096):
                self.request.sendall(data)
        except OSError:
            pass


class EchoServer(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True


class ProxyCase(unittest.TestCase):
    def start_proxy(self, upstream):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.socket_path = str(Path(self.tmp.name) / 'control.sock')
        self.read_port, self.write_port = free_port(), free_port()
        while self.write_port in (self.read_port, upstream) or self.read_port == upstream:
            self.read_port, self.write_port = free_port(), free_port()
        self.proc = subprocess.Popen([sys.executable, '-u', str(ROOT / 'tools/s06_fault_proxy.py'),
            'serve', '--upstream-port', str(upstream), '--read-port', str(self.read_port),
            '--write-port', str(self.write_port), '--control-socket', self.socket_path],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(self.stop_proxy)
        eventually(lambda: Path(self.socket_path).exists() and self.proc.poll() is None)
        eventually(lambda: self.can_control())

    def can_control(self):
        try:
            return not control(self.socket_path, 'status')['read']['blocked']
        except OSError:
            return False

    def stop_proxy(self):
        if self.proc.poll() is None:
            self.proc.terminate()
        try:
            self.proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.communicate()

    def set_gate(self, action, side):
        return control(self.socket_path, action, side)


class ProxyTests(ProxyCase):
    def setUp(self):
        self.echo = EchoServer(('127.0.0.1', 0), Echo)
        self.thread = threading.Thread(target=self.echo.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.echo.server_close)
        self.addCleanup(self.echo.shutdown)
        self.start_proxy(self.echo.server_address[1])

    @staticmethod
    def send(sock, message):
        sock.sendall(message)
        return sock.recv(len(message))

    def test_interruption_closes_existing_connections_and_isolates_other_side(self):
        with socket.create_connection(('127.0.0.1', self.read_port), timeout=2) as read, \
                socket.create_connection(('127.0.0.1', self.write_port), timeout=2) as write:
            self.assertEqual(self.send(read, b'read'), b'read')
            self.assertEqual(self.send(write, b'write'), b'write')
            self.set_gate('interrupt', 'read')
            self.assertEqual(read.recv(1), b'')
            self.assertEqual(self.send(write, b'still works'), b'still works')
            with socket.create_connection(('127.0.0.1', self.read_port), timeout=2) as blocked:
                blocked.settimeout(2)
                try:
                    blocked.sendall(b'blocked')
                    self.assertEqual(blocked.recv(7), b'')
                except ConnectionResetError:
                    pass
            self.assertTrue(control(self.socket_path, 'status')['read']['blocked'])
            self.set_gate('restore', 'read')
            with socket.create_connection(('127.0.0.1', self.read_port), timeout=2) as restored:
                self.assertEqual(self.send(restored, b'again'), b'again')
            self.set_gate('interrupt', 'write')
            self.assertEqual(write.recv(1), b'')
            with socket.create_connection(('127.0.0.1', self.read_port), timeout=2) as read2:
                self.assertEqual(self.send(read2, b'independent'), b'independent')
            self.set_gate('restore', 'write')
            with socket.create_connection(('127.0.0.1', self.write_port), timeout=2) as write2:
                self.assertEqual(self.send(write2, b'restored'), b'restored')

    def test_control_socket_private_and_existing_path_not_replaced(self):
        self.assertEqual(os.stat(self.socket_path).st_mode & 0o777, 0o600)
        result = subprocess.run([sys.executable, str(ROOT / 'tools/s06_fault_proxy.py'), 'serve',
            '--upstream-port', str(self.echo.server_address[1]), '--read-port', str(free_port()),
            '--write-port', str(free_port()), '--control-socket', self.socket_path],
            capture_output=True, text=True, timeout=5)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(control(self.socket_path, 'status')['read']['blocked'])

    def test_invalid_control_request_cannot_change_gate(self):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.connect(self.socket_path)
            client.sendall(b'interrupt both\n')
            self.assertIn(b'error', client.recv(1024))
        self.assertFalse(control(self.socket_path, 'status')['read']['blocked'])
        self.assertFalse(control(self.socket_path, 'status')['write']['blocked'])

    def test_failed_start_cleans_up_its_socket(self):
        path = str(Path(self.tmp.name) / 'second.sock')
        result = subprocess.run([sys.executable, str(ROOT / 'tools/s06_fault_proxy.py'), 'serve',
            '--upstream-port', str(self.echo.server_address[1]), '--read-port', str(self.read_port),
            '--write-port', str(free_port()), '--control-socket', path],
            capture_output=True, text=True, timeout=5)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(Path(path).exists())
        self.assertFalse(control(self.socket_path, 'status')['read']['blocked'])

    def test_clean_shutdown_removes_owned_socket(self):
        self.stop_proxy()
        self.assertFalse(Path(self.socket_path).exists())


@unittest.skipUnless(os.getenv('S06_FAULT_TEST_DATABASE_URL'), 'requires dedicated disposable PostgreSQL')
class PostgreSQLProxyTests(ProxyCase):
    def test_read_and_write_interruption_restore_without_affecting_other_path(self):
        import psycopg
        from psycopg import sql
        from psycopg.conninfo import conninfo_to_dict, make_conninfo
        from fastapi.testclient import TestClient
        from ingestion.s06_fixtures import typed_fixtures
        from ingestion.s06_pipeline import IngestionPipeline
        from ingestion.s06_raw_store import SQLiteRawStore
        from ingestion.s06_read_api import create_app
        from ingestion.s06_schema import ensure_schema
        from ingestion.s06_sql_store import PostgreSQLSink
        from s06_simulator.transport import topic

        base = os.environ['S06_FAULT_TEST_DATABASE_URL']
        fields = conninfo_to_dict(base)
        if fields.get('host') not in ('127.0.0.1', 'localhost') or 'port' not in fields:
            self.fail('test requires an explicit loopback disposable PostgreSQL URL')
        schema = 's06_fault_test_' + uuid4().hex
        with psycopg.connect(base, autocommit=True) as conn:
            conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
        def drop_schema():
            with psycopg.connect(base, autocommit=True) as conn:
                conn.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))
        self.addCleanup(drop_schema)
        scoped = make_conninfo(base, options='-c search_path=' + schema)
        with psycopg.connect(scoped) as conn:
            ensure_schema(conn)
        self.start_proxy(int(fields['port']))
        read_url = make_conninfo(scoped, host='127.0.0.1', port=str(self.read_port))
        write_url = make_conninfo(scoped, host='127.0.0.1', port=str(self.write_port))
        raw = SQLiteRawStore(Path(self.tmp.name) / 'raw.sqlite3')
        run = 'fault-test-' + uuid4().hex[:10]
        pipeline = IngestionPipeline(run, raw, PostgreSQLSink(write_url))
        payload = typed_fixtures(run)[0].raw.payload
        def publish(event):
            return pipeline.handle(json.dumps(event).encode(), topic(run, 'telemetry', 'SITE-01'))
        self.assertEqual(publish(payload), 'stored')
        client = TestClient(create_app(database_url=read_url))
        params = {'run_id': run, 'event_id': payload['event_id']}
        before = client.get('/api/v1/s06/readings', params=params)
        self.assertEqual(before.status_code, 200)
        self.assertEqual(len(before.json()['readings']), 1)
        check_env = dict(os.environ, S06_FAULT_READ_URL=read_url, S06_FAULT_WRITE_URL=write_url)
        check_cmd = [sys.executable, str(ROOT / 'tools/s06_fault_proxy.py'), 'check',
                     '--control-socket', self.socket_path]
        healthy = subprocess.run(check_cmd, env=check_env, text=True, capture_output=True, timeout=10)
        self.assertEqual(healthy.returncode, 0, healthy.stdout + healthy.stderr)
        self.assertEqual(json.loads(healthy.stdout), {'read': 'reachable', 'write': 'reachable'})
        self.assertNotIn('synthetic', healthy.stdout + healthy.stderr)
        bad_env = dict(check_env, S06_FAULT_READ_URL=scoped)
        bypass = subprocess.run(check_cmd, env=bad_env, text=True, capture_output=True, timeout=10)
        self.assertEqual(bypass.returncode, 1)
        self.assertEqual(json.loads(bypass.stdout)['read'], 'unavailable')
        self.set_gate('interrupt', 'read')
        interrupted = subprocess.run(check_cmd, env=check_env, text=True, capture_output=True, timeout=10)
        self.assertEqual(interrupted.returncode, 1)
        self.assertEqual(json.loads(interrupted.stdout), {'read': 'interrupted', 'write': 'reachable'})
        unavailable = client.get('/api/v1/s06/readings', params=params)
        self.assertEqual(unavailable.status_code, 503)
        self.assertEqual(unavailable.json(), {'error': 'Read service unavailable'})
        second = dict(payload, event_id='write-while-read-down')
        self.assertEqual(publish(second), 'stored')
        self.set_gate('restore', 'read')
        self.assertEqual(client.get('/api/v1/s06/readings', params=params).json(), before.json())
        self.set_gate('interrupt', 'write')
        missing = dict(payload, event_id='write-while-down')
        self.assertEqual(publish(missing), 'sql_failed')
        self.assertIsNotNone(raw.get(run, missing['event_id']))
        self.assertEqual(client.get('/api/v1/s06/readings', params=params).json(), before.json())
        self.set_gate('restore', 'write')
        self.assertEqual(client.get('/api/v1/s06/readings', params={'run_id': run,
            'event_id': missing['event_id']}).json()['readings'], [])
        restored = subprocess.run(check_cmd, env=check_env, text=True, capture_output=True, timeout=10)
        self.assertEqual(restored.returncode, 0, restored.stdout + restored.stderr)
        fresh = dict(payload, event_id='fresh-after-restore')
        self.assertEqual(publish(fresh), 'stored')
        self.assertEqual(len(client.get('/api/v1/s06/readings', params={'run_id': run,
            'event_id': fresh['event_id']}).json()['readings']), 1)
        self.assertEqual(client.get('/api/v1/s06/readings', params=params).json(), before.json())


if __name__ == '__main__':
    unittest.main()

"""Opt-in PR 11 browser harness with isolated SQL and actual MQTT device processes.

This is only a test composition root. It never runs in the production dashboard.
Run from the repository root: python -m tests.control_dashboard_live
Set S06_CONTROL_TEST_DATABASE_URL to a disposable database. Ctrl+C cleans up.
"""
import json
from contextlib import contextmanager, ExitStack
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]


def stop_test_process(process):
    """Reap children, including the Windows virtual-environment launcher tree."""
    if process.poll() is None:
        if sys.platform == 'win32':
            result = subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'],
                                    capture_output=True, timeout=10)
            if result.returncode and process.poll() is None:
                raise RuntimeError('Could not stop browser test subprocess tree')
        else:
            process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


@contextmanager
def process_logs():
    # ExitStack drains every child cleanup before TemporaryDirectory removes logs,
    # both on ordinary shutdown and when startup or a subscription wait fails.
    with tempfile.TemporaryDirectory() as temp, ExitStack() as children:
        yield temp, children


def main():
    # Keep process cleanup independently testable on Windows without loading SQL DLLs.
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import make_conninfo
    import uvicorn
    from fastapi import FastAPI

    sys.path.insert(0, str(ROOT / 'backend-api'))
    sys.path.insert(0, str(ROOT / 'tests'))
    from app.routes.s06_control_routes import S06ControlRoutes
    from app.services.s06_control_service import S06ControlService
    from app.data.s06_control_mqtt import S06ControlMqtt
    from test_s06_control_api import Identity, AUTHORIZED
    from dashboard.app import create_app
    from dashboard.control import ControlGateway
    from ingestion.s06_read_api import create_app as read_app
    from ingestion.s06_read_store import ControlReadAdapter
    from ingestion.s06_state_store import StateRepository
    from ingestion.s06_schema import ensure_schema as telemetry_schema
    from ingestion.s06_state_schema import ensure_schema as state_schema
    from ingestion.s06_fixtures import typed_fixtures
    from ingestion.s06_sql_store import PostgreSQLSink
    from ingestion.s06_validation import validate_message
    from s06_simulator import transport

    base = os.environ['S06_CONTROL_TEST_DATABASE_URL']
    schema = 'pr11_browser_' + uuid4().hex
    run = 'pr11-' + uuid4().hex
    url = make_conninfo(base, options='-c search_path=' + schema)
    servers, threads = [], []
    controller = S06ControlMqtt(run)
    finished = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: finished.set())
    with psycopg.connect(base, autocommit=True) as connection:
        connection.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
    try:
        with psycopg.connect(url) as connection:
            telemetry_schema(connection); state_schema(connection)
        for item in typed_fixtures(run)[:4]:
            payload = item.raw.payload
            PostgreSQLSink(url).write(validate_message(json.dumps(payload).encode(),
                transport.topic(run, 'telemetry', payload['device_id']), run))
        with process_logs() as (temp, children):
            env = dict(os.environ, DATABASE_URL=url, S06_RUN_ID=run)
            for module in ('ingestion.s06_state_main', 's06_simulator.device'):
                log = Path(temp) / (module + '.log')
                with log.open('w') as stream:
                    process = subprocess.Popen([sys.executable, '-u', '-m', module], env=env,
                        stdout=stream, stderr=subprocess.STDOUT, cwd=ROOT)
                children.callback(stop_test_process, process)
                deadline = time.monotonic() + 60
                while 'subscribed' not in log.read_text():
                    if process.poll() is not None or time.monotonic() > deadline:
                        raise RuntimeError('MQTT process failed: ' + log.read_text()[-1500:])
                    time.sleep(.1)
            controller.start()
            if not controller.connection.connected.wait(30):
                raise RuntimeError('Controller MQTT connection failed')
            service = S06ControlService(Identity(), StateRepository(url), ControlReadAdapter(url),
                controller, run_id=run, group_actor_allowlist={'GROUP-01': frozenset({AUTHORIZED})})
            backend = FastAPI(); backend.include_router(S06ControlRoutes(service).router)
            dashboard = create_app(run_id=run, database_url=url,
                control_gateway=ControlGateway('http://127.0.0.1:18112','http://127.0.0.1:18113'))
            for app, port in ((backend,18112),(read_app(database_url=url),18113),(dashboard,18111)):
                server = uvicorn.Server(uvicorn.Config(app, host='0.0.0.0', port=port,
                    log_level='warning', access_log=False))
                thread = threading.Thread(target=server.run, daemon=True)
                servers.append(server); threads.append(thread); thread.start()
                deadline = time.monotonic() + 10
                while not server.started:
                    if not thread.is_alive() or time.monotonic() > deadline:
                        raise RuntimeError('Test HTTP server did not start')
                    time.sleep(.05)
            print('PR11_BROWSER_READY run=' + run, flush=True)
            finished.wait()
    finally:
        for server in servers: server.should_exit = True
        for thread in threads: thread.join(timeout=10)
        controller.stop()
        with psycopg.connect(base, autocommit=True) as connection:
            connection.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))


if __name__ == '__main__': main()

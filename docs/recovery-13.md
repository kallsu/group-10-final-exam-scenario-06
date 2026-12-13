# W5 fault orchestration and recovery (planned PR 13)

This runbook prepares isolated SQL fault windows for the owners of later
investigations. It does not execute those investigations, change James's
storage interfaces, or produce submission evidence. Coordinate the schedule,
fixture IDs, read/write expectations and results with James; Kai owns the
monitoring UI, Ryuu owns fixture/reset tools, and each investigation lead owns
their own results. Do not interrupt a shared or live database. Do not use a
production credential or real data.

## Isolation and behavior

`tools/s06_fault_proxy.py` runs two independent TCP listeners on loopback,
forwarding to a PostgreSQL server on the same host. The read and write gates
only affect clients explicitly configured to use the corresponding listener;
other database clients and data are untouched. The control socket lives in an
existing private, owner-controlled directory (mode 0700); it is mode 0600.
It never replaces an existing socket path. No SQL or payload is inspected.

An `interrupt` rejects new traffic and closes existing connections through the
selected gate, including requests in flight. In-flight transaction outcomes can
be uncertain; inspect the actual records before retrying. The other gate is
unaffected. `restore` permits **new** connections; clients must reconnect.
`status` shows gate state, listener port and active connections, not database
health. Restarting the proxy starts both gates restored and disconnects all
clients. Avoid killing it without allowing cleanup; if a crash leaves its Unix
socket behind, first verify that the proxy process is gone, then remove only
that socket from the private directory.

## Start a disposable environment

Use a dedicated PostgreSQL container and raw journal, not the team's active
stack. This example uses POSIX shell, Docker, Python 3.12 and the declared
backend/ingestion requirements. The ports must be free. These test credentials
are synthetic and must not be reused outside the disposable environment.

```sh
python -m pip install -r backend-api/requirements.txt -r ingestion/requirements.txt
S06_TEST_DIR="$(mktemp -d)"
S06_TEST_DB="s06-pr13-$(python -c 'import uuid; print(uuid.uuid4().hex[:12])')"
docker run -d --name "$S06_TEST_DB" \
  -e POSTGRES_USER=telemetry -e POSTGRES_PASSWORD=synthetic \
  -e POSTGRES_DB=telemetry -p 127.0.0.1:25433:5432 postgres:18.6
# Wait until this reports accepting connections.
docker exec "$S06_TEST_DB" pg_isready -U telemetry -d telemetry
export S06_DIRECT_URL='postgresql://telemetry:synthetic@127.0.0.1:25433/telemetry'
DATABASE_URL="$S06_DIRECT_URL" python -m ingestion.s06_schema
DATABASE_URL="$S06_DIRECT_URL" python -m ingestion.s06_state_schema
python tools/s06_fault_proxy.py serve --upstream-port 25433 \
  --read-port 25434 --write-port 25435 --control-socket "$S06_TEST_DIR/control.sock" &
S06_PROXY_PID=$!
# Wait for the JSON ready line before using the proxy.
export S06_FAULT_READ_URL='postgresql://telemetry:synthetic@127.0.0.1:25434/telemetry'
export S06_FAULT_WRITE_URL='postgresql://telemetry:synthetic@127.0.0.1:25435/telemetry'
python tools/s06_fault_proxy.py check --control-socket "$S06_TEST_DIR/control.sock"
```

`check` connects using the two environment URLs, which must point to the
corresponding loopback proxy ports, and executes `SELECT 1`. It prints only
`reachable`, `interrupted` or `unavailable`, never the URLs, and exits nonzero
unless both paths are reachable. This checks connectivity, not write privileges,
schema correctness, data integrity or recovery of a specific event.

In separate terminals, use a **fresh synthetic** `S06_RUN_ID`, the same broker
settings and the existing service commands. Assign the reader its own URL and
the writer its own URL; changing the environment of an already running
process does not reconfigure it. For example:

```sh
# Read service (James's existing read interface; loopback only).
DATABASE_URL="$S06_FAULT_READ_URL" python -m uvicorn ingestion.s06_read_api:app --host 127.0.0.1 --port 18082
# In a second terminal, set the same run ID and the appropriate S06_MQTT_HOST/PORT.
export S06_RAW_DB="$S06_TEST_DIR/raw.sqlite3"
DATABASE_URL="$S06_FAULT_WRITE_URL" python -m ingestion.s06_main
```

Ensure `S06_TEST_DIR`, URLs, run ID and broker settings are available in the
appropriate terminals. A separate observer and the fixture runner are described
in `docs/device-gateway.md`; SQL migration and raw/processed queries are in
`docs/ingestion-storage-03.md` and `docs/ingestion-storage-05.md`. Use a
local broker for development and label it as such. The scenario's external
broker requirement must be verified separately. The read service and writer
must actually connect through their assigned proxy ports; otherwise the proxy
cannot affect them. No automatically running application is reconfigured.

## Controlled fault windows

Before interruption: confirm the target is the disposable container, notify
and agree the window with James and affected owners, select a unique run ID,
verify both paths with `check`, and capture expected state using the existing
run-scoped read-only queries. Run a separate observer. Serialize the window
if any service is shared; never fault a teammate's active run.

```sh
python tools/s06_fault_proxy.py control --control-socket "$S06_TEST_DIR/control.sock" status
python tools/s06_fault_proxy.py control --control-socket "$S06_TEST_DIR/control.sock" interrupt read
python tools/s06_fault_proxy.py check --control-socket "$S06_TEST_DIR/control.sock"  # nonzero during interruption
python tools/s06_fault_proxy.py control --control-socket "$S06_TEST_DIR/control.sock" restore read
python tools/s06_fault_proxy.py check --control-socket "$S06_TEST_DIR/control.sock"
```

A routed read should return the existing safe HTTP 503 while interrupted and
return the same recorded event after restoration; use the existing S06 read API
and monitoring view to verify, without exposing database errors. A successful
connectivity check alone is not proof that the same event was restored.

For a write window, substitute `write` in the interrupt/restore commands. The
reader should stay usable. The writer's accepted local raw journal should remain
available on SQL failure. After restore, explicitly query the failed event ID in
both raw and SQL, then use a fresh ID to verify a successful write. The existing
pipeline documents **no automatic replay**: an accepted raw-only event remains
missed in SQL unless a separately documented recovery actually recovers it.
Never resend blindly after an uncertain in-flight write or claim replay occurred.
The proxy itself neither changes SQL privileges nor creates or deletes rows.

In all cases restore the affected gate, run `check`, confirm actual read/write
behavior and run-scoped records, and inform the owners that the window is over.
If restoration fails, stop the affected test clients, keep the run isolated and
report the failure; do not reset unrelated data to make the check pass.

## Tests and cleanup

```sh
python -m unittest tests.test_s06_fault_proxy -v
S06_FAULT_TEST_DATABASE_URL="$S06_DIRECT_URL" \
  python -m unittest tests.test_s06_fault_proxy -v
```

The opt-in SQL test creates a random schema, seeds synthetic records, tests
independent interruptions and recovery through the existing services, checks an
unrelated run, and removes only its own schema. Point it only at a disposable
loopback database. The test does not complete PR 14–17 investigations.

Stop the test clients and proxy, then remove **only** the container created in
this session. Preserve the journal if it is still needed for investigation;
only remove this private test directory when its contents are no longer needed.

```sh
kill "$S06_PROXY_PID"
wait "$S06_PROXY_PID"
docker stop "$S06_TEST_DB"
docker rm "$S06_TEST_DB"
# Optional, only after reviewing the contents and preserving needed records:
# rm -r "$S06_TEST_DIR"
```

Use Ryuu's `python -m s06_simulator.reset --run-id <run> --dry-run` before any
run-scoped reset; deleting a run is permanent and is not needed to operate the
proxy. Do not use `docker compose down --volumes` on a shared project.

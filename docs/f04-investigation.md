# F-04 SQL read failure and monitoring trace

Planned PR 17; Kai, student ID `6704864028`. Baseline:
`0e3b1273fa7ac398d129f8b479e666201b9faf29`. Planned prerequisites 06, 08 and 13
were merged before this investigation. Application code and shared interfaces
are unchanged. This record covers S06-C26 / S06-X26 / AC16 and the monitoring
trace S06-C20 / S06-X20 / AC01, not the other owners' investigations or final
submission assembly.

## Results and limitation

The initial pass and clean rerun passed on a dedicated **local broker** on
2026-12-13, with publication/query/reset captures from 08:06–08:08 UTC
(15:06–15:08 Asia/Bangkok). These are receipt/execution times; fixture observation
timestamps remain the original November values.

| Check in both passes | Observed result |
| --- | --- |
| Independent observation | QoS 1, retain false; separate observer and runner clients |
| C20 trace | `s06-trace-01`: one SQLite raw row, one SQL raw mirror, one processed row; 31 deg C agrees with phone browser |
| F-04 before fault | `s06-failure-04`: one row in each store; API and dashboard HTTP 200 |
| Read interruption | Read gate interrupted; write path reachable; existing direct SQL records unchanged |
| Safe failure | API HTTP 503, `{"error":"Read service unavailable"}`, `Cache-Control: no-store`; monitoring HTTP 503 and useful retry message |
| Phone error state | No reading card/stale value, no SQL/connection details, no horizontal overflow at 390 px |
| Restore | Same page's **Retry same request** returns HTTP 200 and the same ID/value, without republishing or changing filters |
| Clean rerun | Stop ingestion, preview scoped reset, reset only this run, confirm zero rows, restart clients and repeat both fixtures |
| Cleanup | Restore/check both gates, stop owned services, verify socket removed, remove only the three investigation containers |

**External-broker acceptance is pending.** A TCP probe reached
`test.mosquitto.org:1883`, and a separate Windows MQTT connection probe connected.
However, the Linux ingestion client repeatedly disconnected with code 128 before
subscription, including a 60-second retry window. A separate Linux MQTT probe
also timed out. No fixture publication on the external broker is claimed.
The owner approved local verification with this limitation retained. Both C20
and C26 must be repeated on the required broker before claiming final acceptance.

## Evidence and diagnosis

[The capture](../evidence/f04-investigation.yml) includes the verified student ID,
single-case debugging-schema entry, exact fixture/reset/fault command arguments,
exit codes, independent observer payloads, ingestion logs, parameterized queries
and returned rows, safe HTTP results, browser checks and regression logs.
The debugging entry is for later assembly with the other three cases; this PR
does not create or replace the shared `evidence/debugging.yml` or group answer.

The monitoring page uses its existing read-only SQL adapter. The JSON read API
uses James's existing read adapter. Both were connected to the same read gate;
the dashboard does **not** fetch its readings through that JSON API. The fault
therefore exercises both existing boundaries without introducing another adapter.
The write gate remains reachable, and direct read-only queries show persisted
data was not lost. Restoration allows new connections; the same-event retry
succeeds without a replay. No application defect was observed.

The browser test performs an outage/retry cycle. Each phase then has a second
explicit read interruption for direct storage snapshots and proxy health checks.
These are separate, timestamped windows, not simultaneous screenshots and SQL
queries. Both windows occur after seeding and before reset. Full query rows
before and after restoration preserve original IDs, values and timestamps.

Eight full-page screenshots use a 390 × 844 viewport, including before/error/
restored states and the C20 trace in each pass:

- [Initial trace](../evidence/f04/initial-trace-390.png)
- [Initial failure](../evidence/f04/initial-outage-390.png)
- [Initial recovery](../evidence/f04/initial-restored-390.png)
- [Clean trace](../evidence/f04/clean-rerun-trace-390.png)
- [Clean failure](../evidence/f04/clean-rerun-outage-390.png)
- [Clean recovery](../evidence/f04/clean-rerun-restored-390.png)

## Repeat the investigation

Use the disposable PostgreSQL setup and separate read/write gates from
[the W5 runbook](recovery-13.md). This requires a Linux/POSIX runtime for the
existing Unix control socket; do not change the proxy for Windows in this PR.
Use a dedicated database/raw journal and free ports. Never point this procedure
at a shared database. Install the existing ingestion/read/dashboard requirements
plus the dashboard test dependencies. For the optional browser test, Node,
Playwright and Microsoft Edge must be available on the browser host.

The recorded run used three owned containers (`s06-pr17-sql`,
`s06-pr17-runtime`, `s06-pr17-broker`) sharing an isolated network namespace.
Only SQL 25447, API 18087 and dashboard 18088 were published to host loopback.
Inside that namespace PostgreSQL listened on 5432, read/write gates on
25434/25435, and the local broker on 1883. No existing Compose project was
stopped or modified. Browser automation ran on the Windows host against the
published loopback ports. The repository was mounted read-only in the runtime.

Set the same fresh run ID in all terminals; retain the exact fixture event IDs.
The recorded run was `f04-20261213-kai-4028` with namespace
`128-354/s06/f04-20261213-kai-4028`. Reuse that namespace only after verifying the
scoped reset, or choose a fresh one. Set `S06_RAW_DB` outside the repository.
Use the runbook's `S06_DIRECT_URL`, `S06_FAULT_READ_URL`,
`S06_FAULT_WRITE_URL`, and `S06_TEST_DIR` variables without recording credentials.
Set `S06_MQTT_HOST=test.mosquitto.org` and `S06_MQTT_PORT=1883` for the required
external rerun. If using a dedicated local broker, explicitly label the result.

Start the migrated database and proxy first, then these separate processes:

```sh
DATABASE_URL="$S06_FAULT_READ_URL" python -m uvicorn ingestion.s06_read_api:app --host 0.0.0.0 --port 18087
DATABASE_URL="$S06_FAULT_READ_URL" python -m uvicorn dashboard.app:app --host 0.0.0.0 --port 18088
DATABASE_URL="$S06_FAULT_WRITE_URL" python -m ingestion.s06_main
```

The `0.0.0.0` bindings above are inside the isolated container only; publish them
to host **127.0.0.1**, or use `--host 127.0.0.1` when running directly on Linux.
Wait for startup and `subscribed ... qos=1` before publishing.
For each phase (`initial`, then `clean-rerun`):

```sh
PHASE=initial
DATABASE_URL="$S06_DIRECT_URL" python -m s06_simulator.reset --run-id "$S06_RUN_ID" --dry-run
python -m s06_simulator.observe --run-id "$S06_RUN_ID" --count 2 --timeout 90 --output "$S06_TEST_DIR/$PHASE-observer.jsonl"
# Run the observer in another terminal; wait for granted_qos=[1, 1, 1].
DATABASE_URL="$S06_DIRECT_URL" python -m s06_simulator.runner --case S06-C20 --timeout 20 --linger 1 --output "$S06_TEST_DIR/$PHASE-runner.jsonl"
DATABASE_URL="$S06_DIRECT_URL" python -m s06_simulator.runner --case S06-C26 --timeout 20 --linger 1 --output "$S06_TEST_DIR/$PHASE-runner.jsonl"
```

Confirm both events are stored before testing. Query SQLite `raw_events`, SQL
`s06_raw_events` and `s06_processed_readings` with the run/event parameters:

```sql
-- SQLite parameters: (run_id, event_id)
SELECT * FROM raw_events WHERE run_id=? AND event_id=?;
-- psycopg parameters: (run_id, event_id), in a read-only transaction
SELECT * FROM s06_raw_events WHERE run_id=%s AND event_id=%s;
SELECT * FROM s06_processed_readings WHERE run_id=%s AND event_id=%s;
```

Use the unaffected direct URL for these queries. Expect one row in each table
for each ID, processed numeric value 31 and unit `deg C`. Compare the observer
payload with the raw payload and original event/timestamp/value with SQL and UI.
The retained capture has actual parameters and rows, not only row-count claims.

Run [the live browser check](../tests/test_monitoring_f04_browser.cjs) with:

```sh
export S06_F04_DASHBOARD=http://127.0.0.1:18088
export S06_F04_API=http://127.0.0.1:18087
export S06_F04_RUN_ID="$S06_RUN_ID"
export S06_F04_PHASE="$PHASE"
export S06_F04_OUTPUT=/path/to/private/capture-directory
# Example when the browser host controls the disposable runtime via Docker:
export S06_F04_CONTROL='["docker","exec","s06-pr17-runtime","python","tools/s06_fault_proxy.py","control","--control-socket","/tmp/s06-pr17/control.sock"]'
# Set S06_PLAYWRIGHT_MODULE if Playwright is outside dashboard/node_modules.
node tests/test_monitoring_f04_browser.cjs
```

`S06_F04_CONTROL` is a JSON argument array, executed without a shell. It must
target only the disposable proxy. For direct Linux use, give the corresponding
Python executable, proxy script and socket. The test interrupts/restores reads,
checks API and browser statuses, clicks the same-page retry, asserts layout and
no stale card, writes screenshots/results, and restores the gate in `finally`.

For the separate storage-check window, use these exact existing commands;
capture the above queries and HTTP lookup before, during and after the fault:

```sh
python tools/s06_fault_proxy.py control --control-socket "$S06_TEST_DIR/control.sock" interrupt read
python tools/s06_fault_proxy.py check --control-socket "$S06_TEST_DIR/control.sock"
# Expected nonzero check: read interrupted, write reachable.
# GET /api/v1/s06/readings?run_id=<run>&event_id=s06-failure-04 => safe 503.
# Direct SQL rows remain present. Do not republish either fixture.
python tools/s06_fault_proxy.py control --control-socket "$S06_TEST_DIR/control.sock" restore read
python tools/s06_fault_proxy.py check --control-socket "$S06_TEST_DIR/control.sock"
# Requery the same event => HTTP 200 and 31 deg C.
```

After saving captures, stop the owned ingestion process before reset:

```sh
DATABASE_URL="$S06_DIRECT_URL" python -m s06_simulator.reset --run-id "$S06_RUN_ID" --dry-run
DATABASE_URL="$S06_DIRECT_URL" python -m s06_simulator.reset --run-id "$S06_RUN_ID"
DATABASE_URL="$S06_DIRECT_URL" python -m s06_simulator.reset --run-id "$S06_RUN_ID" --dry-run
```

Verify zero raw/SQL rows, restart ingestion/observer and repeat with
`PHASE=clean-rerun`. No device simulator or controller is required for these
telemetry/read cases. After the second reset, restore/check the proxy, stop only
the owned processes and remove only the dedicated containers. Preserve captures
before removing their runtime; do not use shared Compose shutdown or broad cleanup.

## Verification

- Focused dashboard/monitoring/SQL/proxy suite: 25 tests, 24 passed, one optional
  older live-browser harness skipped. Real SQL and proxy integration were enabled.
- Read/state suite: 18 tests, 16 passed, two optional live-MQTT tests skipped.
- New F-04 browser test: initial and clean rerun passed with real HTTP/SQL,
  including C20 trace and eight screenshots total. No page errors or overflow.
- The first focused invocation lacked `tests` on `PYTHONPATH`, causing an
  existing sibling-test import error. The corrected invocation below passed;
  no test or application code was changed to hide the error.

```sh
PYTHONPATH=.:tests S06_DASHBOARD_TEST_DATABASE_URL="$S06_DIRECT_URL" \
S06_FAULT_TEST_DATABASE_URL="$S06_DIRECT_URL" \
python -m unittest tests.test_dashboard tests.test_dashboard_monitoring tests.test_dashboard_sql tests.test_s06_fault_proxy -v
PYTHONPATH=.:tests S06_STATE_TEST_DATABASE_URL="$S06_DIRECT_URL" \
python -m unittest tests.test_s06_state -v
```

Local checks do not clear the external-broker acceptance gate. No final
group-answer validation or complete submission readiness is claimed. Commit,
push and PR creation require separate approval; this PR must not be self-merged.

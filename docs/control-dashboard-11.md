# PR 11: control dashboard

The control page uses the existing Python dashboard layout and components at
`/control`. Production presentation never generates device reports, simulates
effects, implements permissions, publishes MQTT, or decides arbitration winners.
All writes go through Ponha's authorized PR 09/10 API; history uses James's PR 08
read service. Original telemetry remains on `/monitoring` unchanged.

## Run

Install `dashboard/requirements.txt`. Start the existing backend, SQL migrations,
device simulator and state subscriber as described in `controller-09.md` and
`controller-10.md`, using the same fresh `S06_RUN_ID`. Run one backend worker per
run. Start James's read service on loopback port 18082 as documented in
`ingestion-storage-08.md`.

Set these server environment variables before starting the dashboard:

```text
S06_RUN_ID=<active synthetic run>
DATABASE_URL=<existing monitoring SQL connection URL>
S06_CONTROL_API_URL=http://127.0.0.1:8000
S06_READ_API_URL=http://127.0.0.1:18082
```

Use the backend's actual host-reachable port if it differs from 8000. The two
service URLs must be HTTP origins without credentials, paths, queries or
fragments. They are server configuration, never browser-supplied destinations.
Absent service configuration returns a safe 503 without fixture fallback.

```sh
python -m uvicorn dashboard.app:app --host 127.0.0.1 --port 18081 --no-access-log
```

Open `http://127.0.0.1:18081/control`. Enter an existing fictional demo credential
from the backend, choose GROUP-01 or a site device, and choose a command. No
permission setting or actor ID is accepted from the UI. The backend checks the
identity and allowlist for every write and command-report request. History is the
existing read-only PR 08 interface, with the same access behavior as that service.
The dashboard does not introduce a new authentication or history access policy.

## Decision collection and confirmation

1. Use a new decision window ID and check its UTC time. Optional normalized
   observations apply to the selected target; omitted sensor inputs stay absent.
   These values are decision inputs, not persisted telemetry replacements.
2. Open the decision window. For C09, supply observed power 1200 W and queue
   `switch non-essential load on` in that same window. A device target opens
   observations for that device; a group target supplies both registered members.
3. Queue all intended device/group commands. Acceptance means collection only.
4. Resolve and send once, after all candidates have arrived. The backend returns
   every candidate, command ID, source/reason, selection and dispatch status.
   The UI displays those decisions without choosing a winner itself.
5. Selected command reports are retrieved from the authorized device endpoint.
   The page distinguishes broker acknowledgement from a separate device report,
   checks its command correlation and displays report ID, status, UTC time,
   reported state, effect and actuator snapshot. A rejected or mismatched report
   is identified explicitly. Missing reports never imply initial or final state.

The browser checks reports every second for up to ten seconds. A report wait
timeout means the result is unknown, not that the device failed. Use Refresh
device reports or query history; no automatic command resubmission occurs.
Service requests have a five-second gateway timeout and seven-second browser
deadline. A timed-out send can still have reached the backend: inspect history
before retrying. After a backend restart use a fresh run, as required by PR 10.

History requests are scoped by run, optional device and command ID, limited to
100 records. Every record shows backend arbitration metadata, both same-window
candidates, selected command/reason and the actual report separately. Losing
candidates are marked not dispatched and are not polled as missing effects.
Empty results and retrieval failures are distinct; errors clear stale history.
Use the monitoring link to inspect original source readings separately.

Credentials are held only in the password input for the current page, cleared on
page exit, and sent as authorization headers to the fixed control service. They
are never stored in URLs, browser storage, history requests or rendered results.
Redirects from services are not followed. Private upstream exception/HTML text
is replaced with safe status-specific messages. Serve this teaching dashboard
on loopback; this PR does not add public deployment infrastructure.

## Tests

```sh
python -m pip install -r dashboard/requirements-test.txt
python -m unittest discover -s tests -p 'test_dashboard*.py' -v
python -m unittest discover -s tests -p 'test_s06_control_api.py' -v
python -m unittest discover -s tests -p 'test_s06_automation.py' -v
python -m unittest discover -s tests -p 'test_s06_tick_regressions.py' -v
```

`test_dashboard_control.py` uses the actual backend service/routes with transport
and storage doubles for presentation boundary checks, plus a real local HTTP
server for forwarding, safe errors, redirect refusal and credential separation.
It does not claim live MQTT or SQL verification.

For the opt-in live browser check, set `S06_CONTROL_TEST_DATABASE_URL` to a
disposable PostgreSQL database and run:

```sh
python -m tests.control_dashboard_live
```

The test-only harness creates a random schema/run, applies unchanged migrations,
seeds original readings using the existing validation/write contract, and starts
the actual simulator and separate SQL state subscriber. It uses the real
controller authorization/arbitration service with test-only fictional identity
resolution (`authorized` / `other`), actual command persistence and actual MQTT
transport. The production dashboard never imports this harness or its identity
fixture. It waits for subscriptions and exposes the dashboard on port 18111.
The default MQTT broker remains `test.mosquitto.org:1883`; existing
`S06_MQTT_HOST`/`S06_MQTT_PORT` overrides permit isolated local transport checks.
Report local-broker checks separately from external-broker checks.

In another terminal, use the Edge/Node/Playwright setup in `dashboard/README.md`:

```sh
node tests/test_control_dashboard_browser.cjs
```

Optional `S06_CONTROL_BROWSER_URL` selects the harness URL;
`S06_PLAYWRIGHT_MODULE` selects an existing Playwright Core installation.
The browser script checks C06 group reports, C22 single-device correlation,
C09 safety OFF and both candidates, 900 W effect, denied controls, history and
390/1440 px layout. Its history-error interception is explicitly simulated,
not PR 17's SQL fault investigation. Ctrl+C stops test processes and removes
only the harness's random schema. No evidence files, final runner, C30 timings,
fault orchestration or submission artifacts are produced by PR 11.

The shared changes are limited to router registration, the Control navigation
link and the prior test asserting that the reserved route returned 404. Backend,
schema, monitoring implementation and shared styles remain unchanged.

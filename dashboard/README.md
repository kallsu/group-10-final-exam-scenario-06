# Monitoring dashboard — PR 06

Kai owns presentation and shared UI. Under the team lead's PR 06-only exception recorded in both course planning files, `sql_reader.py` adds read-only access to James's existing processed-reading schema. Canonical migrations, ingestion and all write logic remain with James. The adapter implements the existing `ProcessedReadingStore.get` and `list_readings` read contract; it adds no backend API or state/history work.

## Start and connect

```sh
python -m pip install -r dashboard/requirements.txt
python -m uvicorn dashboard.app:app --host 127.0.0.1 --port 18081
```

Set `DATABASE_URL` to the intended reachable PostgreSQL database and `S06_RUN_ID` to the active ingestion run. Apply James's migration and run his ingestion process as documented in `docs/ingestion-storage-05.md`; the dashboard never migrates or seeds a database. Open http://127.0.0.1:18081/monitoring. The form can change run ID without restarting.

`create_app()` constructs `PostgreSQLReader` from `DATABASE_URL`. Tests or an infrastructure composition point may pass `create_app(store=reader, run_id=active_run)` explicitly. With no URL/reader the application returns a safe 503; it never substitutes fixtures or reports a failed read as an empty result.

Every adapter transaction begins read-only, has a five-second statement timeout and uses parameterized queries with a five-second connection timeout. Connections are closed after each read. Queries return typed `ProcessedReading` objects with original NUMERIC values and timezone-aware timestamps. Missing rows are distinct from connection/query failures. No runtime module imports the temporary fixtures. Shared Docker/startup changes remain with infrastructure ownership.

## Behavior and shared conventions

- `/` redirects to `/monitoring`. Filters use GET parameters: `run_id`, `device_id`, `sensor_field`, `event_id`. Site IDs match device IDs in the existing registry. Every read is run-scoped.
- Recent readings are bounded to 100, newest observation first with event ID as the tie-breaker. This is a recent-history view, not a guarantee that all devices have readings in the window. Exact event lookup uses `get`, so an older event remains addressable outside that window.
- Optional site/field restrictions also apply to exact event lookup. No match produces an explicit empty state. Invalid filters return 400 without querying the reader.
- Read failures produce a safe 503 and an alert without stale cards or private exception details. Retry preserves the same URL and event ID. Loading feedback appears on valid form submission; browser history restoration resets it. Server-rendered navigation still works without scripts.
- Original values, units, event/device/run/source IDs, source status, acceptance status and fractional UTC observation times remain visible. Missing source metadata is explicit. Device reports and simulated effects are separate later work.
- Shared templates/components and styles remain with Kai. Kass extends separate control templates/modules in PR 11. `/control` stays reserved and non-interactive.
- At 390 px cards and filters stack; long IDs wrap. Named fields, keyboard focus, a skip link and 44 px controls are retained.

## Verification

```sh
python -m pip install -r dashboard/requirements-test.txt
python -m unittest discover -s tests -p 'test_dashboard*.py' -v
```

Browser tests use an explicit test-only reader. The fixture source is under `tests/`; no production module loads it. Start the harness from the repository root:

```sh
python -m uvicorn test_dashboard_monitoring:browser_app --app-dir tests --host 127.0.0.1 --port 18082
npm install --prefix dashboard --no-save --package-lock=false playwright-core@1.61.1
```

Set `S06_DASHBOARD_TEST_URL=http://127.0.0.1:18082`, then run `node tests/test_dashboard_browser.cjs`. Microsoft Edge and Node 22 are required for browser checks only. An existing Playwright Core installation can be selected using `S06_PLAYWRIGHT_MODULE` with its absolute module path.

Tests check filtering, run isolation, event lookup, original metadata, safe 503 responses, restoration of the same event, loading feedback, empty results, keyboard access, target height and overflow at 390/1440 px. The 503 test is a contract simulation, not the later actual SQL failure investigation.

## Real PostgreSQL and browser verification

Use a disposable PostgreSQL database, then set `S06_DASHBOARD_TEST_DATABASE_URL` to its connection URL. Integration tests create randomly named schemas, use James's unchanged migration/validation/write code to populate them, and remove only those schemas after each test. They cover read-only enforcement, limits/order, injection resistance, run/site/field scope, source metadata, fractions, Boolean false/zero, real connection failure and same-event recovery.

```sh
python -m unittest discover -s tests -p 'test_dashboard*.py' -v
```

For automatic SQL/browser agreement checks also set `S06_DASHBOARD_SQL_BROWSER=1`. Node 22, Microsoft Edge and Playwright Core must be available as described above. The test launches a short-lived local dashboard, reads expected values directly from SQL, and verifies all original reading values, IDs, units, status, source metadata and observation timestamps at 390 px and 1440 px. It checks site/run isolation and layout. No manual seeding or expected-row file is needed; temporary files stay outside the repository and are cleaned up.

Without those environment variables the corresponding integration/browser checks skip explicitly. The separate contract harness checks simulated HTTP 503, empty/loading states and keyboard behavior. These checks do not implement PR 17's fault orchestration or produce evidence files. Live external-MQTT acceptance, control and reported-state work remain outside PR 06.

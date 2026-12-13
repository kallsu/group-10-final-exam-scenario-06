# F-02 SQL write failure investigation (W2, C24 / AC14)

Planned PR 15. Owner: James, student ID `6704864008`. This investigation uses
S06-C24 / S06-X24 and the existing PR 12 runner/reset and PR 13 fault proxy.
The inspected baseline is merged `main` at
`04e2dc0c50386f36ad43d1a0f5d5a2624f3c2825`, including planned PR 14 (GitHub #19).
No implementation defect was found; this change supplies investigation evidence.

## Actual result

Both the initial pass and the clean rerun passed the local C24 checks on
2026-12-13, 05:44:16–05:44:24 UTC (12:44:16–12:44:24 Asia/Bangkok).

| Check, in each pass | Actual result |
| --- | --- |
| Known state | Both fixture IDs absent from SQLite and SQL before injection |
| Write interruption | Write gate interrupted; read gate reachable |
| Original ID received | Independent observer captured QoS 1 telemetry, retain false |
| Original raw survives | One committed SQLite `raw_events` row, value 31 deg C |
| SQL while interrupted | Zero `s06_raw_events` mirror rows and zero `s06_processed_readings` rows |
| Error | `sql_failed raw_retained run=f02-95d148be5a4a43e1 event=s06-failure-02` |
| Restore and original-ID requery | Both gates reachable; SQLite row still present; SQL rows still absent |
| Failed-event classification | **Missed**; no retry/replay attempted or claimed |
| Fresh ID after restore | One SQLite row, one SQL raw-mirror row, one accepted processed row, value 31 deg C |
| Original rechecked after fresh success | Still raw-only and missed |
| Scoped reset | Target run emptied in SQLite and all four SQL tables; separate control run unchanged |

The reader returned HTTP 200 with `{"readings":[]}` for the missed event during
the write interruption and after restoration. This is a write-failure
investigation; it does not claim the read-outage/503 checks assigned to F-04.

**External broker limitation:** an actual connection attempt to
`test.mosquitto.org:1883` failed after the transport's 60-second connection
timeout. No fixture was published there. Both C24 passes used a dedicated local
Mosquitto broker. The required external-broker verification remains unverified.

## Environment and evidence

| Item | Actual value |
| --- | --- |
| Run ID | `f02-95d148be5a4a43e1` |
| Namespace | `128-354/s06/f02-95d148be5a4a43e1` |
| Failed event ID | `s06-failure-02` |
| Fresh event ID | `s06-failure-02-fresh` |
| Device / field | `SITE-01` / `room_temperature` |
| Original / fresh fixture timestamps | `2026-11-25T12:12:00Z` / `2026-11-25T12:24:01Z` |
| Broker | `eclipse-mosquitto:2`, loopback `127.0.0.1:32773` |
| SQL | Dedicated PostgreSQL 18.6 container, loopback upstream port 32772 |
| Fault proxy | Read port 62566, write port 62567; separate private control socket |
| Read API | Loopback port 62568, connected through the read gate |
| Writer | Existing `ingestion.s06_main`, connected through the write gate |
| Control run / event | `f02-control-59472cc3036b` / `f02-control-event` |

[The YAML capture](../evidence/f02-investigation.yml) contains the actual command
arguments, exit codes, fault/check/reset output, timestamped independent MQTT
observations, runner publication captures, ingestion logs, parameterized
SQLite/PostgreSQL queries and returned rows, HTTP results and cleanup checks.
Its `observations` sequence distinguishes `initial` and `clean-rerun` phases;
`native_captures` preserves runner/ingestion/observer output. The fixture's nested
`fresh_payload.run_id` remains its original template value in the failed raw
payload; the actual follow-up publication uses the active run ID, as captured.
Historical fixture timestamps are distinct from actual December receipt times.

The `debugging_case` entry conforms to the single-case item definition in
`template/debugging.schema.yml`. At final assembly, add it to the shared
`evidence/debugging.yml` alongside the other owners' cases. The full schema
requires at least four cases; this PR does not invent those cases or change the
shared roster. The investigation capture is an additional YAML evidence file,
not a replacement for the final four-case submission.

## Diagnosis and recovery

The existing pipeline validates the event and commits its durable SQLite raw
journal before connecting to PostgreSQL. Interrupting the writer gate before
publication deterministically prevents that connection. Consequently the SQL
raw mirror is also absent; the surviving raw record is specifically the SQLite
journal, not `s06_raw_events` in the failed SQL service.

The existing subscriber acknowledges `sql_failed` after durable raw storage.
Restoring the proxy permits new SQL connections but does not replay journaled
events. Exact redelivery is deduplicated by the journal and is not a recovery
mechanism. In both passes explicit original-ID queries remained empty in SQL
after restoration and after fresh-event success. The original event is recorded
as missed. No migration, processing change, automatic retry or replay was added.

Restoration was verified by the proxy's connectivity check **and** the new-ID
publication storing an accepted SQL row. Both original IDs and numeric values
were preserved. The independent observer recorded exactly the failed and fresh
publications in each pass, using separate observer and runner clients.

After each pass, ingestion was stopped before reset. The PR 12 reset was first
previewed, then applied to this run only. It removed two SQLite raw rows, one
SQL raw-mirror row and one processed row; command/state counts were zero. The
separate sentinel retained one SQLite raw row, one SQL raw-mirror row and one
processed row before and after each reset. The clean rerun deliberately reused
the fixed fixture IDs and same namespace **after zero counts were verified**.
The two passes have separate timestamped captures.

At completion both gates were restored/rechecked, owned clients and proxy were
stopped, and the proxy removed its socket. After regression testing, only the
two disposable investigation containers were stopped and auto-removed; their
absence was verified at 05:48:01 UTC. No shared service was interrupted. Final
run data was reset only after its query results and logs had been captured.

## Run and verify

Use the disposable setup in [the PR 13 runbook](recovery-13.md), including its
dependency installation, migrations and private control directory. Use free
loopback ports and a dedicated raw journal; the recorded ports above describe
the completed run and are not reserved. Start a dedicated broker as described
in [the device guide](device-gateway.md), or leave broker environment overrides
unset to attempt the external broker. Label whichever broker is actually used.

In every relevant terminal, use the same fresh synthetic `S06_RUN_ID`,
`S06_RAW_DB` and broker settings. Assign the writer `DATABASE_URL` to
`S06_FAULT_WRITE_URL`, the read API to `S06_FAULT_READ_URL`, and the fixture
runner/reset to the dedicated upstream `S06_DIRECT_URL` for known-state checks.
Keep the read API and proxy running through the original-ID requery.

1. Start the existing writer and a separate observer. Wait for both subscription
   confirmations before proceeding. The observer must see QoS 1.

   ```sh
   DATABASE_URL="$S06_FAULT_WRITE_URL" python -m ingestion.s06_main
   # In another terminal; keep captures outside the repository.
   python -m s06_simulator.observe --run-id "$S06_RUN_ID" \
     --output "$S06_TEST_DIR/initial-observer.jsonl" --count 2 --timeout 90
   ```

2. Preview target counts and confirm both IDs absent, then interrupt only the
   disposable write gate. `check` must report read reachable/write interrupted
   and exit nonzero. Inject the failed fixture once and wait for the error log.

   ```sh
   DATABASE_URL="$S06_DIRECT_URL" python -m s06_simulator.reset --run-id "$S06_RUN_ID" --dry-run
   python tools/s06_fault_proxy.py control --control-socket "$S06_TEST_DIR/control.sock" interrupt write
   python tools/s06_fault_proxy.py check --control-socket "$S06_TEST_DIR/control.sock"
   DATABASE_URL="$S06_DIRECT_URL" python -m s06_simulator.runner --case S06-C24 \
     --timeout 15 --linger 0.5 --output "$S06_TEST_DIR/initial-failed.jsonl"
   ```

3. Query the original ID in SQLite and both SQL tables while interrupted and
   after restoration. Use the queries/parameters under each YAML `snapshot`;
   `?` placeholders are SQLite and `%s` are psycopg. SQL queries must use the
   unaffected read URL. The query contracts are also described in
   [storage PR 03](ingestion-storage-03.md) and [ingestion PR 05](ingestion-storage-05.md).

   ```sh
   python tools/s06_fault_proxy.py control --control-socket "$S06_TEST_DIR/control.sock" restore write
   python tools/s06_fault_proxy.py check --control-socket "$S06_TEST_DIR/control.sock"
   # Requery s06-failure-02 now: raw journal 1, SQL raw 0, processed 0.
   # GET /api/v1/s06/readings?run_id=<run>&event_id=s06-failure-02 => 200, readings [].
   DATABASE_URL="$S06_DIRECT_URL" python -m s06_simulator.runner --case S06-C24 --follow-up \
     --timeout 15 --linger 0.5 --output "$S06_TEST_DIR/initial-fresh.jsonl"
   # Requery both IDs: fresh 1/1/1 and accepted value 31; original remains 1/0/0.
   ```

4. Preserve observations and query output, stop the writer, preview reset,
   reset only the explicit run, and confirm zero counts. Keep a separate
   synthetic control run if verifying isolation. Restart writer/observer and
   repeat steps 2–3 with separate `clean-rerun` capture names, then repeat reset.

   ```sh
   DATABASE_URL="$S06_DIRECT_URL" python -m s06_simulator.reset --run-id "$S06_RUN_ID" --dry-run
   DATABASE_URL="$S06_DIRECT_URL" python -m s06_simulator.reset --run-id "$S06_RUN_ID"
   ```

5. Restore/check the gate even after a failed assertion, stop only the owned
   clients/proxy and disposable containers, and verify their cleanup. Never
   reset unrelated runs or remove shared Docker volumes.

## Validation

Actual results from the same baseline and disposable database:

- C24 real MQTT/SQLite/PostgreSQL exercise: initial pass and clean rerun passed.
- Relevant fault-proxy, runner, ingestion and storage tests: 50 ran, OK,
  3 skipped with opt-in SQL tests enabled. An earlier restricted-sandbox attempt
  could not bind local sockets; the authorized rerun passed.
- Full Python discovery with the six opt-in SQL database variables enabled:
  285 ran in 19.216 seconds, OK, 11 skipped. Skips are not reported as passes.
- Frontend regression: 10 passed, zero skipped.
- `python tools/validate.py --examples`: passed. This validates examples,
  not the unfinished team's final submission.

Run the focused checks against a new disposable database after migrations:

```sh
S06_STORAGE_TEST_DATABASE_URL="$S06_DIRECT_URL" \
S06_FAULT_TEST_DATABASE_URL="$S06_DIRECT_URL" \
  python -m unittest tests.test_s06_fault_proxy tests.test_s06_runner \
    tests.test_s06_ingestion tests.test_s06_storage -v
node --test tests/test_personal_access_frontend.mjs
python tools/validate.py --examples
```

For full Python discovery, additionally set `S06_STATE_TEST_DATABASE_URL`,
`S06_DASHBOARD_TEST_DATABASE_URL`, `REGISTRATION_TEST_DATABASE_URL` and
`PERSONAL_ACCESS_TEST_DATABASE_URL` to that disposable direct URL, then run
`python -m unittest discover -s tests`. The recorded YAML includes exact command
summaries and SHA-256 hashes of the locally retained Python test logs.

The issue and PR must retain the missed-event diagnosis and external-broker
limitation. Creating them, committing and pushing require the owner's separate
approval. No subsequent investigation or final submission assembly is included.

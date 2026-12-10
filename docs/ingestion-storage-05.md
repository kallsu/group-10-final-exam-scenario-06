# PR 05: S06 telemetry ingestion

Owner: James. Builds on PR 02 transport/registry, PR 03 storage contracts, and
main containing Kai's PR 04. The new entry point is `python -m ingestion.s06_main`.
Lesson 11 ingestion, dashboard files, Docker/Compose and shared startup are
unchanged. This stage has no state/command consumer, HTTP API, replay runner,
fault hook or investigation/evidence output. Those remain with later PRs.

## Pipeline and durability

1. Decode UTF-8 strictly and require a JSON object. Reject malformed JSON,
   duplicate JSON keys, non-finite numbers, invalid Unicode, missing fields,
   wrong value types, unknown devices/fields, mismatched units and run/topic
   identities before any storage call. C21's supplied invalid fixture and
   missing numeric values are both rejected. Boolean values cannot pass as
   numbers, and motion requires a JSON Boolean.
2. Commit the accepted event to the SQLite raw journal using WAL and
   `synchronous=FULL`. The `(run_id, event_id)` primary key prevents duplicate
   acceptance across threads, processes and restarts. Existing records are
   never replaced. The original JSON text, IDs, values and timestamps are kept.
3. Mirror raw data into `s06_raw_events`, commit it, then write the original
   typed reading to `s06_processed_readings` in another transaction. PostgreSQL
   primary keys provide a second idempotency boundary. A conflicting stored
   raw payload is never overwritten or processed as a new reading.
4. A PostgreSQL error logs `sql_failed raw_retained`; the committed SQLite raw
   record remains available even if PostgreSQL is unreachable. If a processed
   write fails, its previously committed SQL raw row also survives. A failed
   SQLite write prevents SQL writes and MQTT acknowledgement; ingestion exits
   with status 1 so it can be restarted after raw storage is restored.

MQTT uses `test.mosquitto.org:1883`, QoS 1, the PR 02 namespace
`128-354/s06/{run_id}/telemetry/+` and client ID `s06-{run_id}-ingestion`.
The persistent MQTT session and manual acknowledgement allow an unacknowledged
packet to be redelivered after a raw-storage failure. Successfully journaled
messages, duplicates and rejected messages are acknowledged. Reconnection
resubscribes; command/state topics are outside this consumer. QoS 0 telemetry
is rejected. Use one active ingestion client per run ID.

There is **no automatic replay** of journaled events after SQL failures or a
crash between raw acceptance and SQL processing. Redelivering an already
journaled ID logs `duplicate` and does not retry SQL. Retain the journal and
classify a missing SQL row honestly; explicit recovery tooling/investigation
is deferred. A fresh valid event ID can succeed after SQL restoration.

`status=accepted` is telemetry acceptance, separate from optional source
`status` stored as `source_status`. Supplier source payload/IDs and fixture
extras survive in raw JSON. Decimal JSON numeric tokens are written to NUMERIC
without binary floating-point rounding. Observation times must follow PR 02's
UTC ISO format ending in `Z`, with at most six fractional digits (PostgreSQL
precision). Receipt/processing times are real UTC times, not fixture times.
Simulated effects never replace source readings.

## Run locally

From the repository root, install the declared ingestion dependencies:

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -r ingestion/requirements.txt
```

Set `DATABASE_URL` to the intended PostgreSQL service. The supplied Compose SQL
service is internal; host-run Python needs a reachable database endpoint. For a
separate local development database, this optional command uses a dedicated
container and named volume, without changing the team's stack:

```sh
docker run -d --name s06-pr05-postgres \
  -e POSTGRES_USER=telemetry -e POSTGRES_PASSWORD=telemetry \
  -e POSTGRES_DB=telemetry -p 127.0.0.1:15432:5432 \
  -v s06-pr05-postgres:/var/lib/postgresql postgres:18.6
docker exec s06-pr05-postgres pg_isready -U telemetry -d telemetry
export DATABASE_URL='postgresql://telemetry:telemetry@127.0.0.1:15432/telemetry'
```

Wait until `pg_isready` reports accepting connections, then apply PR 03's
repeatable migration. Keep the raw file on persistent local storage, outside
the repository and evidence directories. Preserve its adjacent `-wal` and
`-shm` files while the journal is in use.

```sh
python -m ingestion.s06_schema
export S06_RUN_ID="$(python -c 'import uuid; print(uuid.uuid4().hex)')"
export S06_RAW_DB="$PWD/../s06-pr05-data/raw.sqlite3"
python -m ingestion.s06_main
```

`S06_RUN_ID`, `S06_RAW_DB` and `DATABASE_URL` are required; `--run-id` and
`--raw-db` override the first two. `S06_MQTT_HOST` and `S06_MQTT_PORT` override
the PR 02 broker defaults for a local broker. Startup does not migrate or seed
SQL automatically. Wait for `subscribed run=... qos=1` before injecting.
Ctrl+C or SIGTERM stops the subscriber; restarting with the same run ID and
journal retains deduplication. Keep journals for different concurrent runs in
the same file or separate files; every lookup must include run ID.

In another terminal, activate the same environment and set the **same** run ID:

```sh
export S06_RUN_ID='<copy the active run ID>'
python -m s06_simulator.inject --case S06-C20
python -m s06_simulator.inject --case S06-C21
python -m s06_simulator.inject --case S06-C20  # duplicate, not a second SQL row
python -m s06_simulator.inject --case S06-C05
```

Expected logs: `stored` for valid new telemetry; `rejected ... reason=...` for
C21; `duplicate` for the second C20. Numeric/Boolean fields, units and IDs stay
unchanged. Logs report fixed reasons and IDs, without credentials or complete
payloads. Run-scoped fictional fixture data is the only data used here.

## Read-only inspection

The raw journal remains readable while SQL is unavailable. Use the actual run
ID in these queries; `s06-bad-01` should be absent after C21:

```sh
sqlite3 -readonly "$S06_RAW_DB" \
  "SELECT event_id, observed_at, received_at, payload FROM raw_events
   WHERE run_id='$S06_RUN_ID' AND event_id='s06-trace-01';"
```

PostgreSQL queries are in `docs/ingestion-storage-03.md`. For the optional
development container above, inspect the same keys without writing:

```sh
docker exec -it s06-pr05-postgres psql -U telemetry -d telemetry
```

```sql
BEGIN READ ONLY;
SELECT event_id, payload FROM s06_raw_events
WHERE run_id = '<active run ID>' AND event_id = 's06-trace-01';
SELECT event_id, sensor_field, numeric_value, boolean_value, unit, status,
       source_id, source_status, observed_at
FROM s06_processed_readings
WHERE run_id = '<active run ID>' AND event_id = 's06-trace-01';
COMMIT;
```

Kai's dashboard continues to show its explicitly temporary fixtures until
PR 06. SQL inspection is the live result of PR 05. Telemetry read APIs, actual
state reports, command history, HTTP 503 and recovery investigations are not
implemented here.

## Tests

Unit tests run without a broker or PostgreSQL; integration tests skip explicitly
until enabled. SQL tests create/drop only random test schemas. MQTT tests use
a fresh random namespace and an actual subscriber subprocess, then restart it
to verify deduplication. Logs and raw files stay in temporary directories
outside the repository; no evidence files are generated.

```sh
python -m unittest tests.test_s06_ingestion -v
S06_STORAGE_TEST_DATABASE_URL="$DATABASE_URL" \
  python -m unittest tests.test_s06_ingestion tests.test_s06_storage -v
S06_STORAGE_TEST_DATABASE_URL="$DATABASE_URL" S06_INGESTION_MQTT_TEST=1 \
  python -m unittest tests.test_s06_ingestion.LiveMQTTIngestionTests -v
```

The last command uses the external broker by default. For a local broker, also
set `S06_MQTT_HOST` and `S06_MQTT_PORT`. It verifies the real subscriber rejects
C21 with no raw/SQL rows, persists original readings, suppresses duplicates and
retains deduplication after restart. SQL tests separately cover missing numeric
values, invalid numeric C25 data, SQL raw/processed write failures, unavailable
SQL, concurrent duplicates, supplier metadata and exact fractional values.
These checks support PR 05; they do not claim full control/recovery acceptance.

To run the repository regression suite, install its existing backend, dashboard
test and CI requirements as well, then run `python -m unittest discover -s tests`.
To stop the optional development SQL container while retaining its data, use
`docker stop s06-pr05-postgres` (later `docker start s06-pr05-postgres`).

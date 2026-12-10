# PR 03: S06 storage contracts

Owner: James. Prerequisites: planned PR 01 and PR 02 (merged as #1 and #3).
This additive schema accepts PR 02 string event IDs such as `s06-trace-01`,
run namespaces and timezone-aware reading times. The Lesson 11 UUID telemetry
schema and its existing behavior are preserved.

## Migration

From a host checkout with the declared ingestion dependencies installed, set
`DATABASE_URL` to the intended PostgreSQL database and run:

```sh
python -m ingestion.s06_schema
```

Alternatively, apply `database/s06_003_storage.sql` explicitly inside the
existing SQL service from the repository root:

```sh
docker compose exec -T postgres psql -v ON_ERROR_STOP=1 --single-transaction \
  -U telemetry -d telemetry < database/s06_003_storage.sql
```

Apply to fresh or existing databases without deleting volumes. Repeating the
migration preserves existing rows; the Python runner applies it atomically
and serializes concurrent runners. Compose/startup/image wiring remains with
Ponha. The new tables require this explicit migration at this stage. No fixture
data is seeded, and the existing ingestion does not write S06 events yet.

## Storage and interfaces

| Contract | Fields and semantics |
| --- | --- |
| `s06_raw_events` / `RawEvent` | `(run_id, event_id)` key, device ID, observed and received timestamps, entire accepted JSON payload including supplier source payload and fixture extras |
| `s06_processed_readings` / `ProcessedReading` | Same key and device/observation identity, original numeric or Boolean reading, unit, acceptance status, processing timestamp, optional supplier/source ID/source status |
| `RawEventStore` | Separately committed insert and run/event lookup; no duplicate overwrite |
| `ProcessedReadingStore` | Separately committed insert, run/event lookup and bounded newest-first device/field filtering |
| `typed_fixtures()` | Temporary PR 04 display data for S06-X01–X04 and X20, returning fresh copies with typed original values |

Types and protocols live in `ingestion/s06_data.py`. Protocols declare the
boundary only; they are not working database or HTTP adapters. Reads always
include run ID because fixed fixture event IDs recur across synthetic runs.
The PR 02 registry uses site IDs as device IDs, so device filtering is also site
filtering. Writes are append-only by contract; each insert returns false for
an existing run/event key. The primary keys enforce uniqueness; PR 05 implements
the idempotent adapter behavior and duplicate logging.

Processed `status = accepted` describes telemetry acceptance, never a device's
reported state. If a source supplies `status`, keep it separately in
`source_status` and the unchanged raw payload; absent metadata remains null.
`observed_at` is the source reading time, `received_at` is receipt time and
`processed_at` is SQL processing time. PostgreSQL retains timestamp instants
to microsecond precision; the raw JSON retains the original timestamp text.

SQL enforces field/unit pairs and exactly one finite numeric or Boolean value.
Original values remain 31 deg C, 75 %RH, Boolean motion and 1,200 W. No effect,
command history, arbitration result or synthetic device report is inserted.
Supplier payloads and IDs from both PR 02 adapters round-trip unchanged in raw
storage, with source IDs also available on the processed row.

Raw acceptance must commit before any separate processed transaction. A
processed rollback must leave the accepted raw row present. The foreign key
requires matching raw run/event/device/time before processing; it imposes no
reverse dependency from raw to processed. Live validation, durable store
adapters, MQTT ingestion, deduplication, processing and replay are PR 05 work.
State/history adapters and HTTP 503 are PR 08 work. Control and effects remain
with their assigned owners. These contracts do not claim those gates passed.

## Read-only inspection

Use both the run ID and event ID; substitute the actual values:

```sql
BEGIN READ ONLY;
SELECT event_id, observed_at, received_at, payload
FROM s06_raw_events
WHERE run_id = 'synthetic-run-01' AND event_id = 's06-trace-01';

SELECT event_id, device_id, sensor_field, numeric_value, boolean_value,
       unit, status, supplier, source_id, source_status, observed_at, processed_at
FROM s06_processed_readings
WHERE run_id = 'synthetic-run-01' AND event_id = 's06-trace-01';
COMMIT;
```

## Tests

```sh
python -m unittest tests.test_s06_storage -v
# Set S06_STORAGE_TEST_DATABASE_URL to an isolated disposable PostgreSQL DB
# to include real SQL initialization, upgrade, round-trip and constraint tests.
S06_STORAGE_TEST_DATABASE_URL="$DATABASE_URL" python -m unittest tests.test_s06_storage -v
```

Database tests use random schemas and drop only those schemas. Fixtures describe
the PR 03 portion of C01–C05/C20; they are not acceptance evidence. No evidence
files are added. Temporary display fixtures must be replaced by SQL-backed reads
in PR 06; do not use them as final dashboard data.

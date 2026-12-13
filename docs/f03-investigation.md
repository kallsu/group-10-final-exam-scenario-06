# F-03 invalid numeric investigation (W3, S06-C25 / AC15)

Planned PR 16. Owner: Ponha. This investigation uses the existing PR 12
fixture runner/reset and the PR 05 validation pipeline. The inspected baseline
is merged `main` at `3f03bae8e97d8d4008c67a62c720a6c76c2f4336`, including
planned PR 15. No implementation defect was found; this change records the
investigation and its evidence only.

## Actual result

Both the initial pass and clean rerun passed S06-C25 on 2026-12-13,
06:22:39–06:24:02 UTC (13:22:39–13:24:02 Asia/Bangkok).

| Check, in each pass | Actual result |
| --- | --- |
| Known state | Zero rows for this run/event in SQLite raw journal, SQL raw table, and processed table |
| Injection | Runner published `S06-X25` once to the scoped telemetry topic; broker acknowledged it |
| Independent observation | Separate subscriber captured the same event at QoS 1, `retain=false`, with `value: "invalid"` |
| Validation | Ingestion logged `rejected ... reason=numeric_value_required` |
| Storage | Zero SQLite raw rows, zero `s06_raw_events` rows, and zero `s06_processed_readings` rows for the event |
| Read API | HTTP 200 with `{"readings":[]}` after the trigger and after the clean rerun |
| Service status | Dedicated Mosquitto and PostgreSQL containers remained healthy; no service outage occurred |
| Clean rerun | Scoped reset affected only this synthetic run; rerunning the same fixture and event ID produced the same rejection and zero-row result |

The read path stayed available during both passes, so there was no read-service
outage to recover. The post-trigger and post-rerun event-ID lookups verified the
same safe empty result after service health checks.

After both captures and final zero-row checks, the disposable Compose
containers, network and PostgreSQL volume were removed. The run's temporary raw
journal and observer/runner captures remain under
`/tmp/s06-pr16-f03-evidence` for review.

## Environment and evidence

| Item | Actual value |
| --- | --- |
| Run ID | `f03-20261213-ponha` |
| Namespace | `128-354/s06/f03-20261213-ponha` |
| Event ID | `s06-failure-03` |
| Device / field / invalid value | `SITE-01` / `room_temperature` / string `invalid` |
| Broker | Isolated Compose Mosquitto, image `eclipse-mosquitto:2`, loopback port 11886; not the external broker |
| SQL | Isolated Compose PostgreSQL 18.6, loopback port 25446 |
| Read API | `http://127.0.0.1:18086`, backed by the isolated PostgreSQL instance |
| Raw journal | `/tmp/s06-pr16-f03-evidence/raw.sqlite3` |
| Compose project | `s06-pr16-f03` with its own network and PostgreSQL volume |
| Baseline | `main` at `3f03bae8e97d8d4008c67a62c720a6c76c2f4336` |

The timestamped observations, runner captures, actual counts, API response and
health results are summarized in [the YAML capture](../evidence/f03-investigation.yml).
The local test did not attempt `test.mosquitto.org:1883`; external-broker
verification remains unverified.

## Diagnosis and recovery

`ingestion.s06_validation.validate_message` checks that non-motion telemetry
contains a JSON number before constructing a `RawEvent`. The C25 fixture
contains the string `"invalid"`, so validation raises the fixed reason
`numeric_value_required`. `IngestionPipeline.handle` catches that rejection
before calling either the SQLite raw store or PostgreSQL sink. The reason is
logged without echoing the supplied value or full payload. This matches the
intended C25 contract; no validation or processing code was changed.

After the first pass, the reset tool previewed and cleared only
`f03-20261213-ponha`; all three relevant stores were already empty. The same
fixed fixture ID was then published again from that known state. The independent
observer again saw one QoS 1 event, ingestion logged the same reason, SQL and
SQLite queries remained empty, and the read API again returned HTTP 200 with no
reading. Both services remained healthy throughout.

## Validation

Against the isolated PostgreSQL database:

- `S06_STORAGE_TEST_DATABASE_URL=... python -m unittest tests.test_s06_ingestion -v` — 23 tests ran: 22 passed and one opt-in live-MQTT integration test skipped. The PostgreSQL pipeline case for C25 logged `numeric_value_required` and verified no raw or processed row.
- Live C25 initial pass and clean rerun — both runner checks passed with `storage_check=absent`; separate QoS 1 observers captured each publication.
- Read-only SQLite/PostgreSQL event-ID queries — zero rows after both passes.
- Read API event-ID query — HTTP 200 `{"readings":[]}` after both passes.

No results are claimed for the external broker. The dedicated local broker,
database, raw journal, API and run ID were isolated from the team's stack.

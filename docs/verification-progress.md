# S06 verification progress

These are development observations, not a completed submission evidence record.
The assessed external MQTT trace, assigned investigators, clean reruns, group
roster, individual records and operator stopwatch measurements remain pending.
Do not present local broker or test-double results as external-broker evidence.

## 2026-12-13: local integration

An isolated Compose project (`s06-audit-ponha`) started all nine configured
services. The baseline QoS 1 MQTT-to-SQL-to-dashboard-API probe returned one
matching row for `fc149c04-4ad9-4481-89c3-ba6855975205`. The simulated gateway
probe returned `7ed2b013-5b99-4699-aad8-08a93c7b5a14` through SQL and the API.
These are baseline observations, not S06-C20 results. The disposable Compose
project and its volume were removed after that run.

The opt-in storage, ingestion, state, runner, simulator, device and dashboard SQL
suite passed 106 tests with two optional tests skipped using isolated PostgreSQL
and a local MQTT broker. A separate disposable PostgreSQL stop/restart test
passed: the read API returned a safe 503 during interruption and the same
records were readable after restart. Its dashboard assertion used a FastAPI
TestClient; it was not a phone-browser outage test.

In a test-only control dashboard harness using the local broker and SQL, a group
cooling command produced independently correlated applied reports for SITE-01
and SITE-02, each showing the simulated 29 deg C effect. At a 390 px viewport,
the monitoring page showed seeded `s06-event-01`, SITE-01, 31 deg C and
`Telemetry accepted`. The harness seeds SQL directly; this is a layout and
rendering check, not an MQTT-to-browser trace. Its random schema and test
processes are removed when the harness stops.

## Focused failure-related checks

The following five tests passed against a separate disposable PostgreSQL
container and local broker. They are automated development checks, not a
substitute for the four assigned, fully documented scenario investigations:

```sh
python -m unittest \
  tests.test_s06_ingestion.PostgreSQLPipelineTests.test_c21_rejected_before_any_storage \
  tests.test_s06_ingestion.PostgreSQLPipelineTests.test_concurrent_duplicates_and_sql_idempotency \
  tests.test_s06_ingestion.PostgreSQLPipelineTests.test_processed_sql_failure_retains_raw_and_fresh_event_succeeds \
  tests.test_s06_ingestion.PostgreSQLPipelineTests.test_actual_sql_connection_failure_keeps_raw \
  tests.test_s06_ingestion.LiveMQTTIngestionTests.test_real_subscriber_c21_duplicate_restart_and_original_values -v
```

The first checks that S06-X21, S06-X25 and a missing numeric field are rejected
before storage. The concurrent duplicate test checks one stored result and
11 duplicates across 12 attempts, with one raw and one processed SQL row.
The processed-write failure test imposes a database constraint, observes a
retained raw event and missing processed row, then verifies a fresh ID succeeds.
The connection-failure test points the sink at an unavailable endpoint and
checks the raw journal survives. The live subscriber test uses a local MQTT
broker and checks invalid input and duplicate delivery across restart. None of
these establishes the full external-broker failure evidence or assigns an
investigator.

## External broker

Two independent attempts on 2026-12-13 to run
`S06_LIVE_MQTT=1 python -m unittest tests.test_s06_simulator.LiveBrokerTests -v`
failed: the observer repeatedly disconnected and did not connect to
`test.mosquitto.org:1883` within its 60-second connection deadline. No external
MQTT capture or end-to-end pass is claimed. Retry from a network that permits
that broker before documenting S06-C20 and the required external investigations.

## Evidence still needed

`evidence/cost-benefit.yml` deliberately leaves timings, costs, annual benefit
and payback null. Complete the same-operator stopwatch comparison, actual
hours, cost basis, task frequency and currency before calculating anything.
Create the group-answer and debugging records from actual runs; debugging
requires a real roster member for each investigation. Each student must supply
and verify their own AI-use and reflection records. The project roster is still
a demo placeholder. The validation and submission workflows cannot pass until
all required records and their referenced evidence are present.

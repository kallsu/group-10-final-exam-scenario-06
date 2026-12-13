# F-01 duplicate delivery investigation (W1, S06-C23)

Planned PR 14. Owner: Ryuu (Thu Ya Aung). Storage checks: James. This record traces S06-C23, S06-R23 and S06-X23: publish the same event twice from a known state, then check for one raw record, one SQL row, a recorded duplicate and one effect. It uses the PR 12 runner and scoped reset and keeps to one run ID, as the timeline asks for PR 14 to 17. It changes no code.

## Result

| Gate | Result on 13 Dec 2026 |
| --- | --- |
| Event ID absent before the trigger | 0 rows for the run in the raw journal and in all four S06 tables |
| Same event published twice | 2 copies of `s06-failure-01`, both acknowledged by the broker and seen by two independent subscribers |
| One raw record | 1 row in the raw journal and 1 row in `s06_raw_events` |
| One SQL row | 1 row in `s06_processed_readings` (31 deg C, `accepted`) |
| Duplicate recorded | Ingestion logged `stored` once and `duplicate` once |
| One effect | One tick gave one `cool` command, one `applied` state report and the 29 deg C effect. Finalizing the same tick again published nothing new |
| Recovery and clean rerun | The reset deleted only this run (1 row in each of the 5 places). After a device restart, the rerun gave the same result |

No defect was found, so this PR adds this record only.

## Setup

| Item | Value |
| --- | --- |
| Date | 2026-12-13, 12:18 to 12:19 +07 (05:18 to 05:19 UTC) |
| Code | `main` at `34c6d53` |
| Run ID | `f01640d14306a694ff0` |
| Broker | The project's Compose Mosquitto (`public-broker`, image `eclipse-mosquitto:2`, host port 11883), not `test.mosquitto.org` (see Open points) |
| SQL | Compose `postgres`, PostgreSQL 18.6 |
| In the backend container | Ingestion (`ingestion.s06_main`, raw journal `/tmp/f01-raw.sqlite3`), state subscriber (`ingestion.s06_state_main`), device (`s06_simulator.device`), the controller API and `s06_simulator.reset` |
| On the host (macOS, Python 3.14.6) | `s06_simulator.observe` and `s06_simulator.runner` |
| Control actor | The fictional A1 demo actor from `database/personal_access.sql`, allowlisted for GROUP-01 by the Compose default |

The full terminal log and the observer file were kept outside the repository, because `evidence/` accepts YAML only. The lines below are copied from them.

## Procedure

Run from the repository root with the project virtual environment active and Docker running.

```sh
export S06_RUN_ID="f01$(python -c 'import uuid; print(uuid.uuid4().hex[:16])')"
S06_MQTT_HOST=public-broker S06_MQTT_PORT=1883 docker compose up -d --build --wait postgres public-broker backend
docker compose exec -T backend python -m ingestion.s06_schema
docker compose exec -T backend python -m ingestion.s06_state_schema
docker compose exec -T -d -e S06_RAW_DB=/tmp/f01-raw.sqlite3 backend sh -c 'python -m ingestion.s06_main > /tmp/ingest.log 2>&1'
docker compose exec -T -d backend sh -c 'python -m ingestion.s06_state_main > /tmp/state.log 2>&1'
docker compose exec -T -d backend sh -c 'echo $$ > /tmp/device.pid; exec python -m s06_simulator.device > /tmp/device.log 2>&1'
docker compose exec -T backend grep -H subscribed /tmp/ingest.log /tmp/state.log /tmp/device.log

export S06_MQTT_HOST=127.0.0.1 S06_MQTT_PORT=11883
python -m s06_simulator.observe --output <file outside the repo> --timeout 900 &
```

Continue when all three logs and the observer say `subscribed`. To use `test.mosquitto.org` instead, leave out both `S06_MQTT_HOST`/`S06_MQTT_PORT` settings.

1. **Known state.** Every count must be 0.

   ```sh
   docker compose exec -T -e S06_RAW_DB=/tmp/f01-raw.sqlite3 backend python -m s06_simulator.reset --run-id "$S06_RUN_ID" --dry-run
   ```

2. **Trigger.** Publish S06-X23 twice and capture it independently.

   ```sh
   python -m s06_simulator.runner --case S06-C23 --deliveries 2 --linger 3
   ```

3. **Observations.** Ingestion log, raw journal and SQL rows for the event ID (read-only).

   ```sh
   docker compose exec -T backend grep -E "stored|duplicate|rejected" /tmp/ingest.log
   docker compose exec -T backend python -c "import sqlite3,sys; c=sqlite3.connect('file:/tmp/f01-raw.sqlite3?mode=ro',uri=True); print('raw journal:', c.execute('SELECT run_id,event_id,observed_at,received_at FROM raw_events WHERE run_id=? AND event_id=?',(sys.argv[1],'s06-failure-01')).fetchall())" "$S06_RUN_ID"
   docker compose exec -T postgres psql -U telemetry -d telemetry -c "SELECT event_id, observed_at FROM s06_raw_events WHERE run_id='$S06_RUN_ID' AND event_id='s06-failure-01';"
   docker compose exec -T postgres psql -U telemetry -d telemetry -c "SELECT event_id, sensor_field, numeric_value, unit, status FROM s06_processed_readings WHERE run_id='$S06_RUN_ID' AND event_id='s06-failure-01';"
   ```

4. **Effect.** Open one tick with the stored reading (31 deg C for SITE-01), finalize it twice, then read the command result, the device and state logs, and the SQL rows.

   ```sh
   API=http://127.0.0.1:18000/api/v1/s06/control; AUTH="Authorization: Bearer <demo-credential>"
   curl -s -X POST "$API/groups/GROUP-01/ticks" -H "$AUTH" -H 'Content-Type: application/json' -d '{"tick_id":"f01-tick-1","utc_time":"2026-11-25T12:11:00Z","readings":{"SITE-01":{"room_temperature":31}}}'
   curl -s -X POST "$API/groups/GROUP-01/ticks/f01-tick-1/finalize" -H "$AUTH" -o finalize1.json
   curl -s -X POST "$API/groups/GROUP-01/ticks/f01-tick-1/finalize" -H "$AUTH" -o finalize2.json
   cmp finalize1.json finalize2.json
   curl -s "$API/devices/SITE-01/commands/<command_event_id from finalize1.json>" -H "$AUTH"
   docker compose exec -T backend grep -E " applied | duplicate |reported" /tmp/device.log
   docker compose exec -T backend grep -E "stored|duplicate|rejected" /tmp/state.log
   docker compose exec -T postgres psql -U telemetry -d telemetry -c "SELECT command_event_id, command, device_id FROM s06_commands WHERE run_id='$S06_RUN_ID';"
   docker compose exec -T postgres psql -U telemetry -d telemetry -c "SELECT event_id, command_event_id, status, payload->'effect' AS effect FROM s06_state_reports WHERE run_id='$S06_RUN_ID';"
   ```

5. **Recovery and clean rerun.** Reset only this run, restart the device, then repeat steps 2 to 4 with a new tick ID (`f01-tick-2`) and finish with a count.

   ```sh
   docker compose exec -T -e S06_RAW_DB=/tmp/f01-raw.sqlite3 backend python -m s06_simulator.reset --run-id "$S06_RUN_ID"
   docker compose exec -T backend sh -c 'kill -TERM $(cat /tmp/device.pid)'
   docker compose exec -T -d backend sh -c 'echo $$ > /tmp/device.pid; exec python -m s06_simulator.device > /tmp/device2.log 2>&1'
   # repeat steps 2 to 4 with tick_id f01-tick-2 (device log /tmp/device2.log), then:
   docker compose exec -T -e S06_RAW_DB=/tmp/f01-raw.sqlite3 backend python -m s06_simulator.reset --run-id "$S06_RUN_ID" --dry-run
   ```

Stop the observer and run `docker compose down` at the end. The raw journal is inside the container's `/tmp`, so it goes away when the container is removed.

## Results

### 1. Known state

```text
run_id=f01640d14306a694ff0 dry_run=yes
before raw journal raw_events: 0
before postgres s06_processed_readings: 0
before postgres s06_raw_events: 0
before postgres s06_state_reports: 0
before postgres s06_commands: 0
```

### 2. Trigger

```text
published S06-X23 event_id=s06-failure-01 topic=128-354/s06/f01640d14306a694ff0/telemetry/SITE-01 at=2026-12-13T05:18:38.597Z broker_ack=yes
published S06-X23 event_id=s06-failure-01 topic=128-354/s06/f01640d14306a694ff0/telemetry/SITE-01 at=2026-12-13T05:18:38.598Z broker_ack=yes
observed event_id=s06-failure-01 topic=128-354/s06/f01640d14306a694ff0/telemetry/SITE-01 copies=2 first_at=2026-12-13T05:18:38.636Z
result=pass captured=2 storage_check=skipped
```

The runner's storage check says `skipped` because it ran on the host without `S06_RAW_DB` or `DATABASE_URL`. Step 1 made that check inside the container. The separate observer also recorded both copies (QoS 1, `retain` false, at 05:18:38.597Z and 05:18:38.598Z).

### 3. Observations

Ingestion log:

```text
stored run=f01640d14306a694ff0 event=s06-failure-01
duplicate run=f01640d14306a694ff0 event=s06-failure-01
```

Raw journal (one row; the reading time comes from the fixture and the received time from this run):

```text
raw journal: [('f01640d14306a694ff0', 's06-failure-01', '2026-11-25T12:11:00+00:00', '2026-12-13T05:18:38.595029+00:00')]
```

SQL:

```text
    event_id    |      observed_at
----------------+------------------------
 s06-failure-01 | 2026-11-25 12:11:00+00
(1 row)

    event_id    |   sensor_field   | numeric_value | unit  |  status
----------------+------------------+---------------+-------+----------
 s06-failure-01 | room_temperature |            31 | deg C | accepted
(1 row)
```

### 4. Effect

| Request | Response |
| --- | --- |
| Open tick `f01-tick-1` | HTTP 202, `"status":"collecting"` |
| Finalize | HTTP 202, one candidate for SITE-01: `cool`, `automatic`, `temperature_above_28`, `selected: true`, `dispatch_status: acknowledged`, command ID `f84140c5-01dd-458d-b22e-d59de81ae4a1` |
| Finalize again | HTTP 202, the same bytes as the first response (`cmp` found no difference) |
| Command result | `command_recorded: true`, `report_count: 1`, `report_status: applied`, effect `room_temperature` 29 deg C |

Device log (no `duplicate command ignored` line, because no command arrived twice):

```text
2026-12-13 05:18:45,606 INFO s06.device applied run=f01640d14306a694ff0 device=SITE-01 command_event_id=f84140c5-01dd-458d-b22e-d59de81ae4a1 command='cool' actuator=air_conditioner state=on effect=room_temperature=29 deg C
2026-12-13 05:18:45,607 INFO s06.device reported run=f01640d14306a694ff0 device=SITE-01 event_id=f84140c5-01dd-458d-b22e-d59de81ae4a1-state-SITE-01 command_event_id=f84140c5-01dd-458d-b22e-d59de81ae4a1 status=applied rc=0
```

State subscriber log: `stored run=f01640d14306a694ff0 report=f84140c5-01dd-458d-b22e-d59de81ae4a1-state-SITE-01`

SQL: 1 row in `s06_commands` (`cool`, SITE-01) and 1 row in `s06_state_reports` (`applied`, effect `{"unit": "deg C", "field": "room_temperature", "value": 29}`), both with the same command ID.

### 5. Recovery and clean rerun

```text
run_id=f01640d14306a694ff0 dry_run=no
deleted raw journal raw_events: 1
deleted postgres s06_processed_readings: 1
deleted postgres s06_raw_events: 1
deleted postgres s06_state_reports: 1
deleted postgres s06_commands: 1
after raw journal raw_events: 0
after postgres s06_processed_readings: 0
after postgres s06_raw_events: 0
after postgres s06_state_reports: 0
after postgres s06_commands: 0
```

The first device process logged `stopped` at 05:18:50 and the new one subscribed at 05:18:52. The rerun gave:

- runner: `copies=2`, `result=pass captured=2`
- ingestion: one more `stored` and one more `duplicate` for `s06-failure-01` (the same log file, so it now shows two pairs, one per trigger)
- tick `f01-tick-2`: one `cool` candidate, `dispatch_status: acknowledged`, command ID `f94f3234-7ee5-406f-90fe-cbae41d7ab38`
- device: one `applied` (29 deg C) and one `reported`; state subscriber: one `stored`
- final count: 1 in the raw journal and 1 in each of the four S06 tables

### Independent observer (whole run)

| Topic | Event ID | Messages | QoS |
| --- | --- | --- | --- |
| `telemetry/SITE-01` | `s06-failure-01` | 4 (2 per trigger) | 1 |
| `command/SITE-01` | `f84140c5-01dd-458d-b22e-d59de81ae4a1` | 1 | 1 |
| `state/SITE-01` | `f84140c5-01dd-458d-b22e-d59de81ae4a1-state-SITE-01` | 1 | 1 |
| `command/SITE-01` | `f94f3234-7ee5-406f-90fe-cbae41d7ab38` | 1 | 1 |
| `state/SITE-01` | `f94f3234-7ee5-406f-90fe-cbae41d7ab38-state-SITE-01` | 1 | 1 |

## Diagnosis

- **Why a duplicate can happen.** QoS 1 means at least once. If an acknowledgement is lost, for example when a connection drops, the sender sends the message again, so a subscriber can receive the same event twice. S06-X23 simulates this with the same event ID twice. The broker delivered both copies, so the protection has to be in the application.
- **Where it is stopped.** Ingestion (James, PR 05) writes the raw journal first, with `ON CONFLICT (run_id, event_id) DO NOTHING`. The second copy inserted nothing, so ingestion logged `duplicate` and did not write to SQL again. That is why the raw journal, `s06_raw_events` and `s06_processed_readings` each hold one row. The SQL tables have their own `(run_id, event_id)` guard as well (`duplicate_sql` in the log), which this run did not need.
- **Why the effect happens once.** Telemetry does not send commands in this system. A command comes only from an authorised controller tick (Ponha, PR 09 and PR 10). One tick with the stored reading gave one `cool` command, and finalizing the same tick again returned the cached result without publishing (the observer saw one command per tick). The device (PR 07) applied it once and sent one state report with the 29 deg C effect. The device's duplicate command protection is a further guard, but it was not needed here.
- **Limitation.** The tick readings were typed into the request (31 deg C, the value stored for `s06-failure-01`). The controller does not read the stored reading by itself. So this run shows that the duplicate gave one stored reading, and that one tick with that reading gave one effect. It does not show an automatic link from stored telemetry to a tick.
- **Recovery.** The reset deletes by run ID only, and the device keeps its state in memory, so a reset plus a device restart brings the run back to a known start. The "after" counts of 0 confirmed that before the rerun.

## Entry for `evidence/debugging.yml`

The schema needs all four cases (F-01 to F-04) in one file, so this PR does not create it. This is my F-01 entry for the submission assembly:

```json
{
  "id": "F-01",
  "student_id": "6704864001",
  "trigger": "S06-X23: Publish same event ID twice. From a known state (0 rows for the run in the raw journal and the four S06 tables), python -m s06_simulator.runner --case S06-C23 --deliveries 2 published s06-failure-01 twice with QoS 1 (run f01640d14306a694ff0, 2026-12-13, project Compose Mosquitto).",
  "observed": "Both copies were acknowledged by the broker and captured by the runner and a separate observer. Ingestion logged stored once and duplicate once. The raw journal, s06_raw_events and s06_processed_readings each held one row (31 deg C, accepted). One authorised tick with that reading gave one cool command; finalizing it again returned the same cached response and published nothing. The device logged one applied and sent one state report (29 deg C); SQL held one command and one state report.",
  "diagnosis": "QoS 1 is at-least-once, so the same event can arrive twice. Ingestion inserts into the raw journal with ON CONFLICT (run_id, event_id) DO NOTHING; the second copy inserted nothing, was logged as duplicate and was not written to SQL. Telemetry does not send commands; one controller tick produced one command, so the effect occurred once. Limitation: the tick reading was entered by hand from the stored value. No defect found.",
  "rerun_outcome": "Scoped reset deleted 1 row in each of the 5 places for this run only, then the device was restarted. Rerunning S06-C23 gave copies=2, stored plus duplicate, one row in each table, and a fresh tick (f01-tick-2) gave one cool command, one applied report at 29 deg C and one stored state report.",
  "evidence_refs": [
    "fixtures/scenario-cases.yml",
    "docs/f01-investigation.md"
  ]
}
```

## Open points

1. **Broker.** This run used the project's Compose Mosquitto because `test.mosquitto.org:1883` dropped every connection from my networks on 11 Dec (see PR 07). The scenario asks for `test.mosquitto.org`. TODO: repeat this procedure on `test.mosquitto.org` before the final evidence is assembled.
2. **Dashboard.** I did not check the dashboard view of `s06-failure-01` in this run. TODO if the team wants it in the F-01 evidence.
3. **IDs in the rerun.** The rerun reused the run ID and the fixture's event ID after the scoped reset, as F-01's reset step asks ("rerun the same fixture"). If the team prefers new IDs for reruns, `--fresh` gives both deliveries one new UUID.

## For James to confirm

1. The raw journal and SQL queries in step 3 are the right storage checks for S06-C23.
2. The diagnosis of where the duplicate is stopped matches PR 05.

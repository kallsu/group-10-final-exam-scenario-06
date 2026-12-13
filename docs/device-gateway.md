# Device and gateway (W1)

Planned PR 02, PR 07, PR 12 and PR 14. Owner: Ryuu (Thu Ya Aung). This document is the contract between the device simulator (Ryuu), ingestion (James), the controller (Ponha) and the dashboards (Kai, Kass). Please review it, especially the points in the last section.

PR 02 added the fictional registry, the SUP-A and SUP-B adapters, the S06 MQTT transport, a fixture injection command and an independent observer. PR 07 added the simulated devices: command subscription, the four device effects, separate state reports and duplicate command protection. PR 12 added a repeatable fixture runner with its own independent capture, and a scoped reset that deletes one run's stored data. None of them changes a Lesson 11 starter file, Compose, a Dockerfile or `group.yml`. PR 14 records the F-01 duplicate investigation (S06-C23) in [f01-investigation.md](f01-investigation.md) and changes no code.

## Files

| File | Purpose |
| --- | --- |
| `s06_simulator/registry.py` | Fictional sites, site devices and GROUP-01 |
| `s06_simulator/suppliers.py` | SUP-A and SUP-B formats and the adapters to the typed event |
| `s06_simulator/transport.py` | Broker, run namespace, topics, client IDs, QoS 1 and UTF-8 JSON |
| `s06_simulator/inject.py` | Command that injects a case or fixture as telemetry |
| `s06_simulator/observe.py` | Independent subscriber that records what the broker delivers |
| `s06_simulator/device.py` | Simulated site devices: commands, effects and state reports (PR 07) |
| `s06_simulator/runner.py` | Fixture runner: known-state check, injection and independent capture (PR 12) |
| `s06_simulator/reset.py` | Scoped reset of one run's stored data (PR 12) |
| `tests/test_s06_simulator.py` | PR 02 unit tests and an opt-in live broker test |
| `tests/test_s06_device.py` | PR 07 unit tests and opt-in live broker tests |
| `tests/test_s06_runner.py` | PR 12 unit tests and opt-in SQL and live broker tests |

## Sites, devices and GROUP-01

All names are synthetic. The device IDs are the ones used by `fixtures/scenario-cases.yml`: each site has one simulated device whose ID is the site ID.

| Device ID | Site | Sensor fields (unit) | Actuators |
| --- | --- | --- | --- |
| `SITE-01` | `SITE-01` | `room_temperature` (deg C), `room_humidity` (%RH), `motion_status` (boolean), `electricity_consumption` (W) | `air_conditioner`, `ventilation_fan`, `lighting`, `smart_power_switch` |
| `SITE-02` | `SITE-02` | same four | same four |

`GROUP-01` contains `SITE-01` and `SITE-02` (S06-C06). Use `registry.group_members("GROUP-01")` rather than copying the list.

## Supplier formats and the typed event (S06-C05)

SUP-A and SUP-B are fictional supplier profiles with different message shapes. Both give the same 31 deg C reading for S06-C05.

SUP-A (flat, ISO time):

```json
{"supplier": "SUP-A", "sensor_id": "SUPA-SITE-01-TEMP", "site": "SITE-01",
 "field": "room_temperature", "reading": 31, "uom": "deg C",
 "read_at": "2026-11-25T12:05:00Z"}
```

SUP-B (nested, short codes, Unix seconds):

```json
{"vendor": "SUP-B", "ref": "SUPB-SITE-01-TEMP", "loc": {"site": "SITE-01"},
 "data": {"type": "TEMP", "val": 31, "unit": "C"}, "epoch": 1795608300}
```

SUP-B codes: `TEMP`, `RH`, `PIR`, `PWR` for the four fields, and units `C`, `RH`, `BOOL`, `W`.

Both adapters produce this typed telemetry event, with the same fields in the same order:

```json
{"event_id": "s06-rule-05-sup-a", "run_id": "<run id>", "device_id": "SITE-01",
 "timestamp": "2026-11-25T12:05:00Z", "sensor_field": "room_temperature",
 "value": 31, "unit": "deg C", "supplier": "SUP-A",
 "source_id": "SUPA-SITE-01-TEMP", "source_payload": {"...": "original SUP-A message"}}
```

| Field | Type | Notes |
| --- | --- | --- |
| `event_id` | string | Fixture ID by default, a UUID with `--fresh` |
| `run_id` | string | The active run; matches the topic namespace |
| `device_id` | string | Registry device ID, also the last topic level |
| `timestamp` | string | Reading time, ISO 8601 UTC ending in `Z`, as in the fixtures |
| `sensor_field` | string | One of the four sensor fields |
| `value` | number or boolean | Original reading, never replaced by a simulated effect |
| `unit` | string | `deg C`, `%RH`, `boolean` or `W` |
| `supplier`, `source_id`, `source_payload` | string, string, object | Adapter output only: the supplier, its own sensor ID and a copy of its original message |

Fixture telemetry (for example S06-X01 or S06-X20) already has the first seven fields and is published as written, so some fixtures carry extra fields such as `sensor_type` or `command`. The adapters only change the shape. They do not check the reading value: a missing or non-numeric value is passed on for ingestion to reject (S06-C21, S06-C25).

## MQTT transport

| Item | Value |
| --- | --- |
| Broker | `test.mosquitto.org:1883` (override with `S06_MQTT_HOST` and `S06_MQTT_PORT` for a local test broker) |
| QoS | 1 for publish and subscribe; the injector waits for the broker's acknowledgement |
| Encoding | UTF-8 JSON object with an `event_id` field |
| Run ID | `S06_RUN_ID` or `--run-id`: 1 to 64 letters, digits or hyphens. Use a fresh random value per run |
| Namespace | `128-354/s06/{run_id}` |
| Topics | `.../telemetry/{device_id}`, `.../command/{device_id}`, `.../state/{device_id}` |
| Client IDs | `s06-{run_id}-{role}`. PR 02 uses the roles `injector` and `observer`. Each process needs its own role, because the broker disconnects an older client that reuses a client ID |
| Retries | The public test broker sometimes drops a new connection before the MQTT handshake (logged as `MQTT disconnected: Unspecified error`). The tools retry every 1 to 4 s and give up after 60 s |

## Commands

From the repository root with Python 3.12:

```sh
python -m pip install -r requirements.txt
export S06_RUN_ID="$(python -c 'import uuid; print(uuid.uuid4().hex)')"
```

Terminal 1, the independent observer (stop with Ctrl+C, or use `--count` and `--timeout`):

```sh
python -m s06_simulator.observe --output observer.jsonl
```

Terminal 2, inject cases (same `S06_RUN_ID`):

```sh
python -m s06_simulator.inject --case S06-C20           # s06-trace-01
python -m s06_simulator.inject --case S06-C05           # one event per supplier
python -m s06_simulator.inject --case S06-C05 --fresh   # new UUID event IDs for a rerun
python -m s06_simulator.inject --fixture S06-X21 --dry-run   # print only, no broker
```

The injector prints one `published ... broker_ack=yes` line per event. The observer prints one JSON line per message, for example:

```json
{"observed_at": "2026-12-09T17:47:11.200Z", "topic": "128-354/s06/<run id>/telemetry/SITE-01",
 "qos": 1, "retain": false, "event_id": "s06-trace-01", "payload": {"event_id": "s06-trace-01", "...": "..."}}
```

`observed_at` is the observer's own UTC receive time. `timestamp` inside the payload is the reading time from the fixture. A `WARNING MQTT disconnected: Normal disconnection` line at the end comes from the starter's `MqttConnection` and is expected. Keep observer files outside `evidence/`, which accepts YAML only.

### Injection rules

- `--case` sends every fixture of the case. `--fixture` sends one fixture.
- `event_id` and `device_id` are kept. `run_id` is set to the active run. `--fresh` gives each event a new UUID.
- S06-C05 publishes two events, `s06-rule-05-sup-a` and `s06-rule-05-sup-b`, built from S06-X05 through the two adapters.
- Invalid fixtures are sent unchanged except `run_id`.
- Command fixtures (S06-X22) and stopwatch records (S06-X30, S06-X31) are refused. Commands must go through the authorised control path, so this tool cannot bypass authorisation.
- Recovery fixtures are sent as written. S06-X24 still contains its nested `fresh_payload`; sending that second event is left to the PR 12 runner.

## Commands, effects and state reports (PR 07)

`python -m s06_simulator.device` runs the simulated devices for SITE-01 and SITE-02 in one process, as client `s06-{run_id}-device`. It subscribes with QoS 1 to `128-354/s06/{run_id}/command/+` and answers each command with a separate state report on `128-354/s06/{run_id}/state/{device_id}`. Run one device process per run ID, because the broker disconnects an older client that reuses a client ID.

### Commands and effects

| Command | Actuator | Reported state | Simulated effect | Cases |
| --- | --- | --- | --- | --- |
| `cool` | `air_conditioner` | `on` | `room_temperature` 29 deg C | S06-C01, S06-C22 |
| `stop cooling` | `air_conditioner` | `off` | none | |
| `ventilate` | `ventilation_fan` | `on` | `room_humidity` 70 %RH | S06-C02 |
| `stop ventilation` | `ventilation_fan` | `off` | none | |
| `turn lights on` | `lighting` | `on` | `light_state` on (enum) | S06-C03 |
| `turn lights off` | `lighting` | `off` | `light_state` off (enum) | S06-C08 |
| `switch non-essential load off` | `smart_power_switch` | `off` | `electricity_consumption` 900 W | S06-C04, S06-C07 |
| `switch non-essential load on` | `smart_power_switch` | `on` | none | |

The first command of each pair and its effect come from fixtures S06-X01 to S06-X04. The air conditioner, fan and lighting start off and the non-essential load starts on. An effect sets the fixture's target value and does not depend on the earlier reading. The device never publishes telemetry, so the original readings (31 deg C, 75 %RH, true, 1,200 W) in raw storage and SQL are never replaced by an effect.

### Command message

Topic `128-354/s06/{run_id}/command/{device_id}`, QoS 1, UTF-8 JSON:

```json
{"event_id": "s06-command-01", "run_id": "<run id>", "device_id": "SITE-01",
 "command": "cool", "role": "operator"}
```

`event_id`, `run_id` (the active run), `device_id` (the same as the topic) and `command` (from the table) are required. Extra fields such as `role`, `source` or `group_id` are allowed and ignored by the device. The device does not authorise commands: the application server checks permissions before it publishes one (PR 09). For a group, publish one command per member device. The same `event_id` may be used for every member (S06-C06), because duplicates are tracked per device.

### State report

Topic `128-354/s06/{run_id}/state/{device_id}`, QoS 1, UTF-8 JSON:

```json
{"event_id": "s06-command-01-state-SITE-01", "run_id": "<run id>", "device_id": "SITE-01",
 "command_event_id": "s06-command-01", "command": "cool", "status": "applied", "reason": null,
 "actuator": "air_conditioner", "reported_state": "on",
 "effect": {"field": "room_temperature", "value": 29, "unit": "deg C"},
 "actuators": {"air_conditioner": "on", "ventilation_fan": "off", "lighting": "off",
               "smart_power_switch": "on"},
 "reported_at": "2026-12-11T02:30:00.123456Z"}
```

- `event_id` is the report's own ID, `<command event_id>-state-<device_id>`. `command_event_id` names the command it answers (S06-C22).
- `status` is `applied` or `rejected`. A rejected command has a `reason` (`unknown_command`, `run_mismatch`, `device_mismatch` or `qos_1_required`), null `actuator`, `reported_state` and `effect`, and changes nothing.
- `actuators` gives all four actuator states after the command.
- `reported_at` is the device's UTC time, in the same format as telemetry timestamps.

### Duplicates, unreadable messages and timeouts

- A command `event_id` that the device has already handled is logged as `duplicate command ignored`. It gives no second effect and no second report.
- A message that is not JSON, has no usable `event_id` or arrives on an unknown device topic is logged and gets no report, because it cannot be correlated.
- The report is published straight after the command is applied. The device keeps a persistent MQTT session (`clean_session` false) and retries every 1 to 4 s, so QoS 1 commands sent while the public broker has dropped the connection are delivered when it reconnects. Proposal for the controller: treat a command with no report after 30 s as "no report".
- State is kept in memory. Restarting the device process sets the actuators back to their starting states and forgets handled command IDs. Scoped reset hooks come in PR 12.
- Logs give the run, device, IDs, command and reason, never whole payloads.

### Run it

Use the same `S06_RUN_ID` in every terminal:

```sh
python -m s06_simulator.device      # terminal 1: the devices
python -m s06_simulator.observe     # terminal 2: commands and state reports as JSON lines
```

Commands come from the authorised control path (`docs/controller-09.md`). The live tests publish commands directly.

## Fixture runner and scoped reset (PR 12)

### Run a case from a known state

```sh
python -m s06_simulator.runner --case S06-C20
python -m s06_simulator.runner --case S06-C23 --deliveries 2 --linger 10
python -m s06_simulator.runner --case S06-C24 --follow-up
python -m s06_simulator.runner --case S06-C20 --fresh --output capture.jsonl
```

The runner does four things in order:

1. **Known state.** If `S06_RAW_DB` and/or `DATABASE_URL` are set (the same settings as PR 05), it checks that the event IDs it is about to publish are absent for this run in the raw journal and in `s06_raw_events` and `s06_processed_readings`. If any is already stored, it publishes nothing and exits with status 2. If neither setting is present, it says the storage check was skipped and never claims a known state.
2. **Independent capture.** Its own subscriber, `s06-{run_id}-runner`, listens with QoS 1 to the run's telemetry, command and state topics. This role differs from `observer`, so a separate observer can run at the same time.
3. **Injection.** It publishes the fixtures with the PR 02 injection rules as `s06-{run_id}-injector`, each message `--deliveries` times (1 to 5). Command fixtures are still refused.
4. **Result.** It waits (up to `--timeout`, default 90 s) until the broker has delivered every published copy back to its subscriber, then keeps listening for `--linger` seconds to catch commands and state reports. It prints one `observed ... copies=N` line per event, any other captured messages and `result=pass` or `result=fail`. Exit status 0 means every copy was observed. `--output` appends every captured message as JSON lines.

| Option | Use |
| --- | --- |
| `--case` / `--fixture` | Which case or fixture to run |
| `--fresh` | New UUID event IDs for a rerun without a reset |
| `--deliveries 2` | Publish the same event twice (S06-C23, F-01) |
| `--follow-up` | Publish S06-X24's `fresh_payload` (`s06-failure-02-fresh`) after SQL writes are restored (S06-C24, F-02) |
| `--linger N` | Keep capturing N seconds after the last copy arrives |
| `--output FILE` | Capture file. Keep it outside `evidence/`, which accepts YAML only |

### Reset one run

```sh
python -m s06_simulator.reset --run-id <run> --dry-run   # count only
python -m s06_simulator.reset --run-id <run>             # delete
```

The run ID must be typed with `--run-id`; `S06_RUN_ID` is ignored on purpose, so a reset cannot hit the wrong run by accident. It uses `S06_RAW_DB` (or `--raw-db`) and/or `DATABASE_URL`, and deletes only rows whose `run_id` equals that value:

- raw journal: `raw_events`
- PostgreSQL, in one transaction: `s06_processed_readings`, `s06_raw_events`, `s06_state_reports`, `s06_commands`

It prints the counts before and after, never changes a schema and never prints the database URL. A table or journal that does not exist yet is reported and skipped, and a missing journal file is not created. Deleting is permanent.

The device keeps its state in memory, so restarting `python -m s06_simulator.device` resets it. Controller ticks are also held in memory (`docs/controller-10.md`).

### Reset and rerun

This is the procedure the failure cases ask for ("restore services, clear only this synthetic run, restart from the documented seed and rerun the same fixture"):

1. Restore the service that was interrupted.
2. `python -m s06_simulator.reset --run-id <run>`
3. Restart the device process for the same run ID.
4. `python -m s06_simulator.runner --case <case>`. The known-state check confirms the event IDs are absent before anything is published.

### Run isolation

Every topic is under `128-354/s06/{run_id}` and every stored S06 row is keyed by `run_id`. The runner subscribes only to its own run's topics, and the reset deletes only `WHERE run_id = <run>`. The tests check both: messages published for another run while the runner is capturing are not captured, and resetting one run leaves another run's rows in all five tables untouched.

## Tests

```sh
python -m unittest tests.test_s06_simulator tests.test_s06_device tests.test_s06_runner -v
S06_LIVE_MQTT=1 python -m unittest tests.test_s06_simulator.LiveBrokerTests tests.test_s06_device.LiveDeviceTests tests.test_s06_runner.LiveRunnerTests -v
S06_RESET_TEST_DATABASE_URL="<disposable PostgreSQL URL>" python -m unittest tests.test_s06_runner.SQLResetTests -v
```

The live tests are skipped unless `S06_LIVE_MQTT=1`, and the SQL test unless `S06_RESET_TEST_DATABASE_URL` is set. The SQL test applies the PR 03 and PR 08 migrations, so point it at a disposable database.

- The PR 02 live test starts the observer and injector as separate processes and checks that the observer was granted QoS 1 and captured `s06-trace-01`, `s06-rule-05-sup-a` and `s06-rule-05-sup-b` on the run's telemetry topic with QoS 1.
- The PR 07 live tests start the device and observer processes, send the S06-X22 cooling command twice and one load-off command to both GROUP-01 devices, and check for exactly three state reports with the right correlation and effect, one `duplicate command ignored` log line and QoS 1 throughout. A second test stops the device, sends a command and checks that the restarted device still receives and applies it.
- The PR 12 live test runs `runner --case S06-C23 --deliveries 2` while another run publishes the same event ID, and checks for exactly two captured copies, both on the runner's own run topic at QoS 1.
- The PR 12 SQL test fills two runs in all four S06 tables, resets one, and checks that the other is unchanged.

## For James, Ponha, Kai and Kass to confirm

1. Device IDs `SITE-01` and `SITE-02` as in the fixtures, with GROUP-01 holding both.
2. The typed event fields above, with ISO 8601 UTC timestamps as in the fixtures. PR 03 confirmed that S06 storage accepts the fixture IDs such as `s06-trace-01`.
3. Run settings `S06_RUN_ID`, `S06_MQTT_HOST` and `S06_MQTT_PORT`.
4. The tools run from the host with Python. Adding `s06_simulator` to `group.yml` sources, to the simulator image or to Compose is Ponha's decision.
5. The command names and effects in the PR 07 table (Ponha's rules and arbitration publish these names).
6. The state report fields (James for state ingestion in PR 08; Kai and Kass for the views).
7. The proposed 30 s report timeout (Ponha).
8. The scoped reset deletes rows from the PR 03 and PR 08 tables by `run_id` only, with no schema change (James).

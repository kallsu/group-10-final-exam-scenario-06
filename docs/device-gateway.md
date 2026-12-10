# Device and gateway (W1)

Planned PR 02. Owner: Ryuu (Thu Ya Aung). This document is the proposed contract between the device simulator (Ryuu), ingestion (James) and the controller (Ponha). Please review it, especially the points in the last section.

PR 02 adds the fictional registry, the SUP-A and SUP-B adapters, the S06 MQTT transport, a fixture injection command and an independent observer. It does not change any Lesson 11 starter file, Compose, the Dockerfile or `group.yml`. Later W1 work:

- PR 07: command subscription, the four device effects, separate state reports and duplicate command protection.
- PR 12: repeatable fixture runner, scoped resets and observation tooling.
- PR 14: F-01 duplicate investigation (S06-C23).

## Files

| File | Purpose |
| --- | --- |
| `s06_simulator/registry.py` | Fictional sites, site devices and GROUP-01 |
| `s06_simulator/suppliers.py` | SUP-A and SUP-B formats and the adapters to the typed event |
| `s06_simulator/transport.py` | Broker, run namespace, topics, client IDs, QoS 1 and UTF-8 JSON |
| `s06_simulator/inject.py` | Command that injects a case or fixture as telemetry |
| `s06_simulator/observe.py` | Independent subscriber that records what the broker delivers |
| `tests/test_s06_simulator.py` | Unit tests and an opt-in live broker test |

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

## Tests

```sh
python -m unittest tests.test_s06_simulator -v
S06_LIVE_MQTT=1 python -m unittest tests.test_s06_simulator.LiveBrokerTests -v
```

The live test is skipped unless `S06_LIVE_MQTT=1`. It starts the observer and injector as separate processes and checks that the observer was granted QoS 1 and captured `s06-trace-01`, `s06-rule-05-sup-a` and `s06-rule-05-sup-b` on the run's telemetry topic with QoS 1.

## For James and Ponha to confirm

1. Device IDs `SITE-01` and `SITE-02` as in the fixtures, with GROUP-01 holding both.
2. The typed event fields above, with ISO 8601 UTC timestamps as in the fixtures. The Lesson 11 ingestion expects UUID event IDs and Unix timestamps, so S06 ingestion needs to accept the fixture IDs such as `s06-trace-01`.
3. Run settings `S06_RUN_ID`, `S06_MQTT_HOST` and `S06_MQTT_PORT`.
4. The tools run from the host with Python. Adding `s06_simulator` to `group.yml` sources, or to the simulator image, is Ponha's decision.

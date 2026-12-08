# S06 ? MacroController

Scenario ID: S06

A facilities officer looks after devices at several sites. Readings arrive in different supplier formats, but the officer needs one view and a way to confirm that every device in a group responded. A manual command can arrive at the same moment as an automatic shut-off.

Extend a Lesson 11 starter with synthetic supplier adapters, groups spanning sites and rules for schedules, motion and power. Simulate cooling, ventilation, lights and switching of non-essential loads. Resolve conflicting commands deterministically. In `evidence/group-answer.yml`, explain what your chosen starter does with the same input and demonstrate what you added.

Use the seven US codes in the [group-answer record](template/group-answer.schema.yml), and cite the scenario case, requirement and fixture IDs in the [synthetic case matrix](fixtures/scenario-cases.yml).

## User stories and acceptance criteria

Use the [test cases and fixtures](fixtures/scenario-cases.yml) to run the examples from a known state. Record case and event IDs, run namespace, expected and actual results and the relevant raw record, SQL row, dashboard view and logs. Use fresh event IDs except where the case calls for reusing one. Marks apply to the required behaviours.

## US-01 — Read current conditions from a phone

As a multi-site facilities officer, I want to see the latest readings on my phone so that I can decide where to act first.

Trace `S06-C20` ? `S06-R20` ? `S06-X20`.

```gherkin
Scenario: AC-01 S06-C20
  Given a clean SQL store and a room temperature reading of 31 °C
  When I publish the fixture through the external MQTT broker and observe it on a separate subscriber
  Then one raw record and one processed SQL row match `s06-trace-01`. The phone browser shows the same source event ID, value and unit and any status in the fixture.
```

## US-02 — Read and control devices across sites

As a multi-site facilities officer, I want readings from different suppliers in one format and a report from each device in a group so that I can supervise several sites together.

Trace `S06-C05` ? `S06-R05` ? `S06-X05`.

```gherkin
Scenario: AC-02 S06-C05
  Given SUP-A and SUP-B both provide a 31 °C reading
  When the adapters process the two supplier formats
  Then they produce the same typed event format.
```
Trace `S06-C06` ? `S06-R06` ? `S06-X06`.

```gherkin
Scenario: AC-03 S06-C06
  Given GROUP-01 contains devices at SITE-01 and SITE-02
  When I send a group command
  Then the system reports each device’s state.
```

## US-03 — Respond to room conditions and energy use

As a multi-site facilities officer, I want to adjust comfort, lighting and power based on site readings so that rooms are usable and equipment runs when needed.

Trace `S06-C01` ? `S06-R01` ? `S06-X01`.

```gherkin
Scenario: AC-04 S06-C01
  Given SITE-01 reaches 31 °C, above 28 °C
  When I request cooling
  Then the air conditioner reports on and temperature falls to 29 °C. SQL and the browser show the original 31 °C with its event ID.
```
Trace `S06-C02` ? `S06-R02` ? `S06-X02`.

```gherkin
Scenario: AC-05 S06-C02
  Given humidity reaches 75% relative humidity, above 70%
  When I request ventilation
  Then the fan reports on and humidity falls to 70%. SQL and the browser show the original 75% with its event ID.
```
Trace `S06-C03` ? `S06-R03` ? `S06-X03`.

```gherkin
Scenario: AC-06 S06-C03
  Given the motion reading is true
  When I send the lights-on command
  Then the lighting reports on and turns on. SQL and the browser show the original Boolean reading with its event ID.
```
Trace `S06-C04` ? `S06-R04` ? `S06-X04`.

```gherkin
Scenario: AC-07 S06-C04
  Given consumption reaches 1,200 W, above 1,000 W
  When I send the non-essential load off command
  Then the switch reports off and consumption falls to 900 W. SQL and the browser show the original 1,200 W with its event ID.
```
Trace `S06-C07` ? `S06-R07` ? `S06-X07`.

```gherkin
Scenario: AC-08 S06-C07
  Given it is 18:00 UTC, outside the 09:00–17:00 UTC schedule
  When the schedule rule runs
  Then the non-essential load turns off.
```
Trace `S06-C08` ? `S06-R08` ? `S06-X08`.

```gherkin
Scenario: AC-09 S06-C08
  Given there has been no motion for 59 seconds
  When the vacancy reaches 60 seconds
  Then the lights turn off. They remain on at 59 seconds.
```

## US-04 — Resolve conflicting group commands

As a multi-site facilities officer, I want to see which command took effect and why so that I can account for the final group state.

Trace `S06-C09` ? `S06-R09` ? `S06-X09`.

```gherkin
Scenario: AC-10 S06-C09
  Given an automatic off and a manual on arrive for GROUP-01 in the same tick
  When the controller resolves the conflict
  Then the safety off command wins and the system records both commands and the selected result.
```

For the rule cases, compare the raw record, reported state, SQL and browser results as applicable. Check that SQL and the browser agree on the source event ID and status. Reset before checking the adjacent condition or boundary.

## US-05 — Confirm the result of a remote command

As a multi-site facilities officer, I want a state report from the device so that I can verify the effect of an accepted command.

Trace `S06-C22` ? `S06-R22` ? `S06-X22`.

```gherkin
Scenario: AC-11 S06-C22
  Given an authorised operator and the simulated device in the fixture
  When I send the cooling command for SITE-01 over MQTT
  Then the air conditioner reports on and temperature falls to 29 °C. The separate state report identifies the command it answers.
```

## US-06 — Trace a reading and verify recovery

As a system operator, I want to find where a reading failed so that I can explain what happened and check that service has recovered.

Trace `S06-C21` ? `S06-R21` ? `S06-X21`.

```gherkin
Scenario: AC-12 S06-C21
  Given a reading with a missing required numeric value
  When I publish the malformed fixture
  Then validation rejects it and neither raw storage nor SQL contains the event ID.
```
### F-01 ? Reliability investigation

Trace `S06-C23` ? `S06-R23` ? `S06-X23`.

```gherkin
Scenario: AC-13 S06-C23
  Given an event ID absent from raw storage and SQL
  When I publish the same event twice
  Then there is one raw record and one SQL row. The duplicate is recorded and the effect occurs only once.
```
### F-02 ? Reliability investigation

Trace `S06-C24` ? `S06-R24` ? `S06-X24`.

```gherkin
Scenario: AC-14 S06-C24
  Given a clean run with the failed and follow-up IDs absent from storage
  When I force a SQL write failure for the first event
  Then the accepted raw record remains and its SQL row is absent. After restoring writes, query the failed ID again. Record it as missed unless a documented retry or replay recovers it. Publish a fresh event and verify that it produces one raw record and one SQL row.
```
### F-03 ? Reliability investigation

Trace `S06-C25` ? `S06-R25` ? `S06-X25`.

```gherkin
Scenario: AC-15 S06-C25
  Given a clean run
  When I publish the invalid numeric field
  Then validation records the rejection reason and neither raw storage nor SQL contains the event ID.
```
### F-04 ? Reliability investigation

Trace `S06-C26` ? `S06-R26` ? `S06-X26`.

```gherkin
Scenario: AC-16 S06-C26
  Given a stored reading
  When I interrupt SQL reads
  Then the API returns a safe HTTP 503 and the browser shows a retrieval error. After restoring reads, the same event is readable.
```

Assign the four investigations to different workstreams. Record the trigger, observations, diagnosis, recovery and clean rerun in a GitHub issue or pull request. Capture the relevant MQTT observation, event-ID queries, service status and safe API response. For the failed write, include the write error, restore action, both event IDs and any replay command. Restore services and reset only the synthetic run using the documented seed.

## US-07 — Measure the time saved on a routine check

As a team lead, I want to compare the manual task with the prototype so that I can judge whether the change saves staff time.

Trace `S06-C30` ? `S06-R30` ? `S06-X30`.

```gherkin
Scenario: AC-17 S06-C30
  Given GROUP-01 receives automatic off and manual on in the same tick
  When the same operator performs the manual lookup and the prototype lookup under identical conditions
  Then both runs identify safety off as the winning command and off as the final reported state. Time each run from task presentation to the correct answer using the same stopwatch procedure. Record both times in seconds and the prototype time minus the baseline time, even if the prototype is slower.
```

Record the observed results for `S06-R30`, evidence references and each cost input’s source and type in `evidence/cost-benefit.yml`. Record the group’s actual development hours and cite a supplier quote if you deploy paid hardware or hosting. Use YAML `null` for timings and their difference until measured. Leave unsupported annual net savings and payback as `null` and explain which frequency or cost inputs are missing.

## What to document and demonstrate

Trace a synthetic reading through an external MQTT broker, validation, raw storage and processing into Docker-managed SQL, then to the SQL-backed dashboard at a 390 px phone viewport. Demonstrate authorised and denied control. Follow the command, the separately reported state and the simulated effect.

Connect to `test.mosquitto.org:1883` using QoS 1 and UTF-8 JSON with an `event_id` field. Use the namespace `128-354/s06/{run_id}` and client IDs `s06-{run_id}-{role}`. The topic suffixes are `/telemetry/{device_id}`, `/command/{device_id}` and `/state/{device_id}`. Use a separate subscriber to capture topic, timestamp, payload and event ID.

In your project `README.md`, document the simulator CLI command or local HTTP POST for injecting a case and fixture with its device and event IDs. Give read-only queries for the raw payload and timestamp and the processed SQL value, unit, status and timestamp. Identify how to find the same event in the browser and document the command payload, state payload, reset procedure and timeouts. Follow the [student guide](STUDENT-GUIDE.md) for startup, ZIP, Canvas and the controlled session. The [rubric](RUBRIC.md) describes the marks.

Use fictional supplier profiles, sites and devices. Keep real supplier APIs, credentials and personal data out of the prototype and retain only the command history needed to explain the result. Keep credentials out of files, MQTT payloads and logs. In `evidence/group-answer.yml`, explain data collection, access, retention, deletion, command permissions and PDPA rights. Use safe errors and run-scoped logs. Attribute and verify material WebChat use in your individual `evidence/ai-use/<student-id>.yml`.

## Six workstreams

Each student links their substantive issues, pull requests, commits, reviews or reruns and explains their work in the individual viva.

| Workstream | Handoff | Verification |
| --- | --- | --- |
| W1 · Device and gateway | Reusable simulator publishes typed readings and reports the state of addressed devices. | S06-C01, S06-C23 (F-01 lead) |
| W2 · Ingestion and raw storage | External MQTT subscriber validates readings and stores accepted events under their original IDs. | S06-C02, S06-C24 (F-02 lead) |
| W3 · Processing and SQL | Rules turn accepted raw events into typed results in Docker-managed SQL. | S06-C03, S06-C25 (F-03 lead) |
| W4 · Dashboard and control | The phone-responsive Python dashboard reads SQL and shows permissions, reported state and effect. | S06-C04, S06-C26 (F-04 lead) |
| W5 · Failure and recovery | A runbook makes the four investigations and scoped resets repeatable. | S06-C20, S06-C30 |
| W6 · Reproducibility and cost | Two clean runs, responsible data and AI evidence, the cost comparison and the submitted ZIP. | S06-C20, S06-C30 |


## Test cases and fixtures

The [synthetic case matrix](fixtures/scenario-cases.yml) lists each published requirement, fixture, workstream and expected result. Record your own observed results.

# Environmental rules and tick arbitration (PR 10)

PR 10 adds a deterministic automation tick to the authorized S06 controller. It evaluates typed sensor values for the requested group, applies UTC schedule and vacancy rules, records every candidate, selects one action per actuator and dispatches only the selected actions. Authorization and command history use the PR 09 control boundary.

## Rules

| Input | Rule | Command |
| --- | --- | --- |
| Temperature | Above 28 deg C | `cool` |
| Humidity | Above 70 %RH | `ventilate` |
| Motion | Boolean `true` | `turn lights on` |
| Electricity | Above 1,000 W | `switch non-essential load off` |
| UTC time | Before 09:00 or at/after 17:00 | `switch non-essential load off` |
| Vacancy duration | 60 seconds or more | `turn lights off` |

The 59 second vacancy case creates no vacancy command. At 60 seconds the safety OFF action is selected. The schedule uses UTC and turns the non-essential load off at 17:00.

## API

`POST /api/v1/s06/control/groups/{group_id}/ticks` requires a valid bearer identity on the server-side group allowlist. The request contains `tick_id`, an ISO-8601 timezone-aware `utc_time`, a `readings` object keyed by registered device ID, and optional `vacancy_seconds` and `manual_command`. Each readings object may contain only registered typed sensor fields. Caller-supplied actor or permission fields are rejected.

Example:

```json
{
  "tick_id": "tick-09",
  "utc_time": "2026-12-12T12:00:00Z",
  "readings": {"SITE-01": {"electricity_consumption": 1200}},
  "manual_command": "switch non-essential load on"
}
```

This POST opens a tick or adds candidates to the same open tick; its 202 response has `status: collecting` and does not publish. All submissions for a tick must use the same timestamp and authenticated owner. Add all readings and manual candidates before closing the tick with:

`POST /api/v1/s06/control/groups/{group_id}/ticks/{tick_id}/finalize`

Finalization closes collection, resolves the complete candidate set, persists history, and publishes winners once. Its response lists each device's candidate command IDs, candidate sources and reasons, selected command, and dispatch acknowledgement when selected. Every candidate is recorded before publishing; losing candidates remain in command history with the winning command and tick ID in arbitration metadata. Only the winner is sent to MQTT. When a safety OFF and manual ON target the same actuator in one tick, OFF wins regardless of input order. A manual command wins over a non-safety automatic command for the same actuator. Independent actuators are resolved separately.

Read the result through the existing device or group command result routes using the candidate command IDs. Those routes include the arbitration metadata alongside any actual device report; a selected command without a report remains `awaiting_report`.

The tick API is an authenticated orchestration boundary for the normalized readings and elapsed vacancy duration supplied to that tick. The service does not rewrite original telemetry or fabricate device reports. It rejects malformed numbers, Boolean/numeric type confusion, unknown sensors, unknown devices, and naive timestamps before recording or dispatch.

Manual device and group command routes require exactly `command` and `tick_id`; they queue candidates in an existing open tick rather than publishing immediately. Command-only requests return 409. A device or group manual request also evaluates the tick's schedule for every target, including targets absent from earlier readings. The tick owner must finalize after all intended submissions have arrived. Late candidates and changed timestamps return 409; another actor cannot append or finalize the owner's tick. Repeated successful finalization returns the cached result without publishing again. Duplicate candidates are recorded once per device/command/source/reason. The same command/source/reason shares its command ID across group members, preserving group report correlation.

Collection and finalization are serialized in one controller process. Run one API worker for a run, and use a fresh `S06_RUN_ID` after restarting it: open ticks and finalized-response caches are held in memory and do not survive restart. This is a caller-coordinated tick boundary, not a timed collection window. If persistence fails during finalization, no command is published; that tick remains closed so retries cannot partially replay it. Inspect history and start a new tick after resolving the failure. An unconfirmed publish also remains closed; inspect actual device reports rather than replaying it.

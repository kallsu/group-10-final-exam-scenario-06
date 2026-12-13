# Explicit operator recovery after an offline device

The team lead approved this recovery policy for PR 18: reconnect the device,
inspect reports and current inputs, then explicitly authorize a **fresh tick**.
Keep the original command unconfirmed unless its actual correlated report arrives.
This uses the existing controller interface and does not add automatic replay,
retained commands, a new endpoint or an authorization bypass.

## What failed, and what recovery means

The original offline-session test failed again on `test.mosquitto.org:1883`.
Separate MQTT 3.1.1 and MQTT 5 probes received subscription grants and publication
acknowledgements, then `session_present=true` on reconnect, but no queued messages
within 15 seconds. Both exact and wildcard subscriptions were checked without
resubscribing on reconnect. These observations do not establish the broker's
internal cause or guarantee that a delayed message will never arrive.

The public broker's [published configuration](https://test.mosquitto.org/config/)
permits queued messages; its [service notice](https://test.mosquitto.org/) also
warns that experimental features may be unavailable. Neither statement substitutes
for the retained live observations. We cannot repair that remote broker here.

The approved resolution is **operator recovery of the intended operation**, not
proof of automatic delivery of the old command. PUBACK means broker acceptance,
not a confirmed device effect. The old SQL history keeps `awaiting_report`; the
investigation calls its device outcome unconfirmed. No record is rewritten as
applied, missed forever or recovered without an actual report.

## Procedure

1. Restore the device and wait for its QoS 1 command subscription. Keep the state
   subscriber and independent observer running in the same run namespace.
2. Query the original command through the existing authorized result endpoint:
   `GET /api/v1/s06/control/devices/SITE-01/commands/<original-command-id>`.
   Also inspect the device's current state and command history. If a correlated
   report has arrived, assess that result instead of assuming the command was lost.
3. If the report remains absent, retain the original ID as unconfirmed. Recheck
   current conditions and whether the requested action is still appropriate.
   Do not blindly resend a historical action. Delayed delivery is still possible;
   this procedure is not a guarantee against broker-delayed stale commands.
4. If recovery remains appropriate, use a **new tick ID** and current inputs:

   ```text
   POST /api/v1/s06/control/groups/GROUP-01/ticks
     {"tick_id":"<fresh-id>","utc_time":"<current-UTC>","readings":{"SITE-01":{<current readings>}}}
   POST /api/v1/s06/control/devices/SITE-01/commands
     {"tick_id":"<fresh-id>","command":"<currently appropriate command>"}
   POST /api/v1/s06/control/groups/GROUP-01/ticks/<fresh-id>/finalize
   ```

   All calls require the existing authorized identity. Include current safety
   inputs and allow normal arbitration to choose the winner. Never publish a
   replacement command directly to MQTT or reuse a closed tick to request replay.
5. Record the new command ID separately. Wait for its actual correlated state
   report and verify the reported state/effect, not merely the HTTP response or
   MQTT acknowledgement. Keep inspecting late reports for the original ID.

## Live verification

The opt-in [operator recovery test](../tests/test_pr18_operator_recovery.py) uses
the real controller service/routes, external MQTT, separate device/state-subscriber
processes, independent observation and PostgreSQL in an isolated schema. Identity
resolution uses the existing authorized/denied **test fixture**, as in the control
browser harness; this is not a new production authentication test or human C30 run.
Synthetic operator inputs and midday tick time are explicit test data, not measured
live sensor inputs or stopwatch values.

The initial pass and fresh-namespace repeat are retained in
[capture 01](../evidence/pr18/operator-recovery-01.yml) and
[capture 02](../evidence/pr18/operator-recovery-02.yml). Both verify:

- Offline command persisted, PUBACK received, but no device report after reconnect.
- A denied recovery attempt returns 403.
- Fresh authorized tick creates a different command ID, one actual applied report
  and a persisted ventilation effect of 70 %RH.
- Original history remains unconfirmed; new history is correlated and applied.
- Re-finalizing either closed tick republishes nothing. Independent observation
  sees exactly the original and fresh commands and one new state report, QoS 1,
  retain false.
- Owned child processes stop and the isolated test schema is removed.

[Diagnostics](../evidence/pr18/operator-recovery-diagnostics.yml) retain the
original failure and both protocol probes. They are not relabeled as passes.

To repeat on disposable loopback PostgreSQL in a Linux runtime with the repository
and existing dependencies installed:

```sh
S06_OPERATOR_RECOVERY_DATABASE_URL="$S06_DIRECT_URL" \
S06_OPERATOR_RECOVERY_OUTPUT=/tmp/operator-recovery-new.yml \
S06_MQTT_HOST=test.mosquitto.org S06_MQTT_PORT=1883 \
python -m unittest tests.test_pr18_operator_recovery -v
```

Use a fresh output path. The test creates/removes only its random schema. If the
broker delivers the old queued command, the test fails its unconfirmed-command
precondition: inspect that capture instead of forcing the expected failure.

This closes the selected operator-recovery work, not the unsupported promise of
automatic offline queue delivery. The original broker-dependent regression remains
a documented failure. C30 and final strict validation remain separate gates.
Development hours, sourced costs, owner reviews and individual records are deferred
by the team lead; their absence is not a completed-submission claim.

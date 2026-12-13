# PR 18 observed verification and remaining gates

Implementation baseline: merged `main` at `b733c6a`. The five planned
prerequisites were checked using GitHub merged flags and local ancestor checks
before this branch was created. `evidence/pr18/prerequisites.yml` retains the
planned/actual PR mapping. All current PR 18 captures are development-tree
observations; they are not generated records for an approved merge SHA.

## Actual checks

On 13 December 2026 the external broker accepted a subscription probe, and Ryuu's
runner published/independently observed `s06-trace-01` at QoS 1, retain false, in
fresh namespace `128-354/s06/pr18-trace-00cd35399e5a448e9ed31b170a9f56b8`.
The transport capture explicitly says its storage check was skipped. It is not
proof of C20's complete raw/SQL/browser gate.

The evidence runner executed the owners' native suites against a dedicated
PostgreSQL instance with SQL opt-ins and live MQTT enabled:

| Capture | Broker | Actual result |
| --- | --- | --- |
| `evidence/pr18/regression-01.yml` | `test.mosquitto.org:1883` | 190 tests: 187 passed, 1 failed, 2 skipped |
| `evidence/pr18/regression-02.yml` | Dedicated local Mosquitto | 190 tests: 188 passed, 2 skipped |

The two skipped native checks were the opt-in container stop/start SQL restoration
test and the existing Edge/SQL integration check inside the Linux test container.
The real owner SQL proxy tests, ingestion/state SQL tests and live MQTT checks
were enabled. These are two **regression** captures with isolated owner test
schemas/journals, not two complete scenario acceptance runs.

The public-broker failure is Ryuu's existing
`test_command_sent_while_device_is_offline_arrives_after_restart`: after restart
the device subscribed but its captured log contained no applied command before
the test deadline. The same test passed on the isolated local broker. This is an
observed environment-dependent failure, not a proven diagnosis or a defect fix.
The failed capture is retained. Device/transport/session changes remain with the
owner and are not implemented in PR 18.

`evidence/pr18/browser-01.yml` and `browser-02.yml` record successful public-broker
control browser checks from two fresh harness namespaces:

- `pr11-c2bced00c6b94c66af0e2ddfedab5f2e`
- `pr11-a675b4c36eb044abbbfde646588d5321`

The existing test harness chooses these `pr11-*` names; their capture date and
PR 18 phase are retained rather than relabeling native output. Each harness
created/removed its own random SQL schema and used the actual device process,
state subscriber, SQL command/history adapters and controller decision service.
Identity resolution is the test-only fixture documented in PR 11; this does not
claim a new production authentication test.

Both browser phases passed C06 group reporting, C22 correlation, C09 candidate/
safety-OFF display, 900 W effect, retained original readings, permission-denial
feedback and layout at **390 px and 1440 px**. Each also passed the 390 px
identity-change race regressions. History-error interception and report
withholding are explicit simulated browser-boundary checks, not F-04 evidence.

The new evidence-runner regression tests verify inventory completeness, owner
command/stopwatch refusal, fresh-output preflight, native suite delegation,
truthful skips/failures/timeouts, redaction, null/positive/negative timing
differences, bounded YAML and a blocking release audit. Final captures include
the current runner/test/matrix SHA-256 values for the development tree.

## Final acceptance remains blocked

No measured C30 timings, operator details, roster, development hours or cost
inputs were supplied. Those fields are unfilled; timing/difference and unsupported
projections remain null. No personal reflection or AI-use record is authored for
another member. F-03's missing student ID is not inferred.

The seven-story group answer is structurally valid, but the partial cost/debugging
records cannot pass the supplied schema as they stand. The supplied validator
and ZIP inclusion policy remain unchanged. Supporting capture/PNG/CJS references
are currently excluded by that ZIP policy, which the audit reports explicitly.
The public offline-session regression also remains unresolved. All 17 cases and
two complete clean external-broker acceptance runs have **not** been certified.

See `evidence/pr18/readiness-final.yml` and the checklist in
`docs/pr18-reproducibility.md`. No release ZIP, generated merge evidence,
commit/push or PR creation is implied by these working-tree verification records.

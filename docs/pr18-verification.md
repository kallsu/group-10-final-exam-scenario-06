# PR 18 observed verification and remaining gates

Current technical status: two fresh complete 17-case runs and clean-environment
checks now pass. See [the verification continuation](submission-verification.md).
Earlier pending-run statements below are historical; final release validation,
individual records and owner reviews remain pending.

Current cost update: [the development cost calculation](development-cost-estimate.md) records
22,500 THB using team-confirmed actual hours and a researched salary basis. Annual operating
costs remain unknown. Earlier statements about deferred costs describe the prior
state; owner reviews and individual records remain deferred.

## Current C30 measurements after merge

PR #24 was merged as `15faa1d`. Kai subsequently completed two paired human C30
sessions using that unchanged revision. Both pass individual capture verification;
the prototype-minus-baseline differences are +9.261899999991073 s and
+8.24479999999702 s. See [the measured results and conditions](c30-measurements.md)
and `evidence/pr18/readiness-c30.yml` for current status. Hours/costs, owner reviews
and individual records remain deferred. Earlier continuation sections below retain
their historical status at capture time, including the then-unmeasured C30 and
then-draft PR; they are not the current readiness summary.

## Subsequent approved operator-recovery policy

The team lead selected explicit operator recovery instead of relying on automatic
offline broker delivery. See [the procedure and live verification](pr18-operator-recovery.md).
The original failed captures below remain historical facts; the new verification
keeps the original command unconfirmed and proves a fresh authorized tick produces
an actual correlated report. No automatic replay or production interface change
was introduced. Group 10 and all five student IDs are now confirmed in `group.yml`;
the assembled F-03 record contains Ponha's confirmed ID. Hours, costs, owner reviews
and individual records are deferred, not claimed complete.

Implementation baseline: merged `main` at `b733c6a`. The five planned
prerequisites were checked using GitHub merged flags and local ancestor checks
before this branch was created. `evidence/pr18/prerequisites.yml` retains the
planned/actual PR mapping. All current PR 18 captures are development-tree
observations; they are not generated records for an approved merge SHA.

## Earlier checks (historical captures)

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
records cannot pass the supplied schema as they stand. At the time of those earlier captures, supporting capture/PNG/CJS references
were excluded. The approved continuation below resolves that packaging gap and
adds draft-only validation; default release validation stays strict.
The public offline-session regression also remains unresolved. All 17 cases and
two complete clean external-broker acceptance runs have **not** been certified.

See `evidence/pr18/readiness-final.yml` and the checklist in
`docs/pr18-reproducibility.md`. No release ZIP, generated merge evidence,
commit/push or PR creation is implied by these working-tree verification records.

## Continuation on 13 December 2026

Corrected external-broker batches `acceptance-02` and `acceptance-03` used separate
disposable databases (`pr18_run2` and `pr18_run3`), fresh empty namespace state per
case and 34 distinct case namespaces. Both independently verified C01-C09 and
C20-C26: **16 passed, 1 blocked, 0 failed** per batch. Actual original readings,
raw/processed SQL, independent QoS-1 non-retained MQTT packets, correlated device
reports, browser history and 390 px PNGs are retained. This continuation uses the
real personal-access repository/service with public teaching identities; it is
separate from the earlier test-only browser identity fixture.

C08 includes both 59/60 boundaries, C09 both arrival orders, C23 one duplicate
storage/effect, C24 missed original SQL plus fresh recovery, and C26 safe 503 plus
same-event browser recovery. The verifier cross-checks selected command packets,
SQL report IDs/state/effects, fixture readings and screenshot references/width.
See `evidence/pr18/acceptance-02-verification-final.yml`,
`evidence/pr18/acceptance-03-verification-final.yml` and
`evidence/pr18/live-continuation-summary.yml`.

The preliminary `acceptance-01` captures are retained. A coordinator single-device
request incorrectly targeted GROUP-01, discovered at C23; this coordinator routing
was corrected and regression-tested without changing owner implementations. That
batch is not counted as clean. C30 prepared the real conflict/report dataset in
both corrected batches, but received no paired stopwatch readings. The user
requested nulls. **Neither batch is a complete 17-case clean acceptance run.**

The unchanged offline-device recovery test failed again on the public broker.
A separate protocol diagnostic restored the persistent session and received QoS-1
grants, but received no queued message within 15 seconds. These observations do
not establish the cause. Both captures are preserved in
`evidence/pr18/external-recovery-03.yml` and
`evidence/pr18/external-session-diagnostic.yml`. Ryuu was asked to investigate and
reverify; no owner implementation was edited. Owner requests and links are in the
continuation summary. Owner review of assembled investigations and each member's
own required personal evidence remain pending.

Approved shared changes add a separate nullable **draft** cost schema and an
explicit `--draft` validator, plus supporting-file ZIP inclusion with private-file
exclusions retained. The supplied final cost schema is unchanged. Default final
validation remains blocked by truthful unknowns and missing required identity/
personal records. The synthetic frozen/extracted ZIP test checks references; no
release ZIP or generated merge evidence has been produced. Final artifacts must
come from approved merged main. PR #24 remains draft.

Final local checks for this continuation: 36 coordinator, independent-verifier,
submission-contract and evidence-runner tests passed. Draft cost validation and
supplied example validation passed. All 73 current PR18/canonical YAML records
parsed; all 67 declared canonical/supporting references existed and were allowed
by the approved ZIP policy. The frozen/extracted synthetic ZIP test passed.
There are 56 actual retained 390 px PNGs across preliminary/corrected batches.
Default final validation and the release-readiness audit remain blocked, as
recorded in `evidence/pr18/readiness-continuation.yml`. The owned browser worker
and disposable SQL container were stopped after capture. These continuation checks precede the approved commit/push. CI for the prior
commit does not cover them; the PR status update records the pushed revision
and its actual CI result separately.

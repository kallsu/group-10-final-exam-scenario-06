# PR 18 reproducibility and submission preparation

Current technical status: two fresh complete 17-case runs and clean-environment
checks now pass. See [the verification continuation](submission-verification.md).
Earlier pending-run statements below are historical; final release validation,
individual records and owner reviews remain pending.

Current cost update: [the development cost calculation](development-cost-estimate.md) records
22,500 THB using team-confirmed actual hours and a researched salary basis. Annual operating
costs remain unknown. Earlier statements about deferred costs describe the prior
state; owner reviews and individual records remain deferred.

This is Kass's evidence coordination layer. It consumes the PR 12 runner/reset,
PR 13 recovery tool, PR 14-17 investigation records, and each owner's native
tests. Backend schemas, policies, decisions, publishing, fixtures and fault logic
remain with their owners. No final acceptance, savings or release ZIP is inferred
from a unit-test exit code. The final assessment schema stays strict. Approved changes add explicit draft-only
cost validation and narrowly scoped supporting-file ZIP inclusion.

## Evidence commands

Install the existing declared backend, ingestion, dashboard test and
`requirements-ci.txt` dependencies. Use Python 3.12+, Node 22 and Git. Windows
can coordinate browser checks; PR 13's Unix-socket fault tests require Linux.
If the Windows PostgreSQL DLL is blocked, use an isolated Docker Python runtime
with the same declared requirements. Do not disable application control.

```sh
python -m tools.s06_evidence plan --output evidence/pr18/acceptance.yml
python -m tools.s06_evidence probe --timeout 15 --output evidence/pr18/external-probe.yml
python -m tools.s06_evidence regressions --output evidence/pr18/regression-01.yml
python -m tools.s06_evidence audit
```

Outputs must be new YAML paths. The runner refuses to overwrite a capture before
performing any operation. The acceptance plan lists all 17 published cases with
their exact requirement/fixture IDs; its initial observations remain null.
The probe only checks connection/subscription and never claims fixture acceptance.

The regression command calls the existing owner test files. Configure the native
opt-in SQL URLs and MQTT flags exactly as those test files describe, using a
dedicated database/broker. Their random schemas and temporary journals supply
test isolation. `pass_with_skips` is explicit; record which opt-ins ran. A second
regression invocation is a second regression capture, **not** a second complete
clean scenario run. No environment credentials are included; output redaction is
an additional safeguard, not permission to use real data.

Delegate a telemetry case to Ryuu's runner without bypassing his checks:

```sh
python -m tools.s06_evidence capture --case S06-C20 --run-id <fresh-run-id> --output evidence/pr18/trace.yml
```

This preserves C20's `s06-trace-01` within its fresh namespace. Other telemetry
captures request fresh event UUIDs; C23 requests two deliveries of the same fresh
UUID. Native topic/time/payload/ID observations are retained as YAML. Capture
success proves transport observation only. Configure `S06_RAW_DB`/`DATABASE_URL`
for the native known-state check, then separately verify actual journal, SQL,
browser and device results. Control and stopwatch fixtures are refused by PR 12;
use the authorized controller and human measurement procedure instead.

## Two complete clean acceptance runs

Use two independent fresh namespaces and preserve each run's observed results
for all C01-C09, C20-C26 and C30. Before each case and adjacent boundary, use the
existing scoped reset preview, stop/restart the device as the owner's guide
requires, and verify known state. Never reset an unrelated namespace or shared
database. Use fresh event UUIDs except the two copies of C23; C20 keeps its
required trace ID inside its fresh namespace. Record command IDs separately.

1. Start a disposable SQL instance/raw journal and the existing independent
   observer, ingestion, device, state subscriber, authorized API and Python
   dashboard, all using the same run ID. Apply unchanged migrations explicitly.
   Use `test.mosquitto.org:1883`, QoS 1 and `128-354/s06/{run_id}`. Wait for all
   subscriptions; a TCP connection alone is not sufficient.
2. Use the generated 17-case inventory and native fixture runner where permitted.
   For controls, open a tick, submit all intended readings/manual candidates, then
   finalize through the authorized API. Preserve permission-denial observations.
   Do not inject command fixtures straight to MQTT.
3. Record expected/actual, run/event/command/report IDs, independent MQTT captures,
   raw journal and processed SQL results, actual effects and 390 px browser
   observations. Retain original readings separately from effects. C08 needs
   independent known-state 59/60-second checks. C09 needs both arrival orders,
   both persisted candidates, selected safety OFF and actual final reports.
4. Reuse the owners' F-01 to F-04 procedures and fault gates. Restore/check gates
   before proceeding; C24's original raw-only event stays **missed** unless a
   documented replay actually recovers it. Verify a separate fresh event after
   restoration. Cite the appropriate owner investigation rather than rewriting it.
5. Run C30 only with an actual operator and the same procedure/conditions. Capture
   both correct answers and stopwatch values. Restore gates, stop the run's clients,
   preview/reset only its own data when no longer needed, and document cleanup.
6. Repeat from another known state and fresh namespace. Mark each case from its
   actual observations; do not copy expected values into observed fields. A
   local-broker run may be retained as local evidence but cannot pass the required
   external-broker gate. Missing observations keep the case and final gate pending.

No full clean acceptance run is claimed by the initial inventory. Existing
investigation reruns and isolated regression runs have different scopes.

## C30 stopwatch protocol

Do not enter an invented operator, hours or cost basis. Those inputs were deferred.
Prepare identical task wording and same-input GROUP-01 conflict records using
S06-X09. Confirm both candidates, safety-OFF selection and actual OFF reports
before presenting the task. Baseline is the manual record lookup; prototype is
the control/history lookup. This is distinct from the code-inspection comparison
of Lesson 11 and S06 in the group answer.

- Keep the same operator, machine, viewport, network, information availability,
  task wording and start/stop rules. Document the actual order and any practice.
- Start a real stopwatch when presenting the task, not when requesting an API.
  Stop only when the operator correctly identifies safety OFF, its explanation,
  and actual final OFF reports for both sites. A fast incorrect answer fails.
- Record both seconds and correctness observations with their source/type and
  reviewer. Compute `prototype - baseline`, retaining negative, zero or positive
  outcomes. `timing_difference` rejects negative/non-finite readings and preserves
  null when either reading is missing; it never measures a human task itself.
- Until measured, leave values/difference null. Do not label a null reading as
  measured, simulated or estimated merely to satisfy the schema. The current
  assessment schema rejects null timings; report that final-release blocker. Explicit
  draft validation permits unknowns without making them final acceptance evidence.

## Submission checklist and current blockers

- [x] Two fresh complete external-broker batches each pass all 17 cases, including
  human C30; see [the verification continuation](submission-verification.md).
  Historical and local investigation captures remain separately labeled.
- [x] Two later paired human C30 observations, sources, kinds and arithmetic are
  retained in [the measurement record](c30-measurements.md). Each pair matched its
  viewport; viewport width differed between pairs. Run 1 supplies the primary
  timing pair; Run 2 remains separate. No time savings are claimed.
- [x] Team lead confirmed 24 actual hours per member; calculated labour cost is 22,500 THB.
- [ ] Annual operating inputs remain unfilled; no supported annual calculation is available.
- [x] Group 10 and all five roster IDs are confirmed in `group.yml`; the assembled
  F-03 entry contains Ponha's confirmed student ID.
- [ ] Owner confirmation of assembled investigation records remains deferred.
- [ ] Each member supplies their own attributable AI-use and reflection YAML.
  Do not author personal declarations on teammates' behalf or substitute this
  desktop transcript for required verified WebChat evidence.
- [x] Approved draft-only cost validation: `python tools/validate.py --draft`
  checks the incomplete cost record and references. Default validation and release
  still require real measurements, costs and all other required records.
- [x] Approved ZIP/reference policy includes supporting CJS, named owner investigation
  YAML/PNGs, `evidence/pr18/*.yml` and `docs/pr18/**/*.png`. Private-file exclusions
  still apply first. Synthetic frozen/extracted ZIP reference tests cover this;
  no final release ZIP was produced. Kai's existing files are unchanged.
- [ ] Owner-review privacy/access/retention text. Use fictional payloads and keep
  credentials, private peer reviews and viva notes out of evidence and the ZIP.
- [ ] After approval/merge by the team leader only, run the supplied workflow for
  the exact approved `main` merge SHA. Obtain generated run/runtime/test records
  from that workflow; do not fabricate them in this branch.
- [ ] Validate the frozen revision, all referenced files and extracted ZIP. Check
  its single top-level directory, group ID, merge SHA and SHA-256 against the
  workflow summary before Canvas submission. No pre-merge release ZIP is produced.

`python -m tools.s06_evidence audit` reports blockers and returns nonzero. The
runner's audit is a preparation aid, not an alternative submission validator.

## Live continuation tooling and observed scope

`tools/pr18_live.py` coordinates unchanged owner services against a dedicated
loopback PostgreSQL instance (port 5432), the external broker and a host Edge
worker. Apply this only to a disposable database, never a shared team runtime.
Install the declared dependencies above, including the existing Playwright test
module, and set `S06_PLAYWRIGHT_MODULE` to that installed module. From the checkout:

```sh
node tools/pr18_browser_worker.cjs <shared-browser-work-directory>
# In the Linux runtime, sharing the checkout and browser-work directory:
export S06_ACCEPTANCE_DATABASE_URL='<dedicated-loopback-PostgreSQL-URL>'
python -m tools.pr18_live --phase <new-phase> --browser-work <shared-browser-work-directory>
python -m tools.pr18_verify --phase <new-phase> --output evidence/pr18/<new-verification>.yml
```

Expose dashboard port 18218 only on loopback for the host worker. The Linux runtime
must reach its dedicated SQL server on loopback:5432; the private read/write fault
proxy uses 25434/25435. Ports 18219/18220 are the internal control/read services.
The coordinator applies unchanged migrations and seeds only public teaching
identities through the real personal-access repository/service. Each case uses a
fresh namespace, empty SQL/raw state, fresh subprocesses and an independent MQTT
observer. It snapshots actual raw/SQL rows, commands/reports and service logs
before temporary journals/logs are cleaned up. Edge checks original readings,
history and overflow at 390 x 844 and retains PNGs. The worker does not operate
the human stopwatch UI. Create a `stop` file in its work directory to close it.
Stop the dedicated SQL container after capture; preserve YAML/PNGs for review.
Do not overwrite a failed capture. Use a new phase and output path for reruns.

Use `--human` only when an actual operator is available to complete both tasks at
`http://127.0.0.1:18218/pr18/c30`; otherwise C30 stays blocked and the coordinator
returns nonzero. The independent verifier records per-case acceptance separately
from technical observations; inspect its `complete_clean_acceptance_run` field.

Historically, corrected batches `acceptance-02` and `acceptance-03` each independently verified
16 technical cases with MQTT/raw/SQL/browser artifacts. C30's prepared dataset
was verified, but no paired human stopwatch submissions were received. The user
requested retaining nulls. At that historical point, **zero complete 17-case clean runs** were claimed.
See `evidence/pr18/live-continuation-summary.yml` and both `*-verification-final.yml`
records. The failed preliminary batch remains available with its routing error.
Those captures remain historical. Later [operator recovery](pr18-operator-recovery.md)
passed twice using a fresh authorized tick; automatic offline delivery remains
unsupported. Later [human C30 sessions](c30-measurements.md) supply two measured
pairs without rewriting the earlier batches. The subsequent
[verification continuation](submission-verification.md) independently completed two
new full 17-case runs. Group/roster/F-03 identity and actual contribution hours are
confirmed; the labour cost is calculated from the researched benchmark. Annual
operating inputs, owner reviews, personal records and final release validation
remain pending. No final release artifact is claimed. Use `evidence/pr18/readiness-c30.yml` for current readiness.

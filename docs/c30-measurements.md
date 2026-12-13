# C30 human stopwatch measurements

Kai (`6704864028`) completed two paired measurements on 13 December 2026 using
the unchanged tools from merged `main` at
`15faa1d49289c21996e1976c0758ea8eeed1bb7e`. Each session used a fresh database,
run namespace, external MQTT, actual controller decisions and separate device
reports persisted in SQL. The operator performed the timed interactions; the
automated browser worker checked the control history before the human task and
did not submit stopwatch answers.

## Observed results

| Session | Baseline manual lookup | Prototype history lookup | Prototype minus baseline | Human viewport |
| --- | ---: | ---: | ---: | --- |
| Run 1 | 132.14280000000446 s | 141.40469999999553 s | +9.261899999991073 s | 638 × 686 |
| Run 2 | 17.9575 s | 26.20229999999702 s | +8.24479999999702 s | 736 × 686 |

The prototype took longer in both observations. No time savings, annual benefit
or payback is inferred. The single-pair `evidence/cost-benefit.yml` uses the
initial pair (Run 1); Run 2 remains a separate repeat measurement. No average is
used and no elapsed time is removed. Floating-point precision is retained in
the captures; rounded display values do not replace the raw measurements.

The same operator, machine, dataset and window size were used within each pair.
Each pair ran baseline first, then prototype. The human viewport changed between
runs, and the second run followed practice in the first. The expected outcome
had already been discussed, as the stopwatch page itself records. These are
descriptive paired observations, not a blinded or randomized performance study.
Elapsed times include all time between Start and correct Submit, including pauses.

Baseline means manual inspection of the actual backend command/report records;
prototype means retrieval of those same records through the dashboard's command
and conflict history. This is the documented C30 manual-workflow comparison, not
a new end-to-end execution of the retained Lesson 11 application.

## Correctness and operator explanation

Both submissions in each pair selected the winning command and final state
correctly. The stored decisions contain both candidates; power above 1,000 W
selects safety OFF over manual ON, with actual correlated OFF reports for
SITE-01 and SITE-02. After both pairs were complete, Kai supplied this explanation:

> Safety OFF won because power exceeded 1,000 W, so the safety rule overrode manual ON. Both sites reported their final state as OFF.

The explanation is a separate post-session operator statement. The captured timer
stopped at the correct winner/state submission; it did not time the later chat
explanation. No owner-review approval is inferred from that statement.

## Captures and verification

- [Run 1 raw capture](../evidence/pr18/human-c30-run1-S06-C30.yml), namespace
  `128-354/s06/p18-70d252e818ec4990-c30`.
- [Run 2 raw capture](../evidence/pr18/human-c30-run2-S06-C30.yml), namespace
  `128-354/s06/p18-af52df71eb9a42cd-c30`.
- [Measurement summary and hashes](../evidence/pr18/c30-measurements.yml).
- [C30 verifier results](../evidence/pr18/c30-verification.yml).
- [Run 1 control-history screenshot](pr18/human-c30-run1/S06-C30-9883f26e-390.png).
- [Run 2 control-history screenshot](pr18/human-c30-run2/S06-C30-0f683d4a-390.png).

Raw captures and PNGs are copied byte-for-byte from the isolated session. The
390 px PNGs are automated pre-task control-history checks, not screenshots of
the human stopwatch viewport. The YAML retains the actual human viewport and
Start/Submit/receipt timestamps. The verifier checks MQTT namespace/QoS, selected
commands, actual report correlation/effects, screenshot inclusion, correct human
answers, same-operator confirmation and the numeric difference. Both cases pass.

The browser worker and both owned containers were stopped and removed after
capture. Evidence is retained; no shared database or application was reset.

## Submission scope

The older `acceptance-02` and `acceptance-03` records remain unchanged: each
verified 16 cases and had an unmeasured C30 at its execution time. These later
standalone C30 sessions supply the missing human observations. They do not
retroactively change those batch logs or assert that a new complete 17-case
batch was executed. Two subsequent complete batches now independently pass all 17 cases each; see
[the fresh-run verification](submission-verification.md). This does not change
the original batch records or the primary timing pair.

Group 10's roster and F-03 identity are confirmed. Explicit operator recovery
is verified in its separate investigation; automatic offline broker delivery
is still not claimed fixed. The [development cost calculation](development-cost-estimate.md) records 22,500 THB
as a calculated economic labour cost using team-confirmed hours. Annual
operating costs remain unquantified and owner reviews remain deferred. All five
members' individual records are now committed. Cost objects distinguish the
calculated labour cost from unknown annual costs.

Release `d29f5fdbee1b02d926a2a8fac033235a6091eb32` passed runtime checks and
produced an uploaded, verified submission ZIP with generated records linked to
that revision. See [the current readiness summary](../evidence/pr18/readiness-c30.yml)
for the workflow, checksum and verification results. A later merged revision must
have its own successful build and ZIP verification before Canvas upload. The
historical C30 captures, timing pairs and limitations above remain unchanged.

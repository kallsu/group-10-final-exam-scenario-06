# Submission verification continuation

This historical continuation starts from merged main `bf749d5f111f33cb8e54cce09b3dc9a3aa349030`.
Individual records and owner reviews were deferred at that stage; the observations
below remain unchanged.

## Current package status

All five members now have both individual records committed, and the three group
records pass strict validation. Release `d29f5fdbee1b02d926a2a8fac033235a6091eb32`
passed [the submission workflow](https://github.com/kallsu/group-10-final-exam-scenario-06/actions/runs/49130428697).
Its uploaded ZIP passed integrity and extracted-evidence validation, with all 490
packaged project files matching that exact revision and all three generated records
linked to it. Runtime probes passed; the release suite ran 314 Python tests
(266 passed, 48 skipped), and 10 frontend tests passed. These release results do
not replace the earlier clean-environment counts below.

See [the readiness record](../evidence/pr18/readiness-c30.yml) for the archive
checksum and verified revision. Any later merged revision needs its own successful
build and ZIP verification before uploading the inner ZIP to Canvas and checking
the receipt. Owner reviews remain deferred; no owner approval or Canvas submission
is claimed.

## Clean dependency and source checks

`group.yml` now declares `dashboard/requirements.txt`, including Jinja2, and
compiles both `dashboard` and `s06_simulator` alongside the original sources.
The submission-contract tests now consistently use the example group configuration
with their synthetic example dependencies and roster. They no longer combine the
real team configuration with an incomplete example filesystem.

A fresh virtual environment in the official Python 3.12 Linux image installed
all five declared requirements files. `pip check`, declared source compilation,
and group/cost schema checks passed. The final Python suite ran 309 tests:
260 passed and 49 were skipped. The skipped tests require opt-in SQL, MQTT,
browser or Compose runtime services; this unit run does not replace live acceptance.
The declared frontend command passed all 10 tests in the official Node 22 image.
Host `docker compose config --quiet` also passed.

Initial host Python 3.14 could not install the pinned psycopg-binary 3.2.9 wheel;
host Node 18 could not load the frontend module as required. Verification therefore
uses the Python 3.12 and Node 22 versions already specified in README and CI.
The minimal Python image also needed Git for synthetic ZIP tests, as provided by
the CI runner. No application dependency pins or frontend runtime behavior changed.

## Fresh acceptance runs

The first attempted batch, `submission-full-01`, is retained as an incomplete
diagnostic attempt. C02's SQL consumer received the device report, but the
independent observer had not recorded it before capture. The independent verifier
correctly rejected the missing MQTT evidence. The batch was interrupted and is
not counted as a clean run.

The coordinator now waits up to 60 seconds for the independently observed report
to match the persisted report before completing capture. A regression test covers
missing files, an incomplete JSONL write, an incorrect report, timeout and a matching
report. No expected packet is fabricated; absent evidence still fails. The existing
independent verifier is unchanged.

Fresh batches use distinct disposable databases, per-case namespaces, independent
external-broker MQTT observation and 390 px browser checks. Human C30 tasks must be
completed by the operator in each batch. Previous historical and standalone C30
captures are retained unchanged, not combined or relabelled as new complete runs.

Both new batches are complete: `submission-full-02` and `submission-full-03`
each pass all 17 cases under the unchanged independent verifier. All 34 case
namespaces are distinct. They used databases `acceptance_run2` and `acceptance_run3`
in isolated container networks. Host browser ports were 18218 and 18228; the
second temporary worker changed only the target URL port, retaining identical
assertions and 390 px screenshots. Its initial process started before SQL was
ready and was restarted after `pg_isready`; no case had begun in that attempt.

| Complete batch | C30 baseline (s) | C30 prototype (s) | Prototype minus baseline (s) |
| --- | ---: | ---: | ---: |
| submission-full-02 | 23.5555 | 20.31919999999553 | -3.2363000000044693 |
| submission-full-03 | 7.28470000000298 | 21.10379999999702 | +13.81909999999404 |

Kai completed both pairs and confirmed completion. Each used a 736 Ã— 686 human
viewport and the same operator. Baseline preceded prototype, with prior familiarity
and practice retained. These repeat observations are separate from the earlier
primary cost timing pair; no averaging, selective replacement or general savings
claim is made. Human viewport size is distinct from the automated 390 px checks.

After completing the timed pairs, Kai supplied this explanation:

> In both C30 runs, the automatic safety-OFF command overrode the manual ON command because power consumption exceeded 1,000 W, and both SITE-01 and SITE-02 reported a final state of OFF.

That statement agrees with the stored decisions and actual reports. It is a
post-session explanation, not part of the timed submissions or an owner review.
See [the combined verification record](../evidence/pr18/submission-full-runs.yml),
[batch 02 results](../evidence/pr18/submission-full-02-verification.yml),
[batch 03 results](../evidence/pr18/submission-full-03-verification.yml), and
[clean-environment results](../evidence/pr18/submission-clean-environment.yml).

## Cost clarification

The team lead confirmed 24 actual hours per member, totaling 120 person-hours.
The economic labour cost is calculated as 120 Ã— (30,000 / 160) = 22,500 THB using
the researched salary benchmark. The monthly-to-hourly conversion assumes 160
working hours. This is an economic valuation, not a claim of salary payments.
See [the calculation and activity breakdown](development-cost-estimate.md).

Annual operating costs remain null: zero initial purchases does not determine
annual usage, hosting, maintenance or electricity costs. Annual benefit and payback
also remain null; no unsupported annual calculation is introduced.

Both host browser workers exited after stop signals. All owned SQL and runtime/test
containers were removed with their disposable volumes after verification; no shared
database was reset. Raw captures and screenshots remain in the repository.

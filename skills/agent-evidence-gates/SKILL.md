---
name: agent-evidence-gates
description: Turn agent and CI claims into verifiable evidence, so that a green status is never accepted as a test result and missing data is reported as blocked rather than passed.
---

# Agent evidence gates

A status is not a result. This skill is the discipline that keeps a pipeline, or an agent's self-report,
from turning "nothing failed visibly" into "it works".

## The four rules

1. **Counts come from artefacts, not from badges.** Parse the JUnit XML. A job that exits 0 because no
   tests ran has produced no evidence.
2. **Every number is bound to an identity.** Record the commit SHA, the run id, the run attempt and the
   workflow ref alongside the counts. Evidence with no identity cannot be reproduced and must not be
   trusted.
3. **Missing, empty, unparsable or zero-test input is a failure**, never a skip. `if-no-files-found`
   is `error`, not `warn`.
4. **Inability is not success.** No `/dev/kvm`, no signing tool, no device: report `BLOCKED` or
   `NOT VERIFIED`. Never `PASS`.

## Binding artefacts to a run

Write a manifest when you collect files:

- `head_sha`, `run_id`, `run_attempt`, `workflow_ref`
- per file: path, size, sha256
- per suite: tests, failures, errors, skipped

Then verify before publishing: the manifest must match the expected commit and run, and every file must
still hash to its recorded value. A file edited after collection no longer counts.

## Duplicates are not proof

Two copies of one screenshot are one piece of evidence. Count unique SHA-256 values, not files, when
the claim is "N screenshots". Otherwise a rerun inflates the number silently.

## Visual evidence

A screenshot is evidence only when it is attributable and has content:

- pulled from the device by the test itself, not captured by the runner
- bound to a test case that actually appears in the JUnit report
- decoded, not trusted by byte size — reject effectively black images and images with no visible structure

## Signature evidence

Distinguish three states, never two: `VERIFIED`, `INVALID`, `NOT CHECKED`. An unsigned build uploaded
under a release name is a trap; name it `unsigned-do-not-release`. And a throw-away key generated inside
CI proves the *gate* works, never that a production signature exists.

## Anti-patterns

- `find ... || true` — hides every missing artefact
- a summary job that reads job conclusions instead of XML
- counting files where unique content is meant
- reporting `NOT VERIFIED` as a pass in the final table
- a self-test that only proves the gate accepts good input

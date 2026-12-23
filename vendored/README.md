# Third-party skills

These are **not** written by this repository. They are vendored here unmodified, because they are
useful and because a skill is easier to read than to describe.

| Directory | License | Copyright |
| --- | --- | --- |
| [`agent-skills/`](agent-skills/) | MIT | (c) 2025 Addy Osmani |
| [`graphify-skill/`](graphify-skill/) | Apache-2.0 | see `graphify-skill/LICENSE` |

Each directory keeps its own `LICENSE` file. Nothing in them has been edited, renamed, or reformatted.

## They do not pass this repository's validator

`tools/validate_skill.py` is written for the five skills in `../skills/`. Run against this vendored
content it reports failures, and those failures are recorded here rather than hidden:

| Target | Result | Cause |
| --- | --- | --- |
| `agent-skills/skills` (25 packages) | 19 pass, **6 fail** | body exceeds this repository's 15000-character limit: `code-review-and-quality`, `constraint-driven-development`, `doubt-driven-development`, `performance-optimization`, `security-and-hardening`, `test-driven-development` |
| `graphify-skill/` | **3 of 3 fail** | different layout: one `SKILL.md` at the root plus `variants/`, `references/`, `always-on/`, which the validator reads as packages missing `SKILL.md` |

A long body is not a defect — it is a different judgement about how much detail a skill should carry.
The validator's limit is this repository's opinion, not a verdict on the upstream work. Do not read the
table above as "broken"; read it as "not held to the same house rule".

## Scripts inside the vendored content

`agent-skills/skills/idea-refine/scripts/idea-refine.sh` creates `docs/ideas/`.
`agent-skills/skills/constraint-driven-development/scripts/quality-gate.mjs` parses a semgrep or axe
JSON report and exits 0/1/2.

Both were read before vendoring: neither makes a network call, writes outside its stated directory, nor
needs a credential. They are not executed by CI.

## Updating

Replace the directory wholesale with a new upstream copy. Do not patch vendored files in place — the
point of vendoring is that the diff against upstream stays empty.

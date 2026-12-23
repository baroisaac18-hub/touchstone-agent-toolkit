# Contributing

Thanks for considering a contribution. This repository is a set of small, boring, verifiable pieces —
the bar is "does it refuse bad input", not "how much can it do".

## Before you open a pull request

Run the same three checks CI runs:

```bash
python3 tools/validate_skill.py skills
python3 tools/check_tool_schema.py examples/tools.example.json
bash tools/selftest.sh
```

All three must exit `0`. A pull request that leaves any of them red will not be merged.

## Adding a skill

1. Create `skills/<kebab-case-name>/SKILL.md`.
2. The front matter `name` must equal the directory name exactly.
3. The `description` must say **when** an agent should load the skill, not what the skill contains —
   the description is the only part an agent always sees.
4. The body starts with a single `#` heading and contains no absolute local paths (`/home/...`,
   `/Users/...`, `C:\...`).
5. Run `python3 tools/validate_skill.py skills` and confirm your skill is listed as `OK`.

## Adding a tool

1. Put it in `tools/`, standard library only. No network calls, no third-party packages.
2. Follow the exit-code contract: `0` pass, `1` fail, `2` usage error, `3` blocked.
3. Add at least two cases to `tools/selftest.sh`: one where the tool must pass, and one where it must
   refuse. Assert the exit code, not the phrasing of the output.
4. Write the refusing case first and watch it fail before your tool exists.

## Rules that are not negotiable

- **No secrets.** No tokens, keys, or credentials in code, tests, examples, or commit messages.
- **No absolute local paths.** They leak a machine layout and break for everyone else.
- **No silent warnings.** If a condition should stop a pipeline, exit non-zero. Printing `warning:` and
  exiting `0` is a defect.
- **No third-party text.** Skills and documentation must be written for this repository. Do not paste in
  text from articles, courses, or knowledge bases — a short quotation with attribution is fine, a copied
  body is not.
- **No new dependencies** for the tools. A validator that needs a package install is not a validator.

## Commit messages

One line, imperative, scoped: `tools: reject required entries missing from schema`. Say what the change
does to the code, not what you were thinking.

## Reporting a problem

Open an issue with the command you ran, the exit code you got, and the exit code you expected. If the
tool passed something it should have refused, that is a security-relevant defect — see
[`SECURITY.md`](SECURITY.md).
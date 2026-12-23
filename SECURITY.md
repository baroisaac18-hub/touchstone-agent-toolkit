# Security policy

## What this project is

A set of local, offline checks: Markdown skills and standard-library Python tools that read files and
print a verdict. Nothing here opens a socket, stores credentials, or runs a service. The attack surface
is therefore small — but "small" is not "none".

## The defect that matters most

This project's entire value is that a check **refuses** input it cannot validate. So the highest-severity
class of bug is a check that passes something it should have refused:

- `validate_skill.py` returning `0` for a package with broken front matter, a leaked secret, or an
  absolute local path.
- `check_tool_schema.py` returning `0` for a dangerous tool name, a duplicate name, or a schema whose
  `required` entry does not exist.
- `summarise_junit.py` returning `0` for zero tests, empty XML, or unparsable XML.

Any of these is treated as a security report, not a normal bug. Please report it as described below
rather than opening a public issue with a working exploit.

## Reporting

Report privately. If the repository has GitHub's private vulnerability reporting enabled, use **Security
→ Report a vulnerability**. Otherwise open a minimal public issue that says only *which check* is wrong
and *what class* of input slips through — no payload, no step-by-step — and ask for a private channel.

Include:

- the tool and the exact command you ran;
- the input that should have been refused (redact any real secret);
- the exit code you got and the exit code you expected;
- version or commit you tested.

## What you can expect

- Acknowledgment within a few days.
- A fix that adds the refusing case to `tools/selftest.sh` **before** the fix itself, so the regression
  cannot come back silently.
- Credit in the commit message if you want it.

## Scope

In scope: the three tools in `tools/`, the self-test harness, and the skill packages in `skills/`.

Out of scope: the legacy Android fixture (`app/`, `gradle/`, `android-ci.yml`). It is retained for
history, is not part of the toolkit, and receives no security maintenance here.

## Secrets in this repository

There are none, and there must never be. `tools/validate_skill.py` refuses a skill package that contains
something shaped like a credential. If you find a real one anyway, report it privately and rotate it
before anything else — do not open an issue containing the value.

## Supported versions

The `main` branch only. There are no tagged releases yet; once there are, the latest tag is supported.
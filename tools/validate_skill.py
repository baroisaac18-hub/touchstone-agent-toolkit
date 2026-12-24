#!/usr/bin/env python3
"""Validate agent skill packages.

A skill is a directory containing SKILL.md with YAML-ish front matter:

    ---
    name: tool-calling-design
    description: One sentence, used by the agent to decide when to load this skill.
    ---
    # Title
    ...body...

Rules enforced here (each one maps to a real failure mode):
  * target is either a single skill package (contains SKILL.md) or a directory with >= 1 skill
  * front matter present, fenced, and parseable as simple key: value pairs
  * name matches the directory and is kebab-case, <= 64 chars
  * description is one line, 20..1024 chars, and does not start with "This skill"
  * body non-empty, starts with a heading, and is <= 15000 chars
  * no absolute local paths (/Users/, /home/, /root/, C:\\, D:/, \\\\server\\share)
    without flagging URLs such as https://example.com/home/docs
  * no secrets-looking strings in SKILL.md

Exit codes: 0 all valid, 1 at least one invalid, 2 usage error, 3 BLOCKED (no skills found).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
SECRET_RE = re.compile(
    r"(ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9]{20,}"
    r"|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----)"
)
# Match local absolute paths without flagging URLs like https://example.com/home/docs.
ABS_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9._~:/%-])(?:/Users/|/home/|/root/)[^\s)\]`'\"]*"
    r"|(?<![A-Za-z0-9+.-])[A-Za-z]:\\[^\s)\]`'\"]*"
    r"|(?<![A-Za-z0-9+.-])[A-Za-z]:/(?!/)[^\s)\]`'\"]*"
    r"|(?<!\\)\\\\[A-Za-z0-9._-]+\\[^\s)\]`'\"]+"
)

MAX_BODY = 15000
MIN_DESC, MAX_DESC = 20, 1024


def split_front_matter(text: str) -> tuple[dict[str, str] | None, str, str | None]:
    """Return (front_matter, body, error)."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None, text, "missing opening '---' fence on line 1"
    end = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end = i
            break
    if end is None:
        return None, text, "missing closing '---' fence"
    meta: dict[str, str] = {}
    for raw in lines[1:end]:
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        if ":" not in raw:
            return None, text, f"front matter line without ':': {raw!r}"
        key, _, value = raw.partition(":")
        val = value.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
            val = val[1:-1]
        meta[key.strip()] = val.strip()
    body = "\n".join(lines[end + 1:])
    return meta, body, None


def check_skill(skill_dir: Path) -> list[str]:
    problems: list[str] = []
    md = skill_dir / "SKILL.md"
    if not md.is_file():
        return [f"missing SKILL.md in {skill_dir.name}"]

    text = md.read_text(encoding="utf-8")
    meta, body, err = split_front_matter(text)
    if err:
        return [err]

    assert meta is not None
    name = meta.get("name", "")
    desc = meta.get("description", "")

    if not name:
        problems.append("front matter has no 'name'")
    else:
        if name != skill_dir.name:
            problems.append(f"name '{name}' does not match directory '{skill_dir.name}'")
        if not NAME_RE.match(name):
            problems.append(f"name '{name}' is not kebab-case")
        if len(name) > 64:
            problems.append(f"name is {len(name)} chars, limit 64")

    if not desc:
        problems.append("front matter has no 'description'")
    else:
        if "\n" in desc:
            problems.append("description must be a single line")
        if not MIN_DESC <= len(desc) <= MAX_DESC:
            problems.append(f"description is {len(desc)} chars, expected {MIN_DESC}..{MAX_DESC}")
        if desc.lower().startswith("this skill"):
            problems.append("description should say what it does, not 'This skill ...'")

    stripped = body.strip()
    if not stripped:
        problems.append("body is empty")
    else:
        first = stripped.splitlines()[0].strip()
        if not first.startswith("#"):
            problems.append("body must start with a markdown heading")
        if len(body) > MAX_BODY:
            problems.append(f"body is {len(body)} chars, limit {MAX_BODY}")

    for m in SECRET_RE.finditer(text):
        problems.append(f"secret-looking token in SKILL.md near offset {m.start()}")
    for m in ABS_PATH_RE.finditer(body):
        problems.append(f"absolute local path in body: {m.group(0)}")

    return problems


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Validate agent skill packages.")
    ap.add_argument(
        "root",
        nargs="?",
        default="skills",
        help="skills directory or a single skill package directory (default: skills)",
    )
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    args = ap.parse_args(argv)

    root = Path(args.root)
    if not root.is_dir():
        print(f"not a directory: {root}", file=sys.stderr)
        return 2

    if (root / "SKILL.md").is_file():
        skill_dirs = [root]
    else:
        skill_dirs = sorted(p for p in root.iterdir() if p.is_dir())

    if not skill_dirs:
        if args.json:
            print(
                json.dumps(
                    {
                        "count": 0,
                        "invalid": 0,
                        "verdict": "BLOCKED",
                        "reason": f"no skill packages found in {root}",
                    },
                    indent=2,
                )
            )
        else:
            print(f"BLOCKED: no skill packages found in {root}", file=sys.stderr)
        return 3

    results = []
    for d in skill_dirs:
        results.append({"skill": d.name, "problems": check_skill(d)})

    bad = [r for r in results if r["problems"]]
    if args.json:
        print(json.dumps({"count": len(results), "invalid": len(bad), "results": results}, indent=2))
    else:
        for r in results:
            if r["problems"]:
                print(f"FAIL {r['skill']}")
                for p in r["problems"]:
                    print(f"  - {p}")
            else:
                print(f"OK   {r['skill']}")
        print(f"\nskills={len(results)} invalid={len(bad)}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

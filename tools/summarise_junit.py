#!/usr/bin/env python3
"""Summarise JUnit XML into counts that can be trusted, and fail loudly otherwise.

Why this exists: a green job is not a test result. This script refuses to publish
counts unless real, parseable XML with at least one test case was found.

Usage:
    python3 summarise_junit.py <xml-dir> [--out summary.json] [--min-tests 1]

Exit codes:
    0  counts produced and valid
    1  failures or errors > 0
    3  BLOCKED: no XML, all unparsable, or zero test cases
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_file(path: Path) -> tuple[dict[str, int], list[str], str | None]:
    """Return (counts, failed_case_ids, error)."""
    counts = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0, "suites": 0}
    failed: list[str] = []
    if path.stat().st_size == 0:
        return counts, failed, "file is empty"
    try:
        root = ET.parse(path).getroot()
    except Exception as exc:  # noqa: BLE001
        return counts, failed, f"unparsable: {exc}"

    suites = [root] if root.tag == "testsuite" else root.findall(".//testsuite")
    if not suites and root.tag != "testsuite":
        return counts, failed, f"no testsuite element (root={root.tag})"

    for s in suites:
        counts["suites"] += 1
        for key in ("tests", "failures", "errors", "skipped"):
            try:
                counts[key] += int(s.get(key, 0) or 0)
            except ValueError:
                return counts, failed, f"non-numeric {key}={s.get(key)!r}"
        for tc in s.findall(".//testcase"):
            if tc.find("failure") is not None or tc.find("error") is not None:
                failed.append("%s.%s" % (tc.get("classname", "?"), tc.get("name", "?")))
    return counts, failed, None


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Summarise JUnit XML into trustworthy counts.")
    ap.add_argument("xml_dir")
    ap.add_argument("--out", default="test-summary.json")
    ap.add_argument("--min-tests", type=int, default=1)
    args = ap.parse_args(argv)

    root = Path(args.xml_dir)
    if not root.is_dir():
        print(f"BLOCKED: not a directory: {root}", file=sys.stderr)
        return 3

    xml_files = sorted(root.rglob("*.xml"))
    totals = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0, "suites": 0}
    analysed, rejected, failed_cases = [], [], []

    for p in xml_files:
        counts, failed, err = parse_file(p)
        if err:
            rejected.append({"path": str(p), "reason": err})
            continue
        analysed.append({"path": str(p), "sha256": sha256_file(p), **counts})
        for k in totals:
            totals[k] += counts[k]
        failed_cases.extend(failed)

    summary = {
        "head_sha": os.environ.get("GITHUB_SHA", ""),
        "run_id": os.environ.get("GITHUB_RUN_ID", ""),
        "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT", ""),
        "workflow_ref": os.environ.get("GITHUB_WORKFLOW_REF", ""),
        "xml_found": len(xml_files),
        "xml_analysed": len(analysed),
        "xml_rejected": rejected,
        "totals": totals,
        "failed_cases": failed_cases[:100],
        "verdict": "PENDING",
    }

    if not xml_files:
        summary["verdict"] = "BLOCKED"
        summary["reason"] = "no XML files found"
    elif not analysed:
        summary["verdict"] = "BLOCKED"
        summary["reason"] = "every XML file was rejected"
    elif totals["tests"] < args.min_tests:
        summary["verdict"] = "BLOCKED"
        summary["reason"] = f"only {totals['tests']} test cases, minimum {args.min_tests}"
    elif totals["failures"] or totals["errors"]:
        summary["verdict"] = "FAIL"
    else:
        summary["verdict"] = "PASS"

    Path(args.out).write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary["totals"], indent=2))
    print("verdict:", summary["verdict"], summary.get("reason", ""))
    print("detailed summary written to", args.out)

    if summary["verdict"] == "BLOCKED":
        return 3
    return 1 if summary["verdict"] == "FAIL" else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

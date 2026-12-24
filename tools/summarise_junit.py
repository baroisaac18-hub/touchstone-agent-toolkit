#!/usr/bin/env python3
"""Summarise JUnit XML into counts derived from actual <testcase> elements.

Why this exists: a green job is not a test result, and declared XML suite attributes can lie.
This script counts <testcase> elements and their <failure>/<error>/<skipped> children directly,
records any disagreement with declared suite attributes in `count_mismatches`, refuses a suite
that declares tests without <testcase> children, and refuses PASS unless run identity
(`head_sha`, `run_id`, `workflow_ref`) is provided.

Usage:
    python3 summarise_junit.py <xml-dir> [--out summary.json] [--min-tests 1]
                               [--run-sha SHA] [--run-id ID] [--workflow-ref REF]

Exit codes:
    0  PASS (valid XML, derived tests executed >= min_tests, no failures/errors, run identity set)
    1  FAIL (derived failures or errors > 0)
    2  usage error (e.g. --min-tests < 1)
    3  BLOCKED (missing dir, no XML, rejected XML, zero executed tests, or missing run identity)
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


def parse_file(
    path: Path,
) -> tuple[dict[str, int], list[str], list[dict[str, object]], str | None]:
    """Return (derived_counts, failed_case_ids, count_mismatches, error)."""
    counts = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0, "suites": 0}
    failed: list[str] = []
    mismatches: list[dict[str, object]] = []
    if path.stat().st_size == 0:
        return counts, failed, mismatches, f"{path.name}: file is empty"
    try:
        root = ET.parse(path).getroot()
    except Exception as exc:  # noqa: BLE001
        return counts, failed, mismatches, f"{path.name}: unparsable: {exc}"

    if root.tag == "testsuite":
        suites = [root]
    elif root.tag == "testsuites":
        all_suites = root.findall(".//testsuite")
        parent_map = {child: parent for parent in root.iter() for child in parent}
        suites = []
        for s in all_suites:
            parent = parent_map.get(s)
            nested = False
            while parent is not None:
                if parent.tag == "testsuite":
                    nested = True
                    break
                parent = parent_map.get(parent)
            if not nested:
                suites.append(s)
    else:
        return counts, failed, mismatches, f"{path.name}: unexpected root element ({root.tag})"

    if not suites:
        return counts, failed, mismatches, f"{path.name}: no testsuite element (root={root.tag})"

    for s in suites:
        suite_name = s.get("name", "")
        counts["suites"] += 1

        declared: dict[str, int | None] = {}
        for key in ("tests", "failures", "errors", "skipped"):
            raw = s.get(key)
            if raw is None or raw == "":
                declared[key] = None
                continue
            try:
                val = int(raw)
            except ValueError:
                return counts, failed, mismatches, f"{path.name}: non-numeric {key}={raw!r}"
            if val < 0:
                return counts, failed, mismatches, f"{path.name}: negative {key}={val}"
            declared[key] = val

        cases = s.findall(".//testcase")
        actual_tests = len(cases)
        actual_failures = 0
        actual_errors = 0
        actual_skipped = 0
        for tc in cases:
            has_failure = tc.find("failure") is not None
            has_error = tc.find("error") is not None
            has_skipped = tc.find("skipped") is not None
            if has_failure:
                actual_failures += 1
            if has_error:
                actual_errors += 1
            if has_skipped and not (has_failure or has_error):
                actual_skipped += 1
            if has_failure or has_error:
                failed.append("%s.%s" % (tc.get("classname", "?"), tc.get("name", "?")))

        if (declared["tests"] or 0) > 0 and actual_tests == 0:
            return (
                counts,
                failed,
                mismatches,
                f"{path.name}: suite declares tests={declared['tests']} but contains 0 <testcase> elements",
            )

        actual = {
            "tests": actual_tests,
            "failures": actual_failures,
            "errors": actual_errors,
            "skipped": actual_skipped,
        }
        for key in ("tests", "failures", "errors", "skipped"):
            dec = declared[key]
            if dec is not None and dec != actual[key]:
                mismatches.append(
                    {
                        "path": str(path),
                        "suite": suite_name,
                        "field": key,
                        "declared": dec,
                        "actual": actual[key],
                    }
                )

        counts["tests"] += actual_tests
        counts["failures"] += actual_failures
        counts["errors"] += actual_errors
        counts["skipped"] += actual_skipped

    return counts, failed, mismatches, None


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Summarise JUnit XML into trustworthy counts.")
    ap.add_argument("xml_dir")
    ap.add_argument("--out", default="test-summary.json")
    ap.add_argument("--min-tests", type=int, default=1)
    ap.add_argument("--run-sha", default=None, help="commit SHA (overrides GITHUB_SHA)")
    ap.add_argument("--run-id", default=None, help="CI run id (overrides GITHUB_RUN_ID)")
    ap.add_argument("--workflow-ref", default=None, help="workflow ref (overrides GITHUB_WORKFLOW_REF)")
    args = ap.parse_args(argv)

    if args.min_tests < 1:
        print(f"usage error: --min-tests must be >= 1, got {args.min_tests}", file=sys.stderr)
        return 2

    root = Path(args.xml_dir)
    if not root.is_dir():
        print(f"BLOCKED: not a directory: {root}", file=sys.stderr)
        return 3

    head_sha = (args.run_sha if args.run_sha is not None else os.environ.get("GITHUB_SHA", "")).strip()
    run_id = (args.run_id if args.run_id is not None else os.environ.get("GITHUB_RUN_ID", "")).strip()
    run_attempt = os.environ.get("GITHUB_RUN_ATTEMPT", "").strip()
    workflow_ref = (
        args.workflow_ref if args.workflow_ref is not None else os.environ.get("GITHUB_WORKFLOW_REF", "")
    ).strip()

    missing_identity = [
        name
        for name, value in (
            ("head_sha", head_sha),
            ("run_id", run_id),
            ("workflow_ref", workflow_ref),
        )
        if not value
    ]

    xml_files = sorted(root.rglob("*.xml"))
    totals = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0, "suites": 0}
    analysed, rejected, failed_cases, count_mismatches = [], [], [], []

    for p in xml_files:
        counts, failed, mismatches, err = parse_file(p)
        if err:
            rejected.append({"path": str(p), "reason": err})
            continue
        analysed.append({"path": str(p), "sha256": sha256_file(p), **counts})
        for k in totals:
            totals[k] += counts[k]
        failed_cases.extend(failed)
        count_mismatches.extend(mismatches)

    executed = max(0, totals["tests"] - totals["skipped"])
    summary = {
        "head_sha": head_sha,
        "run_id": run_id,
        "run_attempt": run_attempt,
        "workflow_ref": workflow_ref,
        "xml_found": len(xml_files),
        "xml_analysed": len(analysed),
        "xml_rejected": rejected,
        "count_mismatches": count_mismatches,
        "totals": totals,
        "failed_cases": failed_cases[:100],
        "verdict": "PENDING",
    }

    if not xml_files:
        summary["verdict"] = "BLOCKED"
        summary["reason"] = f"no XML files found in {root}"
    elif not analysed:
        reasons = "; ".join(item["reason"] for item in rejected)
        summary["verdict"] = "BLOCKED"
        summary["reason"] = f"every XML file was rejected ({reasons})"
    elif totals["failures"] or totals["errors"]:
        summary["verdict"] = "FAIL"
    elif rejected:
        reasons = "; ".join(item["reason"] for item in rejected)
        summary["verdict"] = "BLOCKED"
        summary["reason"] = f"{len(rejected)} XML file(s) rejected ({reasons})"
    elif executed < args.min_tests:
        summary["verdict"] = "BLOCKED"
        summary["reason"] = f"only {executed} executed test case(s), minimum {args.min_tests}"
    elif missing_identity:
        summary["verdict"] = "BLOCKED"
        summary["reason"] = "missing run identity: " + ", ".join(missing_identity)
    else:
        summary["verdict"] = "PASS"

    Path(args.out).write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary["totals"], indent=2))
    print("verdict:", summary["verdict"], summary.get("reason", ""))
    if count_mismatches:
        print(f"count_mismatches: {len(count_mismatches)}")
    print("detailed summary written to", args.out)

    if summary["verdict"] == "BLOCKED":
        return 3
    return 1 if summary["verdict"] == "FAIL" else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

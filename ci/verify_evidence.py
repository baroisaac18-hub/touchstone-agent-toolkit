#!/usr/bin/env python3
"""Evidence verifier + collector for android-ci (hardening D1/D2/D3/D6).

Exit codes (stable contract, referenced by the workflow and by ci/tests):
    0  PASS
    1  FAIL      (evidence present but invalid / contradictory)
    3  BLOCKED   (required capability or tooling is missing)

No network, no third-party dependencies.
"""
import argparse
import glob
import json
import os
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

PASS, FAIL, BLOCKED = 0, 1, 3


def _fail(msg):
    print("FAIL: " + msg)
    sys.exit(FAIL)


def _blocked(msg):
    print("BLOCKED: " + msg)
    sys.exit(BLOCKED)


def _xml_files(directory):
    if not os.path.isdir(directory):
        return []
    return sorted(p for p in glob.glob(os.path.join(directory, "**", "*.xml"), recursive=True)
                  if os.path.isfile(p))


def parse_junit(paths):
    """Parse JUnit XML. Empty / unparsable / zero-test files are NOT evidence."""
    total = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
    valid, rejected = [], []
    for p in paths:
        size = os.path.getsize(p)
        if size == 0:
            rejected.append({"path": p, "reason": "empty file (0 bytes)"})
            continue
        try:
            root = ET.parse(p).getroot()
        except Exception as exc:  # noqa: BLE001 - reason must be reported verbatim
            rejected.append({"path": p, "reason": "unparsable: %s" % exc})
            continue
        suites = [root] if root.tag == "testsuite" else root.findall(".//testsuite")
        if not suites:
            rejected.append({"path": p, "reason": "no <testsuite> element"})
            continue
        per = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
        for s in suites:
            for k in per:
                per[k] += int(s.get(k, 0) or 0)
        if per["tests"] == 0:
            rejected.append({"path": p, "reason": "testsuite declares 0 tests"})
            continue
        for k in total:
            total[k] += per[k]
        valid.append({"path": p, "size": size, **per})
    return total, valid, rejected


def cmd_collect(args):
    copied, skipped = [], []
    for pattern in args.pattern:
        for src in sorted(glob.glob(pattern, recursive=True)):
            if not os.path.isfile(src):
                continue
            size = os.path.getsize(src)
            if size == 0:
                skipped.append({"source": src, "reason": "0 bytes, not copied"})
                continue
            rel = src.replace("\\", "/")
            for anchor in ("/app/build/", "/ci-artifacts/"):
                if anchor in rel:
                    rel = rel.split(anchor)[-1]
                    break
            rel = rel.lstrip("./")
            dest = os.path.join(args.dest, rel)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            try:
                shutil.copy2(src, dest)
                copied.append({"source": src, "dest": dest, "size": size})
            except OSError as exc:
                skipped.append({"source": src, "reason": "copy failed: %s" % exc})
    os.makedirs(args.dest, exist_ok=True)
    manifest = {"label": args.label, "copied_count": len(copied), "skipped_count": len(skipped),
                "copied": copied, "skipped": skipped}
    with open(os.path.join(args.dest, "collect-manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2)
    print("collected %d file(s) for %s, skipped %d" % (len(copied), args.label, len(skipped)))
    for item in skipped:
        print("  skipped: %s -> %s" % (item["source"], item["reason"]))
    if args.min_files and len(copied) < args.min_files:
        _fail("collected %d file(s) < required %d for %s"
              % (len(copied), args.min_files, args.label))
    return PASS


def cmd_check_tests(args):
    files = _xml_files(args.dir)
    if not files:
        _fail("no JUnit XML found under %s (reports were not produced)" % args.dir)
    total, valid, rejected = parse_junit(files)
    print("xml_files=%d valid=%d rejected=%d tests=%d failures=%d errors=%d skipped=%d"
          % (len(files), len(valid), len(rejected), total["tests"],
             total["failures"], total["errors"], total["skipped"]))
    for item in rejected:
        print("  rejected: %s -> %s" % (item["path"], item["reason"]))
    if not valid:
        _fail("no valid JUnit XML in %s (all %d file(s) rejected)" % (args.dir, len(rejected)))
    if total["tests"] < args.min_tests:
        _fail("%d test(s) executed, required >= %d -- a green run must prove tests ran"
              % (total["tests"], args.min_tests))
    if total["failures"] + total["errors"] > 0:
        _fail("%d failure(s) + %d error(s) in JUnit XML"
              % (total["failures"], total["errors"]))
    return PASS


def cmd_check_screenshots(args):
    if not os.path.isdir(args.dir):
        _fail("screenshot directory %s does not exist" % args.dir)
    pngs = sorted(p for p in glob.glob(os.path.join(args.dir, "**", "*.png"), recursive=True)
                  if os.path.isfile(p))
    if not pngs:
        _fail("no .png under %s -- visual evidence missing" % args.dir)
    bad = [p for p in pngs if os.path.getsize(p) <= args.min_bytes]
    for p in pngs:
        print("  png %8d bytes  %s" % (os.path.getsize(p), p))
    if bad:
        _fail("%d screenshot(s) <= %d bytes: %s" % (len(bad), args.min_bytes, bad[:5]))
    if len(pngs) < args.min_files:
        _fail("%d screenshot(s), required >= %d" % (len(pngs), args.min_files))
    if args.require_subdir:
        target = os.path.join(args.dir, args.require_subdir)
        sub = [p for p in pngs if p.startswith(target)]
        if not sub:
            _fail("screenshots pulled from the device into %s are missing "
                  "(in-test capture is not the same as artifact delivery)" % args.require_subdir)
        print("device-pulled screenshots: %d" % len(sub))
    print("screenshots OK (%d file(s))" % len(pngs))
    return PASS


def cmd_check_boot(args):
    adb = args.adb_path
    if shutil.which(adb) is None and not os.path.exists(adb):
        _blocked("adb not found (%s) -- cannot prove emulator boot" % adb)
    deadline = time.time() + args.timeout
    last = ""
    while time.time() < deadline:
        try:
            out = subprocess.run([adb, "-s", args.serial, "shell", "getprop", "sys.boot_completed"],
                                 capture_output=True, text=True, timeout=30)
            last = (out.stdout or "").strip()
        except Exception as exc:  # noqa: BLE001
            last = "adb error: %s" % exc
        if last == "1":
            print("boot_completed=1 on %s" % args.serial)
            return PASS
        time.sleep(args.interval)
    _blocked("emulator %s did not report sys.boot_completed=1 within %ds (last=%r)"
             % (args.serial, args.timeout, last))


def cmd_check_env(args):
    missing = []
    sha = os.environ.get("GITHUB_SHA", "").strip()
    run_id = os.environ.get("GITHUB_RUN_ID", "").strip()
    wf_ref = os.environ.get("GITHUB_WORKFLOW_REF", "").strip()
    if not sha or len(sha) < 7:
        missing.append("GITHUB_SHA")
    if not run_id or not run_id.isdigit():
        missing.append("GITHUB_RUN_ID")
    if not wf_ref:
        missing.append("GITHUB_WORKFLOW_REF")
    if missing:
        _fail("cannot bind evidence to a run: missing/invalid %s" % ", ".join(missing))
    print("head_sha=%s run_id=%s workflow_ref=%s" % (sha, run_id, wf_ref))
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump({"head_sha": sha, "run_id": run_id, "workflow_ref": wf_ref,
                   "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT", ""),
                   "repository": os.environ.get("GITHUB_REPOSITORY", ""),
                   "ref": os.environ.get("GITHUB_REF", "")}, fh, indent=2)
    return PASS


def cmd_check_upstream(args):
    allowed_skipped = set(args.allow_skipped.split(",")) if args.allow_skipped else set()
    bad = []
    for item in args.result:
        name, _, result = item.partition("=")
        print("upstream %s=%s" % (name, result))
        if result != "success" and not (result == "skipped" and name in allowed_skipped):
            bad.append("%s=%s" % (name, result))
    if bad:
        _fail("upstream job(s) did not succeed: %s -- refusing to summarise as green"
              % ", ".join(bad))
    return PASS


def cmd_summary(args):
    unit_files = _xml_files(os.path.join(args.artifacts, "unit"))
    android_files = _xml_files(os.path.join(args.artifacts, "androidTest"))
    all_files = unit_files + android_files
    if not all_files:
        _fail("no XML under %s -- nothing to summarise" % args.artifacts)
    total, valid, rejected = parse_junit(all_files)
    pngs = sorted(p for p in glob.glob(os.path.join(args.artifacts, "**", "*.png"), recursive=True)
                  if os.path.isfile(p))
    unit_total, _, _ = parse_junit(unit_files) if unit_files else ({"tests": 0, "failures": 0,
                                                                    "errors": 0, "skipped": 0}, [], [])
    android_total, _, _ = parse_junit(android_files) if android_files else ({"tests": 0,
                                                                            "failures": 0,
                                                                            "errors": 0,
                                                                            "skipped": 0}, [], [])
    summary = {
        "head_sha": os.environ.get("GITHUB_SHA", ""),
        "run_id": os.environ.get("GITHUB_RUN_ID", ""),
        "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT", ""),
        "workflow_ref": os.environ.get("GITHUB_WORKFLOW_REF", ""),
        "repository": os.environ.get("GITHUB_REPOSITORY", ""),
        "ref": os.environ.get("GITHUB_REF", ""),
        "tests": total["tests"],
        "failures": total["failures"],
        "errors": total["errors"],
        "skipped": total["skipped"],
        "unit": {"files": len(unit_files), **unit_total},
        "instrumentation": {"files": len(android_files), **android_total},
        "xml_files_analyzed": [{"path": v["path"], "tests": v["tests"],
                                "failures": v["failures"], "errors": v["errors"],
                                "skipped": v["skipped"]} for v in valid],
        "xml_files_rejected": rejected,
        "screenshots": [{"path": p, "bytes": os.path.getsize(p)} for p in pngs],
        "screenshot_count": len(pngs),
        "signature_status": os.environ.get("SIGNATURE_STATUS", "NOT CHECKED"),
    }
    for key in ("head_sha", "run_id", "workflow_ref"):
        if not summary[key]:
            _fail("test-summary.json would be unbound: %s is empty" % key)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2)
    print(json.dumps({k: summary[k] for k in ("head_sha", "run_id", "tests", "failures",
                                              "errors", "skipped", "screenshot_count",
                                              "signature_status")}, indent=2))
    if not valid:
        _fail("no valid XML to summarise")
    if total["tests"] == 0:
        _fail("zero tests across all analysed XML -- refusing to report success")
    if total["failures"] + total["errors"] > 0:
        _fail("%d failure(s)/error(s) -- refusing to report success"
              % (total["failures"] + total["errors"]))
    if args.require_screenshots and not pngs:
        _fail("no screenshots in artifacts -- visual evidence not delivered")
    return PASS


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("collect", help="copy report files and write a manifest")
    c.add_argument("--dest", required=True)
    c.add_argument("--label", required=True)
    c.add_argument("--pattern", action="append", required=True)
    c.add_argument("--min-files", type=int, default=0)
    c.set_defaults(func=cmd_collect)

    t = sub.add_parser("check-tests", help="reject zero/missing/failing JUnit XML")
    t.add_argument("--dir", required=True)
    t.add_argument("--min-tests", type=int, default=1)
    t.set_defaults(func=cmd_check_tests)

    s = sub.add_parser("check-screenshots", help="require real, non-empty PNG evidence")
    s.add_argument("--dir", required=True)
    s.add_argument("--min-files", type=int, default=1)
    s.add_argument("--min-bytes", type=int, default=1000)
    s.add_argument("--require-subdir", default="")
    s.set_defaults(func=cmd_check_screenshots)

    b = sub.add_parser("check-boot", help="prove sys.boot_completed via adb")
    b.add_argument("--serial", default="emulator-5554")
    b.add_argument("--timeout", type=int, default=300)
    b.add_argument("--interval", type=int, default=5)
    b.add_argument("--adb-path", default="adb")
    b.set_defaults(func=cmd_check_boot)

    e = sub.add_parser("check-env", help="require SHA / run id / workflow ref")
    e.add_argument("--out", required=True)
    e.set_defaults(func=cmd_check_env)

    u = sub.add_parser("check-upstream", help="refuse green summary when an upstream job failed")
    u.add_argument("--result", action="append", required=True)
    u.add_argument("--allow-skipped", default="")
    u.set_defaults(func=cmd_check_upstream)

    m = sub.add_parser("summary", help="write test-summary.json bound to the run")
    m.add_argument("--artifacts", required=True)
    m.add_argument("--out", required=True)
    m.add_argument("--require-screenshots", action="store_true")
    m.set_defaults(func=cmd_summary)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

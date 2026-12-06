#!/usr/bin/env python3
"""Negative / positive cases for ci/verify_evidence.py.

Each case builds a throw-away evidence tree and asserts the verifier's exit code.
The point of the suite is that the CI gates FAIL (or BLOCK) instead of going green
when evidence is missing, empty or contradictory.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
VERIFIER = os.path.join(os.path.dirname(HERE), "verify_evidence.py")
PASS, FAIL, BLOCKED = 0, 1, 3

results = []


def run(args, env_extra=None):
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin")}
    if env_extra:
        env.update(env_extra)
    proc = subprocess.run([sys.executable, VERIFIER] + args, capture_output=True,
                          text=True, env=env)
    return proc.returncode, (proc.stdout + proc.stderr).strip()


def junit(path, tests=0, failures=0, errors=0, skipped=0):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write('<?xml version="1.0" encoding="UTF-8"?>\n')
        fh.write('<testsuite name="SmokeTest" tests="%d" failures="%d" errors="%d" '
                 'skipped="%d" time="0.1">\n' % (tests, failures, errors, skipped))
        fh.write('  <testcase classname="SmokeTest" name="boots"/>\n')
        fh.write('</testsuite>\n')


def case(name, expectation, args, env_extra=None):
    code, out = run(args, env_extra)
    ok = code == expectation
    results.append((name, expectation, code, ok, out.splitlines()[-1] if out else ""))
    return ok


def main():
    tmp = tempfile.mkdtemp(prefix="ci-cases-")

    # 1. clean positive control: real XML with 1 test
    d = os.path.join(tmp, "ok")
    junit(os.path.join(d, "unit", "test", "TEST-Smoke.xml"), tests=1)
    case("01 valid XML, 1 test, 0 failures", PASS,
         ["check-tests", "--dir", os.path.join(d, "unit")])

    # 2. zero tests
    d = os.path.join(tmp, "zero")
    junit(os.path.join(d, "unit", "test", "TEST-Empty.xml"), tests=0)
    case("02 XML declares zero tests", FAIL,
         ["check-tests", "--dir", os.path.join(d, "unit")])

    # 3. missing XML directory
    case("03 no XML produced at all", FAIL,
         ["check-tests", "--dir", os.path.join(tmp, "does-not-exist")])

    # 4. failures
    d = os.path.join(tmp, "failures")
    junit(os.path.join(d, "unit", "TEST-Fail.xml"), tests=1, failures=1)
    case("04 XML contains failures", FAIL,
         ["check-tests", "--dir", os.path.join(d, "unit")])

    # 5. errors
    d = os.path.join(tmp, "errors")
    junit(os.path.join(d, "unit", "TEST-Err.xml"), tests=1, errors=1)
    case("05 XML contains errors", FAIL,
         ["check-tests", "--dir", os.path.join(d, "unit")])

    # 6. empty file must not count as evidence
    d = os.path.join(tmp, "empty")
    os.makedirs(os.path.join(d, "unit"), exist_ok=True)
    open(os.path.join(d, "unit", "TEST-EmptyFile.xml"), "w").close()
    case("06 zero-byte XML file", FAIL,
         ["check-tests", "--dir", os.path.join(d, "unit")])

    # 7. summary without SHA / run id
    d = os.path.join(tmp, "nosha")
    junit(os.path.join(d, "unit", "TEST-Smoke.xml"), tests=1)
    case("07 summary without GITHUB_SHA/RUN_ID", FAIL,
         ["summary", "--artifacts", d, "--out", os.path.join(d, "test-summary.json")],
         {"GITHUB_RUN_ID": "47598273920"})

    # 8. bound summary but zero screenshots
    d = os.path.join(tmp, "noshot")
    junit(os.path.join(d, "unit", "TEST-Smoke.xml"), tests=1)
    case("08 summary with no PNG evidence", FAIL,
         ["summary", "--artifacts", d, "--out", os.path.join(d, "test-summary.json"),
          "--require-screenshots"],
         {"GITHUB_SHA": "14f8b52ec67330fe9ad3a79a3eea5d8d96ce8c8e",
          "GITHUB_RUN_ID": "47598273920",
          "GITHUB_WORKFLOW_REF": "baroisaac18-hub/marvis-android-ci-fixture/.github/workflows/android-ci.yml@refs/heads/main"})

    # 9. zero-byte screenshot
    d = os.path.join(tmp, "zeropng")
    os.makedirs(os.path.join(d, "screenshots"), exist_ok=True)
    open(os.path.join(d, "screenshots", "main-api34.png"), "w").close()
    case("09 zero-byte screenshot", FAIL,
         ["check-screenshots", "--dir", os.path.join(d, "screenshots")])

    # 10. device-pulled flag but only local captures exist
    d = os.path.join(tmp, "localshot")
    os.makedirs(os.path.join(d, "screenshots"), exist_ok=True)
    with open(os.path.join(d, "screenshots", "pre.png"), "wb") as fh:
        fh.write(b"\x89PNG\r\n\x1a\n" + b"0" * 2048)
    case("10 no screenshot pulled from device", FAIL,
         ["check-screenshots", "--dir", os.path.join(d, "screenshots"),
          "--require-subdir", "device-pulled"])

    # 11. emulator never boots (stub adb prints 0)
    d = os.path.join(tmp, "noboot")
    os.makedirs(d, exist_ok=True)
    stub = os.path.join(d, "adb")
    with open(stub, "w", encoding="utf-8") as fh:
        fh.write("#!/bin/sh\necho 0\n")
    os.chmod(stub, 0o755)
    case("11 emulator did not boot", BLOCKED,
         ["check-boot", "--serial", "emulator-5554", "--timeout", "3", "--interval", "1",
          "--adb-path", stub])

    # 12. booted emulator is accepted (control)
    stub_ok = os.path.join(d, "adb-ok")
    with open(stub_ok, "w", encoding="utf-8") as fh:
        fh.write("#!/bin/sh\necho 1\n")
    os.chmod(stub_ok, 0o755)
    case("12 emulator boot proven (control)", PASS,
         ["check-boot", "--serial", "emulator-5554", "--timeout", "5", "--interval", "1",
          "--adb-path", stub_ok])

    # 13. attempt to declare PASS with a missing artifact set
    d = os.path.join(tmp, "fakegreen")
    case("13 PASS claim with no artifacts at all", FAIL,
         ["summary", "--artifacts", d, "--out", os.path.join(tmp, "out.json")],
         {"GITHUB_SHA": "14f8b52ec67330fe9ad3a79a3eea5d8d96ce8c8e",
          "GITHUB_RUN_ID": "47598273920",
          "GITHUB_WORKFLOW_REF": "ref@main"})

    # 14. upstream failure must not be summarised as green
    case("14 upstream instrumentation failed", FAIL,
         ["check-upstream", "--result", "build=success",
          "--result", "instrumentation=failure", "--allow-skipped", "release"])

    # 15. collect step reports zero files instead of hiding the failure
    case("15 collect with min-files not met", FAIL,
         ["collect", "--dest", os.path.join(tmp, "collected"), "--label", "unit",
          "--pattern", os.path.join(tmp, "nothing", "*.xml"), "--min-files", "1"])

    shutil.rmtree(tmp, ignore_errors=True)

    width = max(len(r[0]) for r in results)
    print("%-*s  %-8s %-8s %s" % (width, "case", "expect", "actual", "verdict"))
    failed = 0
    for name, expected, actual, ok, detail in results:
        print("%-*s  %-8s %-8s %s%s" % (width, name, expected, actual,
                                        "OK" if ok else "MISMATCH",
                                        "" if ok else "  <- " + detail))
        if not ok:
            failed += 1
    print("\ncases=%d matched=%d mismatched=%d" % (len(results), len(results) - failed, failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

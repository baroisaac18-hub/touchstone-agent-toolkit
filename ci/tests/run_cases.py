#!/usr/bin/env python3
"""Negative / positive cases for ci/verify_evidence.py.

Each case builds a throw-away evidence tree and asserts the verifier's exit code.
The point of the suite is that the CI gates FAIL (or BLOCK) instead of going green
when evidence is missing, empty or contradictory.
"""
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib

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


def _chunk(kind, data):
    return (struct.pack(">I", len(data)) + kind + data +
            struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))


def write_png(path, width, height, pixel, colour_type=2, channels=3):
    """Write an 8-bit PNG without Pillow (the runner image has no PIL guarantee)."""
    raw = bytearray()
    for y in range(height):
        raw.append(0)  # filter type 0
        for x in range(width):
            raw.extend(pixel(x, y))
    body = b"".join([
        _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, colour_type, 0, 0, 0)),
        _chunk(b"IDAT", zlib.compress(bytes(raw), 6)),
        _chunk(b"IEND", b""),
    ])
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(b"\x89PNG\r\n\x1a\n" + body)


def black_png(path, width=320, height=480):
    write_png(path, width, height, lambda x, y: (0, 0, 0))


def near_black_png(path, width=320, height=480):
    # almost black with faint noise: non-uniform, yet nothing is rendered
    write_png(path, width, height, lambda x, y: ((x * y) % 6, (x + y) % 5, (x ^ y) % 7))


def dark_ui_png(path, width=320, height=480):
    """A legitimate dark UI: dark background + bright text lines.

    This must NOT be rejected: "dark" is not the same as "blank".
    """
    def px(x, y):
        if y >= 40 and (y % 24) < 8 and 40 <= x < 280:
            return (240, 240, 240)
        return (16, 16, 18)
    write_png(path, width, height, px)


def light_ui_png(path, width=320, height=480, shift=0):
    def px(x, y):
        if y >= 20 and (y % 30) < 6 and 20 <= x < 300:
            return (10, 10, 10)
        return (240 - ((x + y + shift) % 12), 240, 245)
    write_png(path, width, height, px)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


SHA = "7a5e5918474ed315abf0808e131c1f51f5a54e46"
RUN_ID = "47659015388"


def write_manifest(path, directory, names, api="34", head_sha=SHA, run_id=RUN_ID,
                   test_class="com.marvis.cifixture.SmokeTest",
                   test_method="launchActivityAndCaptureScreenshot"):
    files = []
    for name in names:
        p = os.path.join(directory, name)
        entry = {"name": name}
        if os.path.isfile(p):
            entry["bytes"] = os.path.getsize(p)
            entry["sha256"] = sha256(p)
        else:
            entry["bytes"] = 12345
            entry["sha256"] = "0" * 64
        files.append(entry)
    man = {"head_sha": head_sha, "run_id": run_id, "workflow_ref": "wf@ref",
           "api_level": int(api), "sdk_int": api, "serial": "emulator-5554",
           "test_class": test_class, "test_method": test_method,
           "capture_api": "UiAutomation.takeScreenshot", "files": files}
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(man, fh, indent=2)


def visual_args(d, manifest, api="34", xml_dir=None, min_files=1):
    args = ["check-visual", "--dir", d, "--manifest", manifest,
            "--expect-sha", SHA, "--expect-run-id", RUN_ID, "--expect-api", api,
            "--min-files", str(min_files)]
    if xml_dir:
        args += ["--xml-dir", xml_dir]
    return args


def stub_apksigner(path, rc):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("#!/bin/sh\n")
        if rc == 0:
            fh.write('echo "Verifies"\n')
            fh.write('echo "Verified using v2 scheme (APK Signature Scheme v2): true"\n')
        else:
            fh.write('echo "DOES NOT VERIFY"\n')
        fh.write("exit %d\n" % rc)
    os.chmod(path, 0o755)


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

    # ------------------------------------------------------------------ #
    # Visual gate: pixel content, device origin, binding to test/API/SHA/run
    # ------------------------------------------------------------------ #
    def evidence_dir(tag):
        d = os.path.join(tmp, tag, "screenshots")
        os.makedirs(os.path.join(d, "device-pulled"), exist_ok=True)
        os.makedirs(os.path.join(d, "runner-captures"), exist_ok=True)
        return d

    def xml_with_test(tag, classname="com.marvis.cifixture.SmokeTest",
                      name="launchActivityAndCaptureScreenshot"):
        p = os.path.join(tmp, tag, "androidTest", "TEST-Smoke.xml")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write('<testsuite name="SmokeTest" tests="1" failures="0" errors="0" '
                     'skipped="0">\n')
            fh.write('  <testcase classname="%s" name="%s"/>\n</testsuite>\n'
                     % (classname, name))
        return os.path.dirname(p)

    # 16. fully black screenshot inside device-pulled with a valid manifest
    d = evidence_dir("black")
    black_png(os.path.join(d, "device-pulled", "main-api34.png"))
    write_manifest(os.path.join(tmp, "black", "manifest.json"),
                   os.path.join(d, "device-pulled"), ["main-api34.png"])
    case("16 fully black screenshot rejected", FAIL,
         visual_args(d, os.path.join(tmp, "black", "manifest.json")))

    # 17. near-black noise (non-uniform, still no rendered UI) rejected
    d = evidence_dir("nearblack")
    near_black_png(os.path.join(d, "device-pulled", "main-api34.png"))
    write_manifest(os.path.join(tmp, "nearblack", "manifest.json"),
                   os.path.join(d, "device-pulled"), ["main-api34.png"])
    case("17 near-black screenshot rejected", FAIL,
         visual_args(d, os.path.join(tmp, "nearblack", "manifest.json")))

    # 18. legitimate DARK UI must be accepted (dark is not blank)
    d = evidence_dir("darkui")
    dark_ui_png(os.path.join(d, "device-pulled", "main-api34.png"))
    write_manifest(os.path.join(tmp, "darkui", "manifest.json"),
                   os.path.join(d, "device-pulled"), ["main-api34.png"])
    case("18 valid dark UI screenshot accepted", PASS,
         visual_args(d, os.path.join(tmp, "darkui", "manifest.json")))

    # 19. screenshot listed in the manifest but never delivered
    d = evidence_dir("missingpng")
    write_manifest(os.path.join(tmp, "missingpng", "manifest.json"),
                   os.path.join(d, "device-pulled"), ["main-api34.png"])
    case("19 screenshot missing although listed", FAIL,
         visual_args(d, os.path.join(tmp, "missingpng", "manifest.json")))

    # 20. only a runner-side capture exists: not device evidence
    d = evidence_dir("runneronly")
    light_ui_png(os.path.join(d, "runner-captures", "post-tests-api34.png"))
    write_manifest(os.path.join(tmp, "runneronly", "manifest.json"),
                   os.path.join(d, "device-pulled"), [])
    case("20 runner capture used instead of device screenshot", FAIL,
         visual_args(d, os.path.join(tmp, "runneronly", "manifest.json")))

    # 21. a runner capture copied into device-pulled is still not device evidence
    d = evidence_dir("copied")
    light_ui_png(os.path.join(d, "runner-captures", "post-tests-api34.png"))
    shutil.copyfile(os.path.join(d, "runner-captures", "post-tests-api34.png"),
                    os.path.join(d, "device-pulled", "main-api34.png"))
    write_manifest(os.path.join(tmp, "copied", "manifest.json"),
                   os.path.join(d, "device-pulled"), ["main-api34.png"])
    case("21 runner capture renamed into device-pulled", FAIL,
         visual_args(d, os.path.join(tmp, "copied", "manifest.json")))

    # 22. duplicates must not inflate the screenshot count
    d = os.path.join(tmp, "dupes", "screenshots")
    good = os.path.join(tmp, "dupes", "src.png")
    light_ui_png(good)
    os.makedirs(d, exist_ok=True)
    for name in ("main-api34.png", "main-api034.png", "copy-of-main-api34.png"):
        shutil.copyfile(good, os.path.join(d, name))
    case("22 three copies of one screenshot, min-files=3", FAIL,
         ["check-screenshots", "--dir", d, "--min-files", "3", "--min-bytes", "0"])

    # 23. three genuinely different screenshots satisfy min-files=3
    d = os.path.join(tmp, "distinct", "screenshots")
    os.makedirs(d, exist_ok=True)
    for i in range(3):
        light_ui_png(os.path.join(d, "main-api%d.png" % (30 + i)), shift=i * 5)
    case("23 three distinct screenshots accepted", PASS,
         ["check-screenshots", "--dir", d, "--min-files", "3", "--min-bytes", "0"])

    # 24. file changed after the manifest was written
    d = evidence_dir("altered")
    light_ui_png(os.path.join(d, "device-pulled", "main-api34.png"))
    man = os.path.join(tmp, "altered", "manifest.json")
    write_manifest(man, os.path.join(d, "device-pulled"), ["main-api34.png"])
    light_ui_png(os.path.join(d, "device-pulled", "main-api34.png"), shift=9)
    case("24 screenshot altered after capture", FAIL, visual_args(d, man))

    # 25. manifest bound to a different run
    d = evidence_dir("wrongrun")
    light_ui_png(os.path.join(d, "device-pulled", "main-api34.png"))
    man = os.path.join(tmp, "wrongrun", "manifest.json")
    write_manifest(man, os.path.join(d, "device-pulled"), ["main-api34.png"],
                   run_id="11111111111")
    case("25 manifest bound to another run id", FAIL, visual_args(d, man))

    # 26. manifest bound to a different commit
    d = evidence_dir("wrongsha")
    light_ui_png(os.path.join(d, "device-pulled", "main-api34.png"))
    man = os.path.join(tmp, "wrongsha", "manifest.json")
    write_manifest(man, os.path.join(d, "device-pulled"), ["main-api34.png"],
                   head_sha="0" * 40)
    case("26 manifest bound to another commit", FAIL, visual_args(d, man))

    # 27. manifest claims API 34 while the job (and file name) is API 26
    d = evidence_dir("wrongapi")
    light_ui_png(os.path.join(d, "device-pulled", "main-api34.png"))
    man = os.path.join(tmp, "wrongapi", "manifest.json")
    write_manifest(man, os.path.join(d, "device-pulled"), ["main-api34.png"])
    case("27 manifest/API mismatch", FAIL, visual_args(d, man, api="26"))

    # 28. screenshot must be bound to a testcase that actually ran
    d = evidence_dir("unbound")
    light_ui_png(os.path.join(d, "device-pulled", "main-api34.png"))
    man = os.path.join(tmp, "unbound", "manifest.json")
    write_manifest(man, os.path.join(d, "device-pulled"), ["main-api34.png"])
    xd = xml_with_test("unbound", name="someOtherTest")
    case("28 screenshot not tied to an executed test", FAIL,
         visual_args(d, man, xml_dir=xd))

    # 29. same screenshot, testcase present in the XML: accepted (control)
    d = evidence_dir("bound")
    light_ui_png(os.path.join(d, "device-pulled", "main-api34.png"))
    man = os.path.join(tmp, "bound", "manifest.json")
    write_manifest(man, os.path.join(d, "device-pulled"), ["main-api34.png"])
    xd = xml_with_test("bound")
    case("29 screenshot bound to executed test accepted", PASS,
         visual_args(d, man, xml_dir=xd))

    # ------------------------------------------------------------------ #
    # Signature gate (stub apksigner: rc 0 = signed, rc 1 = unsigned/invalid)
    # ------------------------------------------------------------------ #
    apk_signed = os.path.join(tmp, "apk", "test-signed.apk")
    apk_unsigned = os.path.join(tmp, "apk", "test-unsigned.apk")
    os.makedirs(os.path.dirname(apk_signed), exist_ok=True)
    open(apk_signed, "wb").write(b"PK\x03\x04signed-test-apk")
    open(apk_unsigned, "wb").write(b"PK\x03\x04unsigned-test-apk")
    apk_tampered = os.path.join(tmp, "apk", "test-tampered.apk")
    with open(apk_tampered, "wb") as fh:
        fh.write(b"PK\x03\x04tampered-test-apk")
    signer_ok = os.path.join(tmp, "apk", "apksigner-ok")
    signer_bad = os.path.join(tmp, "apk", "apksigner-bad")
    stub_apksigner(signer_ok, 0)
    stub_apksigner(signer_bad, 1)

    case("30 signed test APK accepted", PASS,
         ["check-apk", "--apk", apk_signed, "--expect", "signed",
          "--apksigner", signer_ok, "--report-dir", os.path.join(tmp, "apk", "reports")])

    case("31 unsigned APK rejected by the gate", FAIL,
         ["check-apk", "--apk", apk_unsigned, "--expect", "signed",
          "--apksigner", signer_bad])

    case("32 tampered APK rejected by the gate", FAIL,
         ["check-apk", "--apk", apk_tampered, "--expect", "signed",
          "--apksigner", signer_bad])

    case("33 unsigned APK classified as unsigned", PASS,
         ["check-apk", "--apk", apk_unsigned, "--expect", "unsigned",
          "--apksigner", signer_bad])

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

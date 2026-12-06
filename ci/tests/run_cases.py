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
crashes = []

# A Python traceback means the harness (or the verifier) blew up; it is not a verdict.
# Before this guard, such a crash exited 1 and was scored as "case correctly expected 1".
CRASH_MARKERS = ("Traceback (most recent call last)", "SyntaxError:",
                 "ModuleNotFoundError:", "NameError:", "IndentationError:")

_last_crash = [False]


def crashed(output):
    return any(marker in (output or "") for marker in CRASH_MARKERS)


def note_crash(where, output):
    if crashed(output):
        tail = (output or "").strip().splitlines()
        crashes.append((where, tail[-1] if tail else ""))
        return True
    return False


def run(args, env_extra=None):
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin")}
    if env_extra:
        env.update(env_extra)
    proc = subprocess.run([sys.executable, VERIFIER] + args, capture_output=True,
                          text=True, env=env)
    out = (proc.stdout + proc.stderr).strip()
    _last_crash[0] = note_crash("verifier " + " ".join(args[:2]), out)
    return proc.returncode, out


def junit(path, tests=0, failures=0, errors=0, skipped=0):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write('<?xml version="1.0" encoding="UTF-8"?>\n')
        fh.write('<testsuite name="SmokeTest" tests="%d" failures="%d" errors="%d" '
                 'skipped="%d" time="0.1">\n' % (tests, failures, errors, skipped))
        fh.write('  <testcase classname="SmokeTest" name="boots"/>\n')
        fh.write('</testsuite>\n')


def verdict_consistent(expectation, out):
    """The exit code must be accompanied by the matching verdict word.

    FAIL (1) must say FAIL:, BLOCKED (3) must say BLOCKED:, PASS (0) must say neither.
    Without this, "did not pass" and "crashed" and "blocked" are all indistinguishable.
    """
    text = out or ""
    if expectation == PASS:
        return "FAIL:" not in text and "BLOCKED:" not in text
    if expectation == FAIL:
        return "FAIL:" in text
    if expectation == BLOCKED:
        return "BLOCKED:" in text
    return True


def case(name, expectation, args, env_extra=None):
    code, out = run(args, env_extra)
    ok = code == expectation
    reason = ""
    if ok and _last_crash[0]:
        ok, reason = False, "python traceback -- crash, not a verdict"
    elif ok and not verdict_consistent(expectation, out):
        ok, reason = False, "exit code %d without the matching verdict word" % expectation
    if not ok and not reason:
        reason = (out.splitlines() or [""])[-1]
    results.append((name, expectation, code, ok, reason))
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


def stub_apksigner(path, mode):
    """Stub apksigner whose output mimics the messages the real tool prints.

    mode: "ok" (verifies), "unsigned" (no signature at all), "invalid"
    (signature present but it does not cover the file), "unknown" (a failure the
    classifier must refuse to interpret).
    """
    scripts = {
        "ok": ('echo "Verifies"\n'
               'echo "Verified using v2 scheme (APK Signature Scheme v2): true"\n'),
        "unsigned": ('echo "DOES NOT VERIFY"\n'
                     'echo "ERROR: Missing META-INF/MANIFEST.MF"\n'),
        "invalid": ('echo "DOES NOT VERIFY"\n'
                    'echo "ERROR: APK Signature Scheme v2 signature #1: digest of '
                    'contents does not match"\n'),
        "unknown": ('echo "DOES NOT VERIFY"\n'
                    'echo "ERROR: unexpected verifier condition 42"\n'),
    }
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("#!/bin/sh\n")
        fh.write(scripts[mode])
        fh.write("exit %d\n" % (0 if mode == "ok" else 1))
    os.chmod(path, 0o755)


def run_tool(script, args):
    proc = subprocess.run([sys.executable, script] + args, capture_output=True, text=True)
    out = (proc.stdout + proc.stderr).strip()
    note_crash("tool " + os.path.basename(script), out)
    return proc.returncode, out


def check(name, ok, detail=""):
    """Record an assertion verified in this process instead of via an exit code."""
    results.append((name, "assert", "ok" if ok else "bad", ok, detail))


def write_png_ex(path, width, height, colour_type, bit_depth, rows, palette=None):
    """Write a PNG in an arbitrary colour type / bit depth (no Pillow needed)."""
    body = [_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, bit_depth,
                                        colour_type, 0, 0, 0))]
    if palette is not None:
        body.append(_chunk(b"PLTE", palette))
    raw = bytearray()
    for row in rows:
        raw.append(0)  # filter type 0
        raw.extend(row)
    body.append(_chunk(b"IDAT", zlib.compress(bytes(raw), 6)))
    body.append(_chunk(b"IEND", b""))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(b"\x89PNG\r\n\x1a\n" + b"".join(body))


def palette_ui_png(path, bit_depth=8, width=320, height=480, blank=False,
                   palette_entries=None, index_range=None):
    """Indexed (colour type 3) screenshot: a palette plus index data."""
    entries = palette_entries if palette_entries is not None else (1 << bit_depth)
    span = index_range if index_range is not None else entries
    palette = bytearray()
    for i in range(entries):
        if i == 0:
            palette.extend((0, 0, 0))
        else:
            palette.extend(((i * 37) % 256, (i * 91) % 256, (i * 53) % 256))
    rows = []
    for y in range(height):
        indices = []
        for x in range(width):
            if blank:
                indices.append(0)
            elif y >= 40 and (y % 24) < 8 and 40 <= x < 280:
                indices.append(min(span, entries) - 1 if span <= entries else span - 1)
            else:
                indices.append(max(1, (y // 7 + x // 11) % span))
        if bit_depth == 8:
            rows.append(bytes(indices))
        else:
            per_byte = 8 // bit_depth
            packed = bytearray()
            for i in range(0, width, per_byte):
                byte = 0
                for j in range(per_byte):
                    byte = (byte << bit_depth) | (indices[i + j] if i + j < width else 0)
                packed.append(byte)
            rows.append(bytes(packed))
    write_png_ex(path, width, height, 3, bit_depth, rows, palette=bytes(palette))


def gray_alpha_png(path, blank=False, width=320, height=480):
    """Grayscale + alpha (colour type 4) screenshot."""
    rows = []
    for y in range(height):
        row = bytearray()
        for x in range(width):
            if blank:
                row.extend((0, 255))
            elif y >= 40 and (y % 24) < 8 and 40 <= x < 280:
                row.extend((240, 255))
            else:
                row.extend((16 + (x + y) % 9, 255))
        rows.append(bytes(row))
    write_png_ex(path, width, height, 4, 8, rows)


def gray16_png(path, width=320, height=480):
    """16-bit grayscale (colour type 0) screenshot."""
    rows = []
    for y in range(height):
        row = bytearray()
        for x in range(width):
            bright = y >= 40 and (y % 24) < 8 and 40 <= x < 280
            row.extend((245, 0) if bright else (12 + (x + y) % 5, 0))
        rows.append(bytes(row))
    write_png_ex(path, width, height, 0, 16, rows)


def build_apk(path, with_block=True, data=b"RESOURCES-TABLE-" * 8,
              entry="resources.arsc"):
    """Build a minimal but structurally real APK (one stored entry + CD + EOCD).

    With with_block=True an APK Signing Block sits between the entry data and the
    central directory, exactly where apksigner puts it.
    """
    name = entry.encode()
    crc = zlib.crc32(data) & 0xFFFFFFFF
    local = struct.pack("<IHHHHHIIIHH", 0x04034B50, 20, 0, 0, 0, 0, crc,
                        len(data), len(data), len(name), 0) + name + data
    block = b""
    if with_block:
        value = b"\x10" * 32
        pair = struct.pack("<QI", 4 + len(value), 0x7109871A) + value
        size = len(pair) + 8 + 16
        block = (struct.pack("<Q", size) + pair + struct.pack("<Q", size) +
                 b"APK Sig Block 42")
    cd = struct.pack("<IHHHHHHIIIHHHHHII", 0x02014B50, 20, 20, 0, 0, 0, 0, crc,
                     len(data), len(data), len(name), 0, 0, 0, 0, 0, 0) + name
    eocd = struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, 1, 1, len(cd),
                       len(local) + len(block), 0)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(local + block + cd + eocd)
    return {"block_size": len(block)}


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
    # Signature gate (stub apksigner whose messages mimic the real tool)
    apk_signed = os.path.join(tmp, "apk", "test-signed.apk")
    apk_unsigned = os.path.join(tmp, "apk", "test-unsigned.apk")
    os.makedirs(os.path.dirname(apk_signed), exist_ok=True)
    open(apk_signed, "wb").write(b"PK\x03\x04signed-test-apk")
    open(apk_unsigned, "wb").write(b"PK\x03\x04unsigned-test-apk")
    apk_tampered = os.path.join(tmp, "apk", "test-tampered.apk")
    with open(apk_tampered, "wb") as fh:
        fh.write(b"PK\x03\x04tampered-test-apk")
    signer_ok = os.path.join(tmp, "apk", "apksigner-ok")
    signer_unsigned = os.path.join(tmp, "apk", "apksigner-unsigned")
    signer_invalid = os.path.join(tmp, "apk", "apksigner-invalid")
    signer_unknown = os.path.join(tmp, "apk", "apksigner-unknown")
    stub_apksigner(signer_ok, "ok")
    stub_apksigner(signer_unsigned, "unsigned")
    stub_apksigner(signer_invalid, "invalid")
    stub_apksigner(signer_unknown, "unknown")

    case("30 signed test APK accepted", PASS,
         ["check-apk", "--apk", apk_signed, "--expect", "signed",
          "--apksigner", signer_ok, "--report-dir", os.path.join(tmp, "apk", "reports")])

    case("31 unsigned APK rejected by the gate", FAIL,
         ["check-apk", "--apk", apk_unsigned, "--expect", "signed",
          "--apksigner", signer_unsigned])

    case("32 tampered APK rejected by the gate", FAIL,
         ["check-apk", "--apk", apk_tampered, "--expect", "signed",
          "--apksigner", signer_invalid])

    case("33 genuinely unsigned APK classified as unsigned", PASS,
         ["check-apk", "--apk", apk_unsigned, "--expect", "unsigned",
          "--apksigner", signer_unsigned])

    # 34. the same gate must NOT call a digest mismatch "unsigned": case 33 in
    # the reviewed revision could not tell the two apart, because every non-zero
    # apksigner exit code became the single verdict "UNSIGNED/INVALID".
    case("34 digest mismatch classified as invalid, not unsigned", PASS,
         ["check-apk", "--apk", apk_tampered, "--expect", "invalid",
          "--apksigner", signer_invalid])

    case("35 digest mismatch is not accepted as unsigned", FAIL,
         ["check-apk", "--apk", apk_tampered, "--expect", "unsigned",
          "--apksigner", signer_invalid])

    case("36 unsigned APK is not accepted as invalid", FAIL,
         ["check-apk", "--apk", apk_unsigned, "--expect", "invalid",
          "--apksigner", signer_unsigned])

    case("37 uninterpretable apksigner output is NOT VERIFIED", PASS,
         ["check-apk", "--apk", apk_tampered, "--expect", "not-verified",
          "--apksigner", signer_unknown])

    case("38 uninterpretable output is not claimed as invalid", FAIL,
         ["check-apk", "--apk", apk_tampered, "--expect", "invalid",
          "--apksigner", signer_unknown])

    # ------------------------------------------------------------------ #
    # PNG colour types: indexed (3) and grayscale+alpha (4)
    # ------------------------------------------------------------------ #
    def visual_case(tag, writer, expect, filename="main-api34.png", api="34"):
        d = evidence_dir(tag)
        writer(os.path.join(d, "device-pulled", filename))
        man = os.path.join(tmp, tag, "manifest.json")
        write_manifest(man, os.path.join(d, "device-pulled"), [filename], api=api)
        case(tag, expect, visual_args(d, man, api=api))

    visual_case("39 indexed (colour type 3, 8-bit) screenshot accepted",
                lambda p: palette_ui_png(p, bit_depth=8), PASS)
    visual_case("40 indexed (colour type 3, 4-bit) screenshot accepted",
                lambda p: palette_ui_png(p, bit_depth=4), PASS)
    visual_case("41 fully black indexed screenshot rejected",
                lambda p: palette_ui_png(p, bit_depth=8, blank=True), FAIL)
    visual_case("42 indexed PNG without PLTE rejected",
                lambda p: write_png_ex(p, 320, 480, 3, 8,
                                       [bytes(320) for _ in range(480)],
                                       palette=None), FAIL)
    visual_case("43 indexed PNG with out-of-range palette index rejected",
                lambda p: palette_ui_png(p, bit_depth=8, palette_entries=4,
                                        index_range=17), FAIL)
    visual_case("44 grayscale+alpha (colour type 4) screenshot accepted",
                lambda p: gray_alpha_png(p), PASS)
    visual_case("45 fully black grayscale+alpha screenshot rejected",
                lambda p: gray_alpha_png(p, blank=True), FAIL)
    visual_case("46 16-bit grayscale (colour type 0) screenshot accepted",
                lambda p: gray16_png(p), PASS)

    # ------------------------------------------------------------------ #
    # Mandatory report artefacts: a failed/incomplete report must fail the job
    # ------------------------------------------------------------------ #
    def reports(tag, txt="report\n", js=None):
        d = os.path.join(tmp, "reports", tag)
        os.makedirs(d, exist_ok=True)
        if txt is not None:
            with open(os.path.join(d, "report.txt"), "w", encoding="utf-8") as fh:
                fh.write(txt)
        if js is not None:
            with open(os.path.join(d, "report.json"), "w", encoding="utf-8") as fh:
                fh.write(js)
        return d

    good_json = json.dumps({"results": {"signed_apk_accepted": True},
                            "tampered_apk": {"bytes_changed_total": 1},
                            "production_signing_verified": False})

    case("47 missing report.json fails the job", FAIL,
         ["check-report-files", "--dir", reports("nojson", js=None),
          "--require", "report.txt", "--require", "report.json"])

    case("48 zero-byte report.json fails the job", FAIL,
         ["check-report-files", "--dir", reports("emptyjson", js=""),
          "--require", "report.txt", "--require", "report.json"])

    case("49 malformed report.json fails the job", FAIL,
         ["check-report-files", "--dir", reports("badjson", js='{"results": '),
          "--require", "report.txt", "--require", "report.json"])

    case("50 empty report.txt fails the job", FAIL,
         ["check-report-files", "--dir", reports("emptytxt", txt="   \n", js=good_json),
          "--require", "report.txt", "--require", "report.json"])

    case("51 complete reports with required keys pass", PASS,
         ["check-report-files", "--dir", reports("good", js=good_json),
          "--require", "report.txt", "--require", "report.json",
          "--json-require", "results", "--json-require", "tampered_apk",
          "--json-false", "production_signing_verified"])

    case("52 report missing a required key fails the job", FAIL,
         ["check-report-files", "--dir", reports("nokey", js=good_json),
          "--require", "report.json", "--json-require", "signature_verdicts"])

    case("53 report claiming a production signature fails the job", FAIL,
         ["check-report-files", "--dir", reports("claims", js=json.dumps(
             {"results": {}, "production_signing_verified": True})),
          "--require", "report.json", "--json-false", "production_signing_verified"])

    # ------------------------------------------------------------------ #
    # Tamper tool: keep the signing block, change exactly one byte
    # ------------------------------------------------------------------ #
    TAMPER = os.path.join(os.path.dirname(HERE), "tamper_apk.py")
    apk_block = os.path.join(tmp, "realtamper", "signed.apk")
    build_apk(apk_block, with_block=True)
    tampered_out = os.path.join(tmp, "realtamper", "tampered.apk")
    tamper_manifest = os.path.join(tmp, "realtamper", "tamper.json")
    rc, out = run_tool(TAMPER, ["--src", apk_block, "--dst", tampered_out,
                                "--manifest", tamper_manifest])
    check("54 tamper tool succeeds on an APK that has a signing block", rc == 0,
          out[-300:])
    if rc == 0:
        before = open(apk_block, "rb").read()
        after = open(tampered_out, "rb").read()
        man = json.load(open(tamper_manifest))
        diff = [k for k, (a, b) in enumerate(zip(before, after)) if a != b]
        check("55 tamper keeps the APK length identical", len(before) == len(after))
        check("56 tamper changes exactly one byte",
              diff == [man["tampered_file_offset"]] and man["bytes_changed_total"] == 1,
              "diff=%d" % len(diff))
        b_start = man["signing_block_offset_before"]
        b_len = man["signing_block_size"] + 8
        check("57 tamper leaves the signing block byte-identical",
              after[b_start:b_start + b_len] == before[b_start:b_start + b_len],
              "block=%d bytes at %d" % (b_len, b_start))
        check("58 tamper leaves the central directory byte-identical",
              after[man["central_directory_offset"]:] ==
              before[man["central_directory_offset"]:])
        check("59 tamper manifest records block present before and after",
              man["signing_block_present_before"] is True and
              man["signing_block_present_after"] is True and
              man["central_directory_unchanged"] is True)
        rc2, out2 = run_tool(TAMPER, ["--src", tampered_out,
                                      "--require-block", "present"])
        check("60 tampered APK still parses as carrying a signing block",
              rc2 == 0, out2[-200:])

    no_block_apk = os.path.join(tmp, "realtamper", "unsigned.apk")
    build_apk(no_block_apk, with_block=False)
    rc3, out3 = run_tool(TAMPER, ["--src", no_block_apk, "--dst",
                                  os.path.join(tmp, "realtamper", "nope.apk")])
    check("61 tamper refuses an APK without a signing block", rc3 == 1, out3[-200:])

    # 62. the reviewed revision's approach: re-zipping with python zipfile drops
    # the signing block, which is why "apksigner rejected it" proved nothing.
    import zipfile
    rewritten = os.path.join(tmp, "realtamper", "rewritten.apk")
    with zipfile.ZipFile(apk_block) as zin:
        with zipfile.ZipFile(rewritten, "w", zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                zout.writestr(item, zin.read(item.filename))
    rc4, out4 = run_tool(TAMPER, ["--src", rewritten, "--require-block", "present"])
    check("62 zipfile re-zip loses the signing block (the old bug)", rc4 == 1,
          out4[-200:])

    rc5, out5 = run_tool(TAMPER, ["--src", no_block_apk,
                                  "--require-block", "absent"])
    check("63 unsigned sample verified as having no signing block", rc5 == 0,
          out5[-200:])

    # ------------------------------------------------------------------ #
    # signature_selftest.sh: a failed mandatory output must fail the job
    # ------------------------------------------------------------------ #
    SELFTEST = os.path.join(os.path.dirname(HERE), "signature_selftest.sh")
    with open(SELFTEST, encoding="utf-8") as fh:
        sh = fh.read()
    lines = sh.splitlines()

    check("64 selftest aborts on the first failure (set -euo pipefail)",
          "set -euo pipefail" in sh)

    def last(needle):
        hits = [k for k, line in enumerate(lines) if needle in line]
        return hits[-1] if hits else -1

    passed_at = last('echo "signature selftest PASSED')
    validate_at = last("check-report-files")
    check("65 PASSED is printed only after check-report-files validated the reports",
          0 < validate_at < passed_at, "validate=%d passed=%d" % (validate_at, passed_at))
    tail_after = "\n".join(lines[passed_at:]) if passed_at >= 0 else ""
    check("66 no failure path after PASSED (no trailing exit 0 mask)",
          "exit 1" not in tail_after and tail_after.strip().endswith("exit 0"))

    guarded = []
    for k, line in enumerate(lines):
        if line.strip().startswith('} > "$OUT/report.txt"') or line.strip() == 'require_file "$OUT/report.json"':
            nxt = lines[k + 1] if k + 1 < len(lines) else ""
            guarded.append('require_file "$OUT/report' in nxt or 'require_file "$OUT/report' in line)
    check("67 every mandatory report write is followed by require_file",
          len(guarded) >= 2 and all(guarded), "checked=%d" % len(guarded))

    check("68 missing mandatory output aborts instead of warning",
          "mandatory output is missing" in sh and "mandatory output is empty" in sh)

    # ------------------------------------------------------------------ #
    # new verdict modes: "any" records, "tampered" means "must not verify"
    # ------------------------------------------------------------------ #
    d = os.path.join(tmp, "modes")
    os.makedirs(d, exist_ok=True)
    signer_ok = os.path.join(tmp, "signer-ok.sh")
    signer_unsigned = os.path.join(tmp, "signer-unsigned.sh")
    signer_invalid = os.path.join(tmp, "signer-invalid.sh")
    stub_apksigner(signer_ok, "ok")
    stub_apksigner(signer_unsigned, "unsigned")
    stub_apksigner(signer_invalid, "invalid")
    stub_apksigner(os.path.join(tmp, "signer-unknown.sh"), "unknown")
    plain_apk = os.path.join(d, "plain.apk")
    build_apk(plain_apk)

    case("69 --expect any records an unsigned APK without asserting", PASS,
         ["check-apk", "--apk", plain_apk, "--expect", "any",
          "--apksigner", signer_unsigned, "--report-dir", os.path.join(d, "any")])

    case("70 --expect tampered rejects a correctly signed APK", FAIL,
         ["check-apk", "--apk", plain_apk, "--expect", "tampered",
          "--apksigner", signer_ok, "--report-dir", os.path.join(d, "t-signed")])

    case("71 --expect tampered accepts a digest mismatch", PASS,
         ["check-apk", "--apk", plain_apk, "--expect", "tampered",
          "--apksigner", signer_invalid, "--report-dir", os.path.join(d, "t-invalid")])

    case("72 --expect tampered rejects an uninterpretable verdict", FAIL,
         ["check-apk", "--apk", plain_apk, "--expect", "tampered",
          "--apksigner", os.path.join(tmp, "signer-unknown.sh"),
          "--report-dir", os.path.join(d, "t-unknown")])

    # ------------------------------------------------------------------ #
    # tamper proof: the signing block must still be there after the edit
    # ------------------------------------------------------------------ #
    tb = os.path.join(tmp, "tamper")
    os.makedirs(tb, exist_ok=True)
    tamper = os.path.join(os.path.dirname(HERE), "tamper_apk.py")
    src = os.path.join(tb, "test-signed.apk")
    dst = os.path.join(tb, "test-tampered.apk")
    man = os.path.join(tb, "tamper-manifest.json")
    build_apk(src)
    rc, out = run_tool(tamper, ["--src", src, "--dst", dst, "--manifest", man])
    check("73 tamper tool keeps the APK Signing Block", rc == 0 and "signing block" in out,
          out[-200:])

    case("74 check-tamper-manifest accepts a preserved signing block", PASS,
         ["check-tamper-manifest", "--manifest", man, "--apk", dst])

    # a real APK rebuilt by python zipfile loses the block; the tool must refuse
    nob = os.path.join(tb, "no-block.apk")
    build_apk(nob, with_block=False)
    rc_nob, out_nob = run_tool(tamper, ["--src", nob, "--dst", os.path.join(tb, "x.apk"),
                                        "--manifest", os.path.join(tb, "x.json")])
    check("75 tamper tool refuses an APK without a signing block",
          rc_nob != 0 and "signing block" in out_nob.lower(), out_nob[-200:])

    with open(man, encoding="utf-8") as fh:
        good = json.load(fh)

    def variant(**changes):
        doc = dict(good)
        doc.update(changes)
        tag = "_".join("%s-%s" % (k, type(v).__name__) for k, v in sorted(changes.items()))
        p = os.path.join(tb, "m-%s.json" % tag)
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        return p

    case("76 check-tamper-manifest rejects a wrong APK hash", FAIL,
         ["check-tamper-manifest", "--manifest",
          variant(tampered_sha256="0" * 64), "--apk", dst])

    case("77 check-tamper-manifest rejects more than one changed byte", FAIL,
         ["check-tamper-manifest", "--manifest",
          variant(bytes_changed_total=2), "--apk", dst])

    case("78 check-tamper-manifest rejects a destroyed block claim", FAIL,
         ["check-tamper-manifest", "--manifest",
          variant(signing_block_present_after=False), "--apk", dst])

    case("79 check-tamper-manifest rejects a missing key", FAIL,
         ["check-tamper-manifest", "--manifest",
          variant(signing_block_schemes=[]), "--apk", dst])

    # ------------------------------------------------------------------ #
    # report keys are scoped per file, so one file cannot satisfy another
    # ------------------------------------------------------------------ #
    rd = os.path.join(tmp, "scoped")
    os.makedirs(rd, exist_ok=True)
    with open(os.path.join(rd, "report.json"), "w", encoding="utf-8") as fh:
        json.dump({"results": {}, "production_signing_verified": False}, fh)
    with open(os.path.join(rd, "tamper-manifest.json"), "w", encoding="utf-8") as fh:
        json.dump({"entry": "resources.arsc"}, fh)

    case("80 scoped key passes when the named file carries it", PASS,
         ["check-report-files", "--dir", rd, "--require", "report.json",
          "--require", "tamper-manifest.json",
          "--json-key", "report.json:results",
          "--json-false-key", "report.json:production_signing_verified"])

    case("81 scoped key fails when only another file carries it", FAIL,
         ["check-report-files", "--dir", rd, "--require", "report.json",
          "--require", "tamper-manifest.json",
          "--json-key", "tamper-manifest.json:results"])

    case("82 malformed key spec is rejected", FAIL,
         ["check-report-files", "--dir", rd, "--require", "report.json",
          "--json-key", "results"])

    # ------------------------------------------------------------------ #
    # the selftest may not assert "rejected" by exit code alone
    # ------------------------------------------------------------------ #
    q = chr(34)
    by_exit_only = (q + " 1 signed" in sh) and (
        "test-unsigned.apk" + q + "  1 signed" in sh
        or "test-tampered.apk" + q + "  1 signed" in sh)
    check("83 broken samples are no longer asserted by exit code with --expect signed",
          not by_exit_only, "unsigned/tampered must be asserted on the verdict")

    check("84 the unsigned sample is asserted with --expect unsigned",
          'expect_rc "unsigned_classified" "$OUT/test-unsigned.apk" 0 unsigned' in sh)

    check("85 the tampered sample is asserted with --expect tampered (INVALID required)",
          'expect_rc "tampered_rejected"   "$OUT/test-tampered.apk" 0 tampered' in sh)

    shutil.rmtree(tmp, ignore_errors=True)

    # 86-   targeted regression cases for the hardening fixes
    # ------------------------------------------------------------------ #
    reg = os.path.join(tmp, "regression")
    os.makedirs(reg, exist_ok=True)
    WF = os.path.join(os.path.dirname(os.path.dirname(HERE)), ".github", "workflows",
                      "android-ci.yml")
    GITENV = {"GITHUB_SHA": SHA, "GITHUB_RUN_ID": RUN_ID, "GITHUB_RUN_ATTEMPT": "1",
              "GITHUB_WORKFLOW_REF": "baroisaac18-hub/marvis-android-ci-fixture/"
                                     ".github/workflows/android-ci.yml@refs/heads/hardening"}

    # ---- T1: a crash is not a verdict --------------------------------- #
    unit_dir = os.path.join(reg, "unit")
    junit(os.path.join(unit_dir, "TEST-unit.xml"), tests=1)
    boom = os.path.join(reg, "boom-verifier.py")
    with open(boom, "w", encoding="utf-8") as fh:
        fh.write("raise RuntimeError('boom')\n")
    quiet = os.path.join(reg, "quiet-verifier.py")
    with open(quiet, "w", encoding="utf-8") as fh:
        fh.write("import sys\nsys.exit(1)\n")

    def probe_expectation(verifier, expectation, args):
        """Score one hypothetical case without recording it in the suite."""
        saved = globals()["VERIFIER"]
        globals()["VERIFIER"] = verifier
        code, out = run(args)
        ok = (code == expectation and not _last_crash[0]
              and verdict_consistent(expectation, out))
        globals()["VERIFIER"] = saved
        del crashes[:]
        return ok, code

    probe_args = ["check-tests", "--dir", unit_dir, "--min-tests", "1"]
    ok, code = probe_expectation(boom, FAIL, probe_args)
    check("R01 a crashing verifier cannot satisfy a negative case", code == FAIL and not ok,
          "exit %r from a traceback was scored as a legitimate rejection" % code)
    ok, code = probe_expectation(quiet, FAIL, probe_args)
    check("R02 exit 1 without a FAIL verdict is not a rejection", code == FAIL and not ok,
          "a silent exit 1 was scored as a rejection")

    # ---- T2/T9/T10: gate vocabulary, cert pin, APK binding ------------ #
    art = os.path.join(reg, "artifacts")
    rel_apk = os.path.join(art, "release", "app-release.apk")
    os.makedirs(os.path.dirname(rel_apk), exist_ok=True)
    with open(rel_apk, "wb") as fh:
        fh.write(b"PK\x03\x04release-candidate" + b"x" * 64)
    apk_sha = sha256(rel_apk)
    pin = "ab" * 32
    gate = ["check-gate", "--ref", "refs/heads/main", "--artifacts", art,
            "--apk-sha256", apk_sha]

    case("R03 a production ref with NOT CHECKED signature is BLOCKED, not green", BLOCKED,
         ["check-gate", "--signature-status", "NOT CHECKED (release job not run)",
          "--selftest-status", "VERIFIED"] + gate[1:])
    case("R04 a production ref with an UNSIGNED APK fails the gate", FAIL,
         ["check-gate", "--signature-status", "UNSIGNED",
          "--selftest-status", "VERIFIED"] + gate[1:])
    case("R05 a production ref with an INVALID APK fails the gate", FAIL,
         ["check-gate", "--signature-status", "INVALID",
          "--selftest-status", "VERIFIED"] + gate[1:])
    case("R06 an unavailable apksigner is BLOCKED, never green", BLOCKED,
         ["check-gate", "--signature-status", "BLOCKED (apksigner unavailable)",
          "--selftest-status", "VERIFIED"] + gate[1:])
    case("R07 VERIFIED without a pinned certificate is BLOCKED on a tag", BLOCKED,
         ["check-gate", "--signature-status", "VERIFIED (certificate not pinned)",
          "--selftest-status", "VERIFIED", "--ref", "refs/tags/v1.2.3",
          "--artifacts", art, "--apk-sha256", apk_sha])
    case("R08 VERIFIED without a passing signature selftest is BLOCKED", BLOCKED,
         ["check-gate", "--signature-status", "VERIFIED",
          "--selftest-status", "NOT CHECKED (selftest job not run)"] + gate[1:])
    case("R09 VERIFIED with no recorded certificate is BLOCKED, not green", BLOCKED,
         ["check-gate", "--signature-status", "VERIFIED", "--selftest-status", "VERIFIED",
          "--expect-cert-sha256", pin] + gate[1:])
    case("R10 a signer certificate that does not match the pin fails the gate", FAIL,
         ["check-gate", "--signature-status", "VERIFIED", "--selftest-status", "VERIFIED",
          "--expect-cert-sha256", pin, "--cert-sha256", "cd" * 32] + gate[1:])
    case("R11 VERIFIED + selftest + pinned cert + bound APK passes", PASS,
         ["check-gate", "--signature-status", "VERIFIED", "--selftest-status", "VERIFIED",
          "--expect-cert-sha256", pin, "--cert-sha256", pin] + gate[1:])
    case("R12 an APK hash that is not in the artifacts fails the gate", FAIL,
         ["check-gate", "--signature-status", "VERIFIED", "--selftest-status", "VERIFIED",
          "--apk-sha256", "0" * 64, "--ref", "refs/heads/main", "--artifacts", art])
    case("R37 a throw-away test key is never accepted as a production signature", BLOCKED,
         ["check-gate", "--signature-status", "VERIFIED",
          "--selftest-status", "TEST KEY VERIFIED (not production)",
          "--expect-cert-sha256", pin, "--cert-sha256", pin] + gate[1:])
    case("R38 the test-key selftest gets its own status class, not VERIFIED", PASS,
         ["check-gate", "--ref", "refs/heads/hardening/android-ci-d1-d7",
          "--signature-status", "NOT CHECKED (release job not run)",
          "--selftest-status", "TEST KEY VERIFIED (not production)"],
         env_extra=GITENV)
    case("R13 a feature branch reports NOT CHECKED without failing", PASS,
         ["check-gate", "--ref", "refs/heads/hardening/android-ci-d1-d7",
          "--signature-status", "NOT CHECKED (release job not run)",
          "--selftest-status", "NOT CHECKED (selftest job not run)",
          "--artifacts", art, "--apk-sha256", apk_sha])

    # ---- T4: JUnit XML bound to commit and run ------------------------ #
    coll = os.path.join(reg, "collected")
    case("R14 collect records commit sha, run id and per-file sha256", PASS,
         ["collect", "--dest", coll, "--label", "unit",
          "--pattern", os.path.join(unit_dir, "*.xml"), "--min-files", "1"],
         env_extra=GITENV)
    case("R15 collected XML passes when bound to the expected sha and run", PASS,
         ["check-tests", "--dir", coll, "--min-tests", "1", "--require-manifest",
          "--expect-sha", SHA, "--expect-run-id", RUN_ID])
    case("R16 collected XML from another commit is rejected", FAIL,
         ["check-tests", "--dir", coll, "--min-tests", "1",
          "--expect-sha", "0" * 40])
    case("R17 collected XML from another run id is rejected", FAIL,
         ["check-tests", "--dir", coll, "--min-tests", "1",
          "--expect-run-id", "99999999"])
    coll_nb = os.path.join(reg, "collected-unbound")
    case("R18 collect without CI variables is refused (no unbound evidence)", FAIL,
         ["collect", "--dest", coll_nb, "--label", "unit",
          "--pattern", os.path.join(unit_dir, "*.xml"), "--min-files", "1"])
    case("R19 unbound XML cannot satisfy an expected sha", FAIL,
         ["check-tests", "--dir", coll_nb, "--min-tests", "1",
          "--expect-sha", SHA])
    coll_edit = os.path.join(reg, "collected-edited")
    os.makedirs(coll_edit, exist_ok=True)
    with open(os.path.join(coll, "collect-manifest.json"), encoding="utf-8") as fh:
        man_doc = json.load(fh)
    src_xml = man_doc["copied"][0]["dest"]
    rel_xml = os.path.relpath(src_xml, coll)
    with open(src_xml, encoding="utf-8") as fh:
        body = fh.read()
    edited_xml = os.path.join(coll_edit, rel_xml)
    os.makedirs(os.path.dirname(edited_xml), exist_ok=True)
    with open(edited_xml, "w", encoding="utf-8") as fh:
        fh.write(body + "\n<!-- edited after collection -->\n")
    man_doc["head_sha"] = SHA
    man_doc["run_id"] = RUN_ID
    for entry in man_doc.get("copied", []):
        entry["dest"] = os.path.join(coll_edit, os.path.relpath(entry["dest"], coll))
    with open(os.path.join(coll_edit, "collect-manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(man_doc, fh, indent=2)
    case("R20 XML edited after collection no longer matches its manifest", FAIL,
         ["check-tests", "--dir", coll_edit, "--min-tests", "1",
          "--require-manifest", "--expect-sha", SHA])
    malformed = os.path.join(reg, "malformed")
    os.makedirs(malformed, exist_ok=True)
    with open(os.path.join(malformed, "TEST-bad.xml"), "w", encoding="utf-8") as fh:
        fh.write("<testsuite><testcase></testsuite>")
    case("R21 malformed JUnit XML is rejected instead of counted", FAIL,
         ["check-tests", "--dir", malformed, "--min-tests", "1"])

    # ---- T3: per-API artifact trees must not collide ------------------ #
    layout = os.path.join(reg, "layout")
    for api in ("26", "34"):
        root = os.path.join(layout, "api" + api)
        xml_path = os.path.join(root, "androidTest", "TEST-emulator-5554 - %s-_app-.xml"
                                % ("8.0.0" if api == "26" else "14"))
        junit(xml_path, tests=1)
        # The two API runs must not produce byte-identical evidence; a real run embeds the
        # device fingerprint, so the fixture does the same and the duplicate check stays honest.
        with open(xml_path, "a", encoding="utf-8") as fh:
            fh.write("<!-- device: sdk=%s -->\n" % api)
        write_png(os.path.join(root, "screenshots", "device-pulled", "main-api" + api + ".png"),
                  320, 480, lambda x, y: (10, 20, 30))
        os.makedirs(os.path.join(root, "manifests"), exist_ok=True)
        with open(os.path.join(root, "manifests", "screenshot-api" + api + ".json"), "w",
                  encoding="utf-8") as fh:
            json.dump({"api_level": int(api)}, fh)
    case("R22 per-API artifact trees are accepted side by side", PASS,
         ["check-layout", "--dir", layout, "--expect-api", "26", "--expect-api", "34"])
    flat = os.path.join(reg, "flat")
    os.makedirs(os.path.join(flat, "androidTest"), exist_ok=True)
    junit(os.path.join(flat, "androidTest", "TEST-x.xml"), tests=1)
    case("R23 a flattened androidTest tree is rejected (the real collision)", FAIL,
         ["check-layout", "--dir", flat, "--expect-api", "26"])

    # ---- T5: duplicate screenshots are not extra evidence ------------- #
    dup = os.path.join(reg, "dup")
    junit(os.path.join(dup, "unit", "TEST-u.xml"), tests=1)
    shot_dir = os.path.join(dup, "api34", "screenshots")
    one = os.path.join(shot_dir, "device-pulled", "main-api34.png")
    write_png(one, 320, 480, lambda x, y: (12 + x % 40, 34, 56))
    os.makedirs(os.path.join(shot_dir, "runner-captures"), exist_ok=True)
    with open(one, "rb") as fh:
        same = fh.read()
    with open(os.path.join(shot_dir, "runner-captures", "post-tests-api34.png"), "wb") as fh:
        fh.write(same)
    case("R24 duplicate screenshots fail the summary when required", FAIL,
         ["summary", "--artifacts", dup, "--out", os.path.join(reg, "s1.json"),
          "--require-screenshots", "--min-screenshots", "2", "--fail-on-duplicates"])
    case("R25 duplicates are reported (not fatal) when not required", PASS,
         ["summary", "--artifacts", dup, "--out", os.path.join(reg, "s2.json")],
         env_extra=GITENV)
    case("R26 an unbound summary is refused instead of published", FAIL,
         ["summary", "--artifacts", dup, "--out", os.path.join(reg, "s3.json")])

    # ---- T6: the central directory claim must be re-derivable --------- #
    tb2 = os.path.join(reg, "tamper2")
    os.makedirs(tb2, exist_ok=True)
    tamper = os.path.join(os.path.dirname(HERE), "tamper_apk.py")
    src2 = os.path.join(tb2, "signed.apk")
    dst2 = os.path.join(tb2, "tampered.apk")
    man2 = os.path.join(tb2, "tamper.json")
    build_apk(src2)
    rc, out = run_tool(tamper, ["--src", src2, "--dst", dst2, "--manifest", man2])
    check("R27 the tamper tool emits its own central directory digests", rc == 0,
          out[-200:])
    with open(man2, encoding="utf-8") as fh:
        lie = json.load(fh)
    lie["central_directory_sha256_after"] = "f" * 64
    lie_path = os.path.join(tb2, "tamper-lie.json")
    with open(lie_path, "w", encoding="utf-8") as fh:
        json.dump(lie, fh, indent=2)
    case("R28 a false central-directory claim is caught by re-derivation", FAIL,
         ["check-tamper-manifest", "--manifest", lie_path, "--apk", dst2])

    # ---- T7/T8: APK bytes and apksigner provenance -------------------- #
    plain = os.path.join(reg, "plain.apk")
    build_apk(plain)
    signer_ok = os.path.join(reg, "signer-ok.sh")
    stub_apksigner(signer_ok, "ok")
    case("R29 check-apk accepts the recorded APK sha256", PASS,
         ["check-apk", "--apk", plain, "--expect", "signed", "--apksigner", signer_ok,
          "--apk-sha256", sha256(plain),
          "--report-dir", os.path.join(reg, "apk-ok")])
    case("R30 check-apk rejects a recorded sha256 for another file", FAIL,
         ["check-apk", "--apk", plain, "--expect", "signed", "--apksigner", signer_ok,
          "--apk-sha256", "1" * 64,
          "--report-dir", os.path.join(reg, "apk-bad")])

    # ---- T7/T8 at the source level: what the scripts are allowed to do - #
    with open(WF, encoding="utf-8") as fh:
        wf_text = fh.read()
    check("R31 the workflow pins Build Tools instead of taking the newest",
          'build-tools/$BUILD_TOOLS_VERSION' in wf_text
          and 'sort -V | tail -n 1' not in wf_text,
          "apksigner would otherwise change silently between runs")
    check("R32 the workflow gate consumes the committed status vocabulary",
          "check-gate" in wf_text and "--signature-status \"$SIGNATURE_STATUS\"" in wf_text
          and "--expect-cert-sha256" in wf_text,
          "the release gate must read the recorded statuses, not a badge")
    check("R33 the workflow binds JUnit evidence to sha and run id",
          wf_text.count("--expect-sha \"$GITHUB_SHA\"") >= 3
          and wf_text.count("--expect-run-id \"$GITHUB_RUN_ID\"") >= 2,
          "check-tests must assert the commit and run, not only the file count")
    check("R34 the workflow proves the per-API trees did not collide",
          "check-layout" in wf_text and "ci-artifacts/api${{ matrix.api-level }}" in wf_text,
          "API 26 and API 34 must not share an artifact path")
    with open(os.path.join(os.path.dirname(HERE), "signature_selftest.sh"),
              encoding="utf-8") as fh:
        selftest_text = fh.read()
    check("R35 the selftest requires an explicit Build Tools version",
          "BUILD_TOOLS_VERSION" in selftest_text
          and "command -v apksigner" not in selftest_text,
          "a fallback apksigner makes the verdict unreproducible")
    check("R36 the selftest cross-checks the key certificate and APK digest",
          "cert-sha256" in selftest_text and "apk-sha256" in selftest_text,
          "the selftest would otherwise not prove which APK and which key were used")


    width = max(len(r[0]) for r in results)
    print("%-*s  %-8s %-8s %s" % (width, "case", "expect", "actual", "verdict"))
    failed = 0
    for name, expected, actual, ok, detail in results:
        print("%-*s  %-8s %-8s %s%s" % (width, name, expected, actual,
                                        "OK" if ok else "MISMATCH",
                                        "" if ok else "  <- " + detail))
        if not ok:
            failed += 1
    # ------------------------------------------------------------------ #
    if crashes:
        print("\nHARNESS CRASHES (%d) -- a traceback is not a verdict:" % len(crashes))
        for where, last in crashes:
            print("  %s -> %s" % (where, last))
    print("\ncases=%d matched=%d mismatched=%d crashes=%d"
          % (len(results), len(results) - failed, failed, len(crashes)))
    return 1 if (failed or crashes) else 0


if __name__ == "__main__":
    sys.exit(main())

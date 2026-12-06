#!/usr/bin/env python3
"""Evidence verifier + collector for android-ci (hardening D1/D2/D3/D5/D6).

Exit codes (stable contract, referenced by the workflow and by ci/tests):
    0  PASS
    1  FAIL      (evidence present but invalid / contradictory / unbound)
    3  BLOCKED   (required capability or tooling is missing)

No network access and no third-party dependencies: PNG decoding is implemented
here so that the visual gate can inspect pixel content instead of trusting a
file size or a PNG magic header.
"""
import argparse
import glob
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
import zlib

PASS, FAIL, BLOCKED = 0, 1, 3

PNG_SIG = b"\x89PNG\r\n\x1a\n"


def _fail(msg):
    print("FAIL: " + msg)
    sys.exit(FAIL)


def _blocked(msg):
    print("BLOCKED: " + msg)
    sys.exit(BLOCKED)


def sha256_file(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            block = fh.read(chunk)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def _xml_files(directory):
    if not os.path.isdir(directory):
        return []
    return sorted(p for p in glob.glob(os.path.join(directory, "**", "*.xml"), recursive=True)
                  if os.path.isfile(p))


def _png_files(directory):
    if not os.path.isdir(directory):
        return []
    return sorted(p for p in glob.glob(os.path.join(directory, "**", "*.png"), recursive=True)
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


def junit_testcases(paths):
    """Return [(classname, name)] for every <testcase> in the given XML files."""
    cases = []
    for p in paths:
        try:
            root = ET.parse(p).getroot()
        except Exception:  # noqa: BLE001 - invalid XML is handled by check-tests
            continue
        for tc in root.iter("testcase"):
            cases.append((tc.get("classname", "") or "", tc.get("name", "") or ""))
    return cases


# --------------------------------------------------------------------------- #
# Minimal PNG decoder (8-bit, non-interlaced, colour types 0/2/3/4/6).
# The gate must inspect pixels: byte size and the PNG signature are trivially
# forgeable and are therefore never treated as proof of visible content.
# --------------------------------------------------------------------------- #
PNG_COLOUR_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
PNG_ALLOWED_DEPTHS = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8),
                      4: (8, 16), 6: (8, 16)}


def decode_png(path):
    """Decode a non-interlaced PNG of colour type 0/2/3/4/6.

    Review finding: only 8-bit RGB / 8-bit gray were really handled, so colour
    type 3 (indexed) and colour type 4 (gray + alpha) images were reported as
    "not a decodable PNG" even though both are legitimate screenshots. Type 3 is
    expanded through PLTE and type 4 / 6 have their alpha channel dropped, so the
    caller always receives gray (channels == 1) or RGB (channels == 3) pixels.

    Returns (width, height, channels, pixels, meta); meta reports the original
    colour type and bit depth so a report can name the flavour that passed.
    """
    data = open(path, "rb").read()
    if not data.startswith(PNG_SIG):
        raise ValueError("missing PNG signature")
    pos = 8
    width = height = None
    bit_depth = colour_type = interlace = None
    idat = bytearray()
    palette = b""
    has_trns = False
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        kind = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if kind == b"IHDR":
            width, height, bit_depth, colour_type, _comp, _filt, interlace = \
                struct.unpack(">IIBBBBB", chunk)
        elif kind == b"PLTE":
            palette = chunk
        elif kind == b"tRNS":
            has_trns = True
        elif kind == b"IDAT":
            idat += chunk
        elif kind == b"IEND":
            break
    if width is None or height is None:
        raise ValueError("no IHDR chunk")
    if interlace != 0:
        raise ValueError("interlaced PNG is not supported by this checker")
    if colour_type not in PNG_COLOUR_CHANNELS:
        raise ValueError("unsupported colour type %r" % colour_type)
    if bit_depth not in PNG_ALLOWED_DEPTHS[colour_type]:
        raise ValueError("unsupported bit depth %r for colour type %r"
                         % (bit_depth, colour_type))
    if colour_type == 3 and not palette:
        raise ValueError("indexed PNG (colour type 3) has no PLTE palette chunk")
    if colour_type == 3 and len(palette) % 3:
        raise ValueError("PLTE palette length %d is not a multiple of 3" % len(palette))
    src_channels = PNG_COLOUR_CHANNELS[colour_type]
    bits_per_pixel = src_channels * bit_depth
    bpp = max(1, bits_per_pixel // 8)  # filter step: at least one byte
    stride = (width * bits_per_pixel + 7) // 8
    try:
        raw = zlib.decompress(bytes(idat))
    except zlib.error as exc:
        raise ValueError("IDAT stream is not a valid zlib stream: %s" % exc)
    if len(raw) < height * (stride + 1):
        raise ValueError("truncated pixel data (%d bytes for %dx%d)"
                         % (len(raw), width, height))
    out_channels = 1 if colour_type in (0, 4) else 3
    out = bytearray(height * width * out_channels)
    palette_rgb = [(palette[i], palette[i + 1], palette[i + 2])
                   for i in range(0, len(palette) - 2, 3)] if colour_type == 3 else []
    prev = bytearray(stride)
    p = 0
    for y in range(height):
        ftype = raw[p]
        p += 1
        line = bytearray(raw[p:p + stride])
        p += stride
        if ftype == 1:
            for i in range(bpp, stride):
                line[i] = (line[i] + line[i - bpp]) & 0xFF
        elif ftype == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 0xFF
        elif ftype == 3:
            for i in range(stride):
                left = line[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif ftype == 4:
            for i in range(stride):
                left = line[i - bpp] if i >= bpp else 0
                up = prev[i]
                upleft = prev[i - bpp] if i >= bpp else 0
                pa = abs(up - upleft)
                pb = abs(left - upleft)
                pc = abs(left + up - 2 * upleft)
                pred = left if (pa <= pb and pa <= pc) else (up if pb <= pc else upleft)
                line[i] = (line[i] + pred) & 0xFF
        elif ftype != 0:
            raise ValueError("unknown PNG filter type %d on row %d" % (ftype, y))
        row = y * width
        if colour_type == 0:
            if bit_depth == 8:
                out[row:row + width] = line[:width]
            elif bit_depth == 16:
                out[row:row + width] = line[0:2 * width:2]
            else:
                mask = (1 << bit_depth) - 1
                for x in range(width):
                    bit = x * bit_depth
                    value = (line[bit >> 3] >> (8 - bit_depth - (bit & 7))) & mask
                    out[row + x] = (value * 255) // mask
        elif colour_type == 2:
            if bit_depth == 8:
                out[row * 3:(row + width) * 3] = line[:width * 3]
            else:
                for x in range(width):
                    base = x * 6
                    out[(row + x) * 3:(row + x) * 3 + 3] = bytes(
                        (line[base], line[base + 2], line[base + 4]))
        elif colour_type == 3:
            if bit_depth == 8:
                indices = line[:width]
            else:
                mask = (1 << bit_depth) - 1
                indices = bytearray(width)
                for x in range(width):
                    bit = x * bit_depth
                    indices[x] = (line[bit >> 3] >> (8 - bit_depth - (bit & 7))) & mask
            for x in range(width):
                entry = indices[x]
                if entry >= len(palette_rgb):
                    raise ValueError("palette index %d is out of range (PLTE has %d "
                                     "entries)" % (entry, len(palette_rgb)))
                out[(row + x) * 3:(row + x) * 3 + 3] = bytes(palette_rgb[entry])
        elif colour_type == 4:
            if bit_depth == 8:
                out[row:row + width] = line[0:2 * width:2]
            else:
                out[row:row + width] = line[0:4 * width:4]
        else:  # colour_type == 6
            if bit_depth == 8:
                for x in range(width):
                    base = x * 4
                    out[(row + x) * 3:(row + x) * 3 + 3] = bytes(
                        (line[base], line[base + 1], line[base + 2]))
            else:
                for x in range(width):
                    base = x * 8
                    out[(row + x) * 3:(row + x) * 3 + 3] = bytes(
                        (line[base], line[base + 2], line[base + 4]))
        prev = line
    meta = {"colour_type": colour_type, "bit_depth": bit_depth,
            "palette_entries": len(palette_rgb), "trns": has_trns,
            "alpha_channel_dropped": colour_type in (4, 6)}
    return width, height, out_channels, bytes(out), meta


def image_stats(path):
    """Decode a PNG and measure whether it can plausibly be a rendered UI."""
    width, height, channels, pix, meta = decode_png(path)
    pixels = width * height
    step = max(1, pixels // 200000)  # subsample large screenshots
    lums = []
    colours = set()
    idx = 0
    while idx < pixels:
        base = idx * channels
        if channels == 1:
            r = g = b = pix[base]
        else:
            r, g, b = pix[base], pix[base + 1], pix[base + 2]
        lums.append((r * 299 + g * 587 + b * 114) // 1000)
        colours.add(((r >> 3) << 10) | ((g >> 3) << 5) | (b >> 3))
        idx += step
    ordered = sorted(lums)
    median = ordered[len(ordered) // 2]
    content = sum(1 for v in lums if abs(v - median) > 12) / float(len(lums))
    dark = sum(1 for v in lums if v <= 3) / float(len(lums))
    return {"width": width, "height": height, "channels": channels,
            "sampled_pixels": len(lums), "unique_colours": len(colours),
            "median_luminance": median, "content_ratio": round(content, 6),
            "near_black_ratio": round(dark, 6),
            "png_colour_type": meta["colour_type"],
            "png_bit_depth": meta["bit_depth"],
            "png_palette_entries": meta["palette_entries"],
            "png_alpha_dropped": meta["alpha_channel_dropped"]}


def _visual_problem(path, args):
    """Return a rejection reason for a single PNG, or None when it is acceptable.

    The rule is deliberately not "monochrome => reject". What is rejected is an
    image with no visible structure at all (fully flat / fully black / almost
    black noise), because the instrumentation test that produced it renders a
    real activity. A legitimate *dark* UI has a dark background but bright text
    and therefore plenty of structure, so it passes.
    """
    try:
        st = image_stats(path)
    except Exception as exc:  # noqa: BLE001 - reason is reported verbatim
        return "%s is not a decodable PNG: %s" % (os.path.basename(path), exc)
    if st["width"] < args.min_width or st["height"] < args.min_height:
        return ("%s is %dx%d, smaller than the minimum %dx%d for a device screenshot"
                % (os.path.basename(path), st["width"], st["height"],
                   args.min_width, args.min_height))
    if st["width"] * st["height"] > 40000000:
        return "%s is implausibly large (%dx%d)" % (os.path.basename(path), st["width"],
                                                    st["height"])
    if st["near_black_ratio"] > 0.999:
        return ("%s is effectively black (%.1f%% of pixels at luminance<=3)"
                % (os.path.basename(path), st["near_black_ratio"] * 100))
    if st["content_ratio"] < args.min_content_ratio and st["unique_colours"] < args.min_colours:
        return ("%s has no visible UI structure (content_ratio=%.4f < %.4f and only %d "
                "distinct colours < %d): a rendered activity cannot look like this"
                % (os.path.basename(path), st["content_ratio"], args.min_content_ratio,
                   st["unique_colours"], args.min_colours))
    return None


def png_inventory(root):
    """Total vs unique (by SHA-256) PNG inventory: duplicates are counted once."""
    files = []
    for p in _png_files(root):
        files.append({"path": p, "rel": os.path.relpath(p, root),
                      "bytes": os.path.getsize(p), "sha256": sha256_file(p)})
    seen, unique, duplicates = {}, [], []
    for item in files:
        if item["sha256"] in seen:
            duplicates.append({"sha256": item["sha256"], "path": item["path"],
                               "duplicate_of": seen[item["sha256"]]})
        else:
            seen[item["sha256"]] = item["path"]
            unique.append(item)
    return files, unique, duplicates


# --------------------------------------------------------------------------- #
# Sub-commands
# --------------------------------------------------------------------------- #
def cmd_collect(args):
    # Collected XML is only evidence if it says which commit and which run produced it.
    # Refusing here is the difference between "a file exists" and "this run passed".
    missing = [key for key in ("GITHUB_SHA", "GITHUB_RUN_ID") if not os.environ.get(key)]
    if missing:
        _fail("cannot bind collected evidence: %s unset (run this inside CI)"
              % "/".join(missing))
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
                copied.append({"source": src, "dest": dest, "size": size,
                               "sha256": sha256_file(dest)})
            except OSError as exc:
                skipped.append({"source": src, "reason": "copy failed: %s" % exc})
    os.makedirs(args.dest, exist_ok=True)
    # The manifest is what makes the XML traceable: which commit produced it, in which
    # run, and the exact bytes that were collected (so later edits are detectable).
    manifest = {"label": args.label, "copied_count": len(copied), "skipped_count": len(skipped),
                "head_sha": os.environ.get("GITHUB_SHA", ""),
                "run_id": os.environ.get("GITHUB_RUN_ID", ""),
                "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT", ""),
                "workflow_ref": os.environ.get("GITHUB_WORKFLOW_REF", ""),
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


def _norm_hex(value):
    """Normalise a hex digest / fingerprint so 'AA:BB' and 'aabb' compare equal."""
    return re.sub(r"[^0-9a-fA-F]", "", value or "").lower()


def _iter_files(directory, suffix=""):
    if not os.path.isdir(directory):
        return []
    out = []
    for root_dir, _dirs, names in os.walk(directory):
        for name in names:
            if suffix and not name.lower().endswith(suffix):
                continue
            path = os.path.join(root_dir, name)
            if os.path.isfile(path):
                out.append(path)
    return sorted(out)


def _xml_integrity(files):
    """Structural integrity of the JUnit set: malformed, miscounted or duplicated."""
    problems = []
    seen = {}
    for path in files:
        digest = sha256_file(path)
        if digest in seen:
            problems.append("%s is byte-identical to %s -- the same report counted twice"
                            % (path, seen[digest]))
        else:
            seen[digest] = path
        try:
            root = ET.parse(path).getroot()
        except Exception as exc:  # noqa: BLE001 - malformed evidence is a finding
            problems.append("%s is not well-formed XML: %s" % (path, exc))
            continue
        if root.tag != "testsuite":
            problems.append("%s root element is <%s>, not <testsuite>" % (path, root.tag))
            continue
        raw_tests = root.get("tests")
        try:
            declared = int(raw_tests)
        except (TypeError, ValueError):
            problems.append("%s declares tests=%r, which is not an integer"
                            % (path, raw_tests))
            continue
        cases = root.findall("testcase")
        if declared != len(cases):
            problems.append("%s declares tests=%d but contains %d <testcase> element(s)"
                            % (path, declared, len(cases)))
        if declared <= 0:
            problems.append("%s declares tests=%d -- an empty suite is not evidence"
                            % (path, declared))
    if len(files) > 1 and len(seen) == 1:
        problems.append("all %d XML file(s) are byte-identical -- one report was copied "
                        "to inflate the count" % len(files))
    return problems


def _manifests_under(directory):
    found = []
    for path in _iter_files(directory, "collect-manifest.json"):
        try:
            with open(path, encoding="utf-8") as fh:
                doc = json.load(fh)
        except Exception as exc:  # noqa: BLE001 - unreadable manifest is a finding
            found.append((path, {"__error__": str(exc)}))
            continue
        found.append((path, doc if isinstance(doc, dict) else {"__error__": "not an object"}))
    return found


def _binding_problems(directory, files, expect_sha, expect_run_id):
    """JUnit XML must be traceable to this commit and this run, not just present."""
    problems = []
    manifests = _manifests_under(directory)
    if not manifests:
        problems.append("no collect-manifest.json under %s -- the XML set is not bound to a "
                        "commit or a run" % directory)
        return problems
    listed = {}
    for path, doc in manifests:
        if "__error__" in doc:
            problems.append("%s is not a usable manifest: %s" % (path, doc["__error__"]))
            continue
        if expect_sha and doc.get("head_sha") != expect_sha:
            problems.append("%s records head_sha=%r, expected %r"
                            % (path, doc.get("head_sha"), expect_sha))
        if expect_run_id and str(doc.get("run_id")) != str(expect_run_id):
            problems.append("%s records run_id=%r, expected %r"
                            % (path, doc.get("run_id"), expect_run_id))
        for item in doc.get("copied") or []:
            dest = (item or {}).get("dest") or ""
            if dest:
                listed[os.path.abspath(dest)] = item.get("sha256") or ""
    for path in files:
        key = os.path.abspath(path)
        if key not in listed:
            problems.append("%s is not listed in any collect-manifest.json -- unbound "
                            "evidence" % path)
            continue
        recorded = listed[key]
        if recorded and recorded != sha256_file(path):
            problems.append("%s no longer matches the sha256 recorded at collection time"
                            % path)
    return problems


def classify_status(status):
    """Single source of truth for the signature status vocabulary used by CI."""
    text = (status or "").strip().lower()
    if not text or text.startswith("not checked"):
        return "NOT_CHECKED"
    if text.startswith("blocked"):
        return "BLOCKED"
    # A throw-away test key proves the signing path works, never the production
    # identity. It gets its own class so it cannot be silently reported as UNKNOWN
    # and can never be promoted to VERIFIED by accident.
    if "test key" in text and "verified" in text:
        return "TEST_KEY_ONLY"
    if "cert" in text and "mismatch" in text:
        return "CERT_MISMATCH"
    if text.startswith("unsigned"):
        return "UNSIGNED"
    if text.startswith("invalid"):
        return "INVALID"
    if text.startswith("verified") and "not pinned" in text:
        return "VERIFIED_UNPINNED"
    if text.startswith("verified"):
        return "VERIFIED"
    if text.startswith("failed"):
        return "FAILED"
    return "UNKNOWN"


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
    problems = _xml_integrity(files)
    if args.require_manifest or args.expect_sha or args.expect_run_id:
        problems.extend(_binding_problems(args.dir, files, args.expect_sha,
                                          args.expect_run_id))
    for problem in problems:
        print("  integrity: %s" % problem)
    if problems:
        _fail("%d integrity/binding problem(s) in %s -- malformed, duplicated or unbound "
              "evidence is not acceptable" % (len(problems), args.dir))
    if total["tests"] < args.min_tests:
        _fail("%d test(s) executed, required >= %d -- a green run must prove tests ran"
              % (total["tests"], args.min_tests))
    if total["failures"] + total["errors"] > 0:
        _fail("%d failure(s) + %d error(s) in JUnit XML"
              % (total["failures"], total["errors"]))
    print("bound to head_sha=%s run_id=%s (%d manifest file(s))"
          % (args.expect_sha or "(not asserted)", args.expect_run_id or "(not asserted)",
             len(_manifests_under(args.dir))))
    return PASS


def cmd_manifest(args):
    """Write the manifest that binds every screenshot to test, API level, commit and run."""
    sha = os.environ.get("GITHUB_SHA", "").strip()
    run_id = os.environ.get("GITHUB_RUN_ID", "").strip()
    wf_ref = os.environ.get("GITHUB_WORKFLOW_REF", "").strip()
    if len(sha) < 40 or not run_id.isdigit() or not wf_ref:
        _fail("cannot bind screenshots to a run: GITHUB_SHA/GITHUB_RUN_ID/GITHUB_WORKFLOW_REF "
              "missing or invalid (sha=%r run_id=%r)" % (sha, run_id))
    if not os.path.isdir(args.dir):
        _fail("device screenshot directory %s does not exist" % args.dir)
    pngs = sorted(p for p in os.listdir(args.dir) if p.lower().endswith(".png"))
    files = []
    for name in pngs:
        p = os.path.join(args.dir, name)
        if not os.path.isfile(p):
            continue
        files.append({"name": name, "bytes": os.path.getsize(p), "sha256": sha256_file(p)})
    manifest = {
        "head_sha": sha,
        "run_id": run_id,
        "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT", ""),
        "workflow_ref": wf_ref,
        "repository": os.environ.get("GITHUB_REPOSITORY", ""),
        "ref": os.environ.get("GITHUB_REF", ""),
        "api_level": int(args.api),
        "sdk_int": args.sdk_int or "",
        "serial": args.serial,
        "test_class": args.test_class,
        "test_method": args.test_method,
        "capture_api": "UiAutomation.takeScreenshot",
        "pulled_via": "run-as tar stream (adb exec-out)",
        "files": files,
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2)
    print("manifest %s: api=%s sha=%s run_id=%s files=%d"
          % (args.out, args.api, sha[:12], run_id, len(files)))
    for f in files:
        print("  %s %d bytes sha256=%s" % (f["name"], f["bytes"], f["sha256"][:16]))
    if not files:
        _fail("no PNG in %s -- nothing to bind, visual evidence is missing" % args.dir)
    return PASS


def cmd_check_visual(args):
    """Strong visual gate: device-pulled only, bound to test/API/SHA/run, pixel-checked."""
    base = args.dir
    if not os.path.isdir(base):
        _fail("screenshot directory %s does not exist" % base)
    expected_dir = os.path.join(base, args.require_subdir)
    if not os.path.isdir(expected_dir):
        _fail("no %s directory under %s: in-test capture or a runner-side screencap is not "
              "delivery of the device screenshot" % (args.require_subdir, base))

    runner_dir = os.path.join(base, "runner-captures")
    runner_shas = {sha256_file(p) for p in _png_files(runner_dir)} if os.path.isdir(runner_dir) else set()

    manifest_path = args.manifest or os.path.join(expected_dir, "manifest.json")
    if not os.path.isfile(manifest_path):
        _fail("no screenshot manifest at %s: PNGs that are not bound to a test, API level, "
              "commit and run are not acceptable visual evidence" % manifest_path)
    try:
        with open(manifest_path, encoding="utf-8") as fh:
            man = json.load(fh)
    except Exception as exc:  # noqa: BLE001
        _fail("screenshot manifest %s is not valid JSON: %s" % (manifest_path, exc))

    if man.get("head_sha") != args.expect_sha:
        _fail("screenshot manifest head_sha=%r does not match this commit %r"
              % (man.get("head_sha"), args.expect_sha))
    if str(man.get("run_id")) != str(args.expect_run_id):
        _fail("screenshot manifest run_id=%r does not match this run %r"
              % (man.get("run_id"), args.expect_run_id))
    if str(man.get("api_level")) != str(args.expect_api):
        _fail("screenshot manifest api_level=%r does not match matrix API %r"
              % (man.get("api_level"), args.expect_api))
    test_class = (man.get("test_class") or "").strip()
    test_method = (man.get("test_method") or "").strip()
    if not test_class or not test_method:
        _fail("screenshot manifest does not name the instrumentation test "
              "(test_class=%r test_method=%r)" % (test_class, test_method))
    if args.xml_dir:
        cases = junit_testcases(_xml_files(args.xml_dir))
        matched = [c for c in cases
                   if (c[0] == test_class or c[0].endswith("." + test_class) or
                       test_class.endswith("." + c[0])) and c[1] == test_method]
        if not matched:
            _fail("screenshot claims to come from %s#%s but no such <testcase> exists in %s "
                  "(cases seen: %s)" % (test_class, test_method, args.xml_dir,
                                        sorted({"%s#%s" % c for c in cases})[:8]))
        print("bound to executed test %s#%s" % (test_class, test_method))

    listed = man.get("files") or []
    if not listed:
        _fail("screenshot manifest lists no files -- there is no device screenshot to verify")
    accepted, problems = [], []
    for item in listed:
        name = item.get("name") or ""
        path = os.path.join(expected_dir, name)
        if not os.path.isfile(path):
            problems.append("%s is listed in the manifest but was not delivered" % name)
            continue
        if not re.match(r"^main-api\d+\.png$", name):
            problems.append("%s is not the file the instrumentation test writes "
                            "(expected main-api<SDK_INT>.png)" % name)
            continue
        api_in_name = int(re.search(r"api(\d+)", name).group(1))
        if str(api_in_name) != str(args.expect_api):
            problems.append("%s carries API level %s but this job ran API %s"
                            % (name, api_in_name, args.expect_api))
            continue
        if item.get("sha256") != sha256_file(path):
            problems.append("%s does not match the SHA-256 recorded in the manifest "
                            "(file was altered after capture)" % name)
            continue
        if item.get("sha256") in runner_shas:
            problems.append("%s is byte-identical to a runner-side screencap in "
                            "runner-captures: a host capture is standing in for the device "
                            "screenshot" % name)
            continue
        reason = _visual_problem(path, args)
        if reason:
            problems.append(reason)
            continue
        st = image_stats(path)
        print("  device screenshot %s %dx%d colours=%d content_ratio=%.4f near_black=%.4f "
              "png=colour_type_%d/%d-bit%s"
              % (name, st["width"], st["height"], st["unique_colours"],
                 st["content_ratio"], st["near_black_ratio"],
                 st["png_colour_type"], st["png_bit_depth"],
                 " (palette expanded)" if st["png_palette_entries"] else ""))
        accepted.append({"name": name, "sha256": item["sha256"], "stats": st})

    for name in sorted(set(os.listdir(expected_dir)) - {i.get("name") for i in listed}):
        if name.lower().endswith(".png"):
            print("  ignored (not in manifest, not counted): %s" % name)
    if os.path.isdir(runner_dir):
        print("  runner-captures present (%d png) but never counted as device evidence"
              % len(_png_files(runner_dir)))

    if problems:
        for p in problems:
            print("  rejected: %s" % p)
        _fail("%d problem(s) with the device screenshot evidence" % len(problems))

    unique = len({a["sha256"] for a in accepted})
    total = len(accepted)
    print("device screenshots: total=%d unique=%d" % (total, unique))
    if unique < args.min_files:
        _fail("%d unique device screenshot(s) < required %d (duplicate copies of one image "
              "must not inflate the count)" % (unique, args.min_files))
    print("visual evidence OK (%d unique device screenshot(s))" % unique)
    return PASS


def cmd_check_screenshots(args):
    """Legacy gate, now also pixel-checked. Kept for existing call sites/tests."""
    if not os.path.isdir(args.dir):
        _fail("screenshot directory %s does not exist" % args.dir)
    files, unique, duplicates = png_inventory(args.dir)
    if not files:
        _fail("no .png under %s -- visual evidence missing" % args.dir)
    for item in files:
        print("  png %8d bytes %s sha256=%s" % (item["bytes"], item["path"],
                                                item["sha256"][:16]))
    if duplicates:
        print("  %d duplicate PNG(s) counted once (same SHA-256)" % len(duplicates))
    bad = [i["path"] for i in files if i["bytes"] <= args.min_bytes]
    if bad:
        _fail("%d screenshot(s) <= %d bytes: %s" % (len(bad), args.min_bytes, bad[:5]))
    if len(unique) < args.min_files:
        _fail("%d unique screenshot(s), required >= %d (duplicates are not extra evidence)"
              % (len(unique), args.min_files))
    if args.require_subdir:
        target = os.path.join(args.dir, args.require_subdir)
        sub = [i for i in files if i["path"].startswith(target)]
        if not sub:
            _fail("screenshots pulled from the device into %s are missing "
                  "(in-test capture is not the same as artifact delivery)" % args.require_subdir)
        print("device-pulled screenshots: %d" % len(sub))
    for item in files:
        reason = _visual_problem(item["path"], args)
        if reason:
            _fail(reason)
    print("screenshots OK (%d file(s), %d unique)" % (len(files), len(unique)))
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


APK_VERDICTS = ("SIGNED", "UNSIGNED", "INVALID", "NOT VERIFIED")

# apksigner's exit code alone cannot tell "no signature at all" from "signature
# present but it does not cover what is in the file". These patterns are the
# only basis for the finer verdict; when nothing matches the verdict is
# explicitly NOT VERIFIED instead of guessing.
APK_UNSIGNED_PATTERNS = (
    r"missing\s+META-INF/MANIFEST\.MF",
    r"does not contain\s+META-INF/MANIFEST\.MF",
    r"\bAPK is not signed\b",
    r"\bnot signed at all\b",
    r"\bdoes not have a signature\b",
    r"\bno signatures found\b",
)
APK_INVALID_PATTERNS = (
    r"digest[^\n]*does not match",
    r"digest[^\n]*mismatch",
    r"integrity check failed",
    r"signature[^\n]*does not match",
    r"no such signature was found",
    r"signature is stripped",
    r"signature stripped",
    r"certificate[^\n]*does not match",
    r"signature verification failed",
    r"failed to verify",
    r"verification failed",
)


def _apksigner_version(signer):
    try:
        proc = subprocess.run([signer, "--version"], capture_output=True, text=True)
        return ((proc.stdout or "") + (proc.stderr or "")).strip().splitlines()[0][:64]
    except Exception:  # noqa: BLE001 - a missing version is reported, not fatal
        return "UNKNOWN"


def classify_apk(rc, raw):
    """Map (exit code, apksigner output) to an explicit verdict + reason.

    Review finding: every non-zero exit code used to be reported as
    "UNSIGNED/INVALID", so the report claimed a distinction it never made. The
    exit code still decides *signed vs not signed*; the finer unsigned/invalid
    split comes from the message text, and if the text matches nothing the
    verdict is NOT VERIFIED (an honest statement, not a green claim).
    """
    if rc == 0:
        return "SIGNED", "apksigner exited 0: the signature it checked verifies"
    for pattern in APK_UNSIGNED_PATTERNS:
        match = re.search(pattern, raw, re.IGNORECASE)
        if match:
            return "UNSIGNED", ("apksigner reported %r: there is no signature in the "
                                "file at all" % match.group(0).strip())
    for pattern in APK_INVALID_PATTERNS:
        match = re.search(pattern, raw, re.IGNORECASE)
        if match:
            return "INVALID", ("apksigner reported %r: a signature is present but it "
                               "does not match the file content" % match.group(0).strip())
    return "NOT VERIFIED", ("apksigner exited %d but its output does not say whether the "
                            "APK is unsigned or its signature is invalid" % rc)


def cmd_check_apk(args):
    """Classify an APK signature with apksigner and assert the expected verdict.

    Used by the test-key signature selftest: a signed test APK must be accepted,
    while an unsigned or tampered APK must be rejected by the same code path.
    """
    apk = args.apk
    if not os.path.isfile(apk):
        _fail("APK not found: %s" % apk)
    signer = args.apksigner or shutil.which("apksigner")
    if not signer or (not os.path.exists(signer) and shutil.which(signer) is None):
        _blocked("apksigner not found (%r) -- cannot verify APK signatures" % signer)
    proc = subprocess.run([signer, "verify", "--print-certs", apk],
                          capture_output=True, text=True)
    raw = ((proc.stdout or "") + (proc.stderr or "")).strip()
    verdict, reason = classify_apk(proc.returncode, raw)
    print("%s: apksigner rc=%d -> verdict=%s" % (os.path.basename(apk),
                                                 proc.returncode, verdict))
    print("  reason: %s" % reason)
    for line in raw.splitlines()[:12]:
        print("  " + line)
    if args.report_dir:
        os.makedirs(args.report_dir, exist_ok=True)
        stem = os.path.splitext(os.path.basename(apk))[0]
        with open(os.path.join(args.report_dir, "apksigner-%s.txt" % stem), "w",
                  encoding="utf-8") as fh:
            fh.write("apk=%s\nsha256=%s\napksigner=%s\napksigner_version=%s\nrc=%d\n"
                     "verdict=%s\ncert_sha256=%s\nreason=%s\n\n%s\n"
                     % (apk, sha256_file(apk), signer, _apksigner_version(signer),
                        proc.returncode, verdict,
                        _norm_hex((re.search(r"Signer #1 certificate SHA-256 digest:\\s*"
                                             r"([0-9a-fA-F:]+)", raw) or [None, ""])[1]),
                        reason, raw))
    if args.apk_sha256:
        actual_sha = sha256_file(apk)
        print("apk sha256=%s" % actual_sha)
        if _norm_hex(args.apk_sha256) != actual_sha:
            _fail("APK sha256 %s does not match the recorded %s -- the file that was "
                  "verified is not the file that was recorded"
                  % (actual_sha, _norm_hex(args.apk_sha256)))
        print("apk identity bound to sha256=%s" % actual_sha[:16])
    cert_digest = None
    cert_match = re.search(r"Signer #1 certificate SHA-256 digest:\s*([0-9a-fA-F:]+)", raw)
    if cert_match:
        cert_digest = _norm_hex(cert_match.group(1))
        print("signer certificate SHA-256=%s" % cert_digest)
    if args.cert_sha256:
        want_cert = _norm_hex(args.cert_sha256)
        if len(want_cert) != 64:
            _fail("--cert-sha256 %r is not a 32-byte SHA-256 fingerprint" % args.cert_sha256)
        if cert_digest is None:
            _fail("apksigner output carries no 'Signer #1 certificate SHA-256 digest' -- the "
                  "signer identity cannot be matched, so the signature is NOT VERIFIED")
        if cert_digest != want_cert:
            _fail("signer certificate SHA-256 %s does not match the pinned fingerprint %s"
                  % (cert_digest, want_cert))
        print("signer certificate matched the pinned fingerprint")
    if args.expect == "any":
        # Record only. Used for the evidence files: the semantics of a tampered
        # APK are "must not verify", not "must be rejected with this exact exit
        # code", and a pass-through run must not assert a verdict it did not ask for.
        print("signature recorded without assertion (%s)" % verdict)
        return PASS
    if args.expect == "tampered":
        # The tampered sample still contains a signature, so the only outcome
        # that proves detection is INVALID: apksigner names the digest mismatch.
        #   * SIGNED       -> the tamper was not detected at all;
        #   * UNSIGNED     -> the test destroyed the signing block, so "rejected"
        #                     proves nothing (this is the reviewed defect);
        #   * NOT VERIFIED -> the rejection reason cannot be named, and a job
        #                     may not go green on an unproven cause.
        if proc.returncode == 0 or verdict != "INVALID":
            _fail("tampered APK was not rejected on its signature: rc=%d verdict=%s (%s)"
                  % (proc.returncode, verdict, reason))
        print("tampered expectation met (rc=%d -> %s)" % (proc.returncode, verdict))
        return PASS
    want = {"signed": "SIGNED", "unsigned": "UNSIGNED", "invalid": "INVALID",
            "not-verified": "NOT VERIFIED"}[args.expect]
    if verdict != want:
        _fail("expected %s but apksigner classification is %s (%s) for %s"
              % (want, verdict, reason, os.path.basename(apk)))
    print("signature expectation met (%s -> %s)" % (args.expect, verdict))
    return PASS


def _json_path(doc, dotted):
    cur = doc
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return False, None
        cur = cur[part]
    return True, cur


def _split_spec(spec, problems):
    """Split a NAME:key argument; malformed specs become validation problems."""
    if ":" not in spec:
        problems.append("%r must look like FILE:dotted.key" % spec)
        return spec, ""
    name, key = spec.split(":", 1)
    return name, key


def cmd_check_report_files(args):
    """Fail when a mandatory report artefact is missing, empty or unparsable.

    Review finding: signature_selftest.sh runs without `set -e` in the reviewed
    revision, so a failure to write report.json / report.txt could still end
    with the script printing PASSED. This command is the last step of the job:
    if any required artefact is absent, zero bytes, invalid JSON or missing a
    required key, the step exits non-zero and the job cannot be green.
    """
    problems, docs = [], {}
    for name in args.require:
        path = os.path.join(args.dir, name)
        if not os.path.isfile(path):
            problems.append("missing mandatory report file: %s" % name)
            continue
        if os.path.getsize(path) == 0:
            problems.append("mandatory report file is empty: %s" % name)
            continue
        if name.lower().endswith(".json"):
            try:
                with open(path, encoding="utf-8") as fh:
                    docs[name] = json.load(fh)
            except Exception as exc:  # noqa: BLE001 - any parse error is fatal here
                problems.append("%s is not valid JSON: %s" % (name, exc))
        elif name.lower().endswith(".txt"):
            with open(path, encoding="utf-8", errors="replace") as fh:
                if not fh.read().strip():
                    problems.append("%s contains no text" % name)
    for name, doc in docs.items():
        for key in args.json_require:
            found, _value = _json_path(doc, key)
            if not found:
                problems.append("%s has no key %r" % (name, key))
        for key in args.json_false:
            found, value = _json_path(doc, key)
            if not found:
                problems.append("%s has no key %r to confirm it is false" % (name, key))
            elif value is not False:
                problems.append("%s claims %s=%r but this run may not claim that"
                                % (name, key, value))
    for spec in args.json_key:
        name, key = _split_spec(spec, problems)
        doc = docs.get(name)
        if doc is None:
            if name in args.require:
                problems.append("cannot check key %r: %s is not a JSON document" % (key, name))
            continue
        found, _value = _json_path(doc, key)
        if not found:
            problems.append("%s has no key %r" % (name, key))
    for spec in args.json_false_key:
        name, key = _split_spec(spec, problems)
        doc = docs.get(name)
        if doc is None:
            if name in args.require:
                problems.append("cannot check key %r: %s is not a JSON document" % (key, name))
            continue
        found, value = _json_path(doc, key)
        if not found:
            problems.append("%s has no key %r to confirm it is false" % (name, key))
        elif value is not False:
            problems.append("%s claims %s=%r but this run may not claim that"
                            % (name, key, value))
    if problems:
        for problem in problems:
            print("  report problem: %s" % problem)
        _fail("%d problem(s) with the mandatory report artefacts" % len(problems))
    print("mandatory report artefacts OK (%d file(s), %d json key(s) checked)"
          % (len(args.require), len(args.json_require)))
    return PASS


def _apk_zip_layout(blob):
    """Locate the End Of Central Directory record and its central directory."""
    end = len(blob)
    start = max(0, end - (0xFFFF + 22))
    pos = blob.rfind(b"PK\x05\x06", start)
    if pos < 0:
        raise ValueError("no EOCD record found")
    cd_size = struct.unpack("<I", blob[pos + 12:pos + 16])[0]
    cd_offset = struct.unpack("<I", blob[pos + 16:pos + 20])[0]
    if cd_offset + cd_size > end:
        raise ValueError("central directory %d+%d lies outside the %d byte file"
                         % (cd_offset, cd_size, end))
    return {"eocd_offset": pos, "cd_offset": cd_offset, "cd_size": cd_size}


def cmd_check_tamper_manifest(args):
    """Prove that the tampered APK still carries the APK Signing Block.

    The point of the tampered sample is "the signed content changed while the
    signature structure stayed in place". A zip rebuilt with python zipfile has
    no signing block at all, so apksigner rejects it as unsigned and the test
    proves nothing. This command reads the manifest written by
    ci/tamper_apk.py and cross-checks it against the APK on disk:
      * the block was present before and after the edit, with a non-zero size,
      * exactly one byte changed (so the entry digest broke, nothing else),
      * the APK is byte-for-byte the file the manifest describes,
      * the reported block offset/size still lie inside the file.
    """
    problems = []
    try:
        with open(args.manifest, encoding="utf-8") as fh:
            doc = json.load(fh)
    except Exception as exc:  # noqa: BLE001 - unreadable proof is a failure
        _fail("cannot read tamper manifest %s: %s" % (args.manifest, exc))
    required = ("entry", "tampered_file_offset", "bytes_changed_total",
                "signing_block_present_before", "signing_block_present_after",
                "signing_block_offset_before", "signing_block_offset_after",
                "signing_block_size", "signing_block_schemes",
                "source_sha256", "tampered_sha256", "tampered_size",
                "central_directory_offset", "central_directory_size",
                "central_directory_sha256", "central_directory_sha256_after",
                "signing_block_sha256_before", "signing_block_sha256_after")
    for key in required:
        if key not in doc:
            problems.append("tamper manifest is missing %r" % key)
    if problems:
        for problem in problems:
            print("  tamper problem: %s" % problem)
        _fail("%d problem(s) with the tamper manifest" % len(problems))

    if doc["signing_block_present_before"] is not True:
        problems.append("the APK had no APK Signing Block before the tamper")
    if doc["signing_block_present_after"] is not True:
        problems.append("the tamper destroyed the APK Signing Block")
    if not isinstance(doc["signing_block_size"], int) or doc["signing_block_size"] <= 0:
        problems.append("signing block size is %r" % (doc["signing_block_size"],))
    if not doc["signing_block_schemes"]:
        problems.append("no signature scheme was reported inside the block")
    if doc["bytes_changed_total"] != 1:
        problems.append("expected exactly 1 changed byte, manifest says %r"
                        % (doc["bytes_changed_total"],))
    if doc["signing_block_offset_before"] != doc["signing_block_offset_after"]:
        problems.append("the signing block moved during the tamper (%r -> %r)"
                        % (doc["signing_block_offset_before"],
                           doc["signing_block_offset_after"]))

    if not os.path.isfile(args.apk):
        problems.append("tampered APK not found: %s" % args.apk)
    else:
        digest = sha256_file(args.apk)
        size = os.path.getsize(args.apk)
        if digest != doc["tampered_sha256"]:
            problems.append("APK sha256 %s does not match the manifest %s"
                            % (digest[:16], str(doc["tampered_sha256"])[:16]))
        if size != doc["tampered_size"]:
            problems.append("APK size %d does not match the manifest %d"
                            % (size, doc["tampered_size"]))
        if doc["source_sha256"] == doc["tampered_sha256"]:
            problems.append("the tampered APK is identical to the source APK")
        end = doc["signing_block_offset_before"] + doc["signing_block_size"]
        if not 0 < doc["signing_block_offset_before"] < end <= size:
            problems.append("signing block window [%r,%r) is outside the %d byte APK"
                            % (doc["signing_block_offset_before"], end, size))

    if doc["central_directory_sha256"] != doc["central_directory_sha256_after"]:
        problems.append("the central directory bytes changed during the tamper")
    if doc.get("central_directory_unchanged") is not True and isinstance(
            doc.get("central_directory_unchanged"), bool):
        problems.append("the manifest claims the central directory changed")
    if os.path.isfile(args.apk):
        # Independent re-derivation: read the EOCD out of the tampered APK itself and
        # recompute the digests. The manifest is not trusted to grade its own work.
        try:
            with open(args.apk, "rb") as fh:
                blob = fh.read()
            layout = _apk_zip_layout(blob)
        except Exception as exc:  # noqa: BLE001 - unreadable zip layout is a finding
            problems.append("cannot re-derive the ZIP layout of %s: %s" % (args.apk, exc))
        else:
            cd_bytes = blob[layout["cd_offset"]:layout["cd_offset"] + layout["cd_size"]]
            # The APK Signing Block is defined by the ZIP layout itself: it ends where the
            # central directory starts, and its last 16 bytes are the magic. The window is
            # therefore derived from the file, not from the manifest's own arithmetic.
            block_start = doc["signing_block_offset_after"]
            block_end = layout["cd_offset"]
            if blob[block_end - 16:block_end] != b"APK Sig Block 42":
                problems.append("no 'APK Sig Block 42' magic immediately before the central "
                                "directory: the APK carries no signing block")
            if block_start + 8 + doc["signing_block_size"] != block_end:
                problems.append("the manifest's signing block window [%r,+%r] does not end at "
                                "the central directory (%d)"
                                % (block_start, doc["signing_block_size"], block_end))
            block_bytes = blob[block_start:block_end]
            recomputed_cd = hashlib.sha256(cd_bytes).hexdigest()
            recomputed_block = hashlib.sha256(block_bytes).hexdigest()
            print("re-derived: cd_offset=%d cd_size=%d cd_sha256=%s"
                  % (layout["cd_offset"], layout["cd_size"], recomputed_cd[:16]))
            print("re-derived: signing_block_sha256=%s" % recomputed_block[:16])
            if layout["cd_offset"] != doc["central_directory_offset"]:
                problems.append("central directory offset in the APK is %d but the manifest "
                                "says %r" % (layout["cd_offset"],
                                             doc["central_directory_offset"]))
            if layout["cd_size"] != doc["central_directory_size"]:
                problems.append("central directory size in the APK is %d but the manifest "
                                "says %r" % (layout["cd_size"], doc["central_directory_size"]))
            if recomputed_cd != doc["central_directory_sha256_after"]:
                problems.append("recomputed central directory sha256 %s does not match the "
                                "manifest %s" % (recomputed_cd[:16],
                                                 str(doc["central_directory_sha256_after"])[:16]))
            if recomputed_cd != doc["central_directory_sha256"]:
                problems.append("the central directory in the APK differs from the one the "
                                "tamper started with")
            if recomputed_block != doc["signing_block_sha256_after"]:
                problems.append("recomputed APK Signing Block sha256 does not match the "
                                "manifest")
            if recomputed_block != doc["signing_block_sha256_before"]:
                problems.append("the APK Signing Block bytes changed during the tamper")
    if problems:
        for problem in problems:
            print("  tamper problem: %s" % problem)
        _fail("%d problem(s): the tampered APK does not prove a preserved signature"
              % len(problems))
    print("tamper proof OK: entry=%s, 1 byte changed at %d, signing block %d bytes "
          "at offset %d (%s), present before and after"
          % (doc["entry"], doc["tampered_file_offset"], doc["signing_block_size"],
             doc["signing_block_offset_before"], ",".join(doc["signing_block_schemes"])))
    return PASS


def cmd_summary(args):
    unit_files = _xml_files(os.path.join(args.artifacts, "unit"))
    android_files = [p for p in _xml_files(args.artifacts)
                     if "androidTest" in p.replace("\\", "/")]
    all_files = unit_files + android_files
    if not all_files:
        _fail("no XML under %s -- nothing to summarise" % args.artifacts)
    total, valid, rejected = parse_junit(all_files)
    files, unique, duplicates = png_inventory(os.path.join(args.artifacts))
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
        "screenshots": [{"path": i["path"], "rel": i["rel"], "bytes": i["bytes"],
                         "sha256": i["sha256"]} for i in files],
        "screenshot_count": len(files),
        "screenshot_unique_count": len(unique),
        "screenshot_duplicates": duplicates,
        "signature_status": os.environ.get("SIGNATURE_STATUS", "NOT CHECKED"),
        "signature_selftest_status": os.environ.get("SIGNATURE_SELFTEST_STATUS", "NOT CHECKED"),
        "signature_status_class": classify_status(os.environ.get("SIGNATURE_STATUS", "")),
        "signature_selftest_status_class": classify_status(
            os.environ.get("SIGNATURE_SELFTEST_STATUS", "")),
        "release_apk_sha256": _norm_hex(os.environ.get("RELEASE_APK_SHA256", "")),
        "release_cert_sha256": _norm_hex(os.environ.get("RELEASE_CERT_SHA256", "")),
        "build_tools_version": os.environ.get("BUILD_TOOLS_VERSION", ""),
        "xml_integrity_problems": _xml_integrity(all_files),
        "duplicate_screenshots_fatal": bool(args.fail_on_duplicates),
    }
    for key in ("head_sha", "run_id", "workflow_ref"):
        if not summary[key]:
            _fail("test-summary.json would be unbound: %s is empty" % key)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2)
    print(json.dumps({k: summary[k] for k in ("head_sha", "run_id", "tests", "failures",
                                              "errors", "skipped", "screenshot_count",
                                              "screenshot_unique_count",
                                              "signature_status",
                                              "signature_selftest_status")}, indent=2))
    print("screenshots: total=%d unique=%d duplicates=%d"
          % (len(files), len(unique), len(duplicates)))
    if not valid:
        _fail("no valid XML to summarise")
    if total["tests"] == 0:
        _fail("zero tests across all analysed XML -- refusing to report success")
    if total["failures"] + total["errors"] > 0:
        _fail("%d failure(s)/error(s) -- refusing to report success"
              % (total["failures"] + total["errors"]))
    if summary["xml_integrity_problems"]:
        for problem in summary["xml_integrity_problems"]:
            print("  xml integrity: %s" % problem)
        _fail("%d JUnit XML integrity problem(s) -- malformed, mismatched or duplicated XML "
              "is not evidence" % len(summary["xml_integrity_problems"]))
    if args.fail_on_duplicates and duplicates:
        _fail("%d duplicate screenshot(s) reached the summary: the same PNG counted twice "
              "never adds evidence" % len(duplicates))
    if args.require_screenshots and not files:
        _fail("no screenshots in artifacts -- visual evidence not delivered")
    if args.require_screenshots and len(unique) < args.min_screenshots:
        _fail("%d unique screenshot(s) < required %d (duplicates are not extra evidence)"
              % (len(unique), args.min_screenshots))
    return PASS


def cmd_check_layout(args):
    """The per-API artifact trees must stay disjoint after the artifact merge."""
    base = args.dir
    if not os.path.isdir(base):
        _fail("artifact root %s does not exist" % base)
    problems = []
    if os.path.isdir(os.path.join(base, "androidTest")):
        problems.append("%s/androidTest exists at the root: the per-API trees were merged "
                        "into one directory, so one API can overwrite the other" % base)
    digests = {}
    for api in args.expect_api:
        root = os.path.join(base, "api%s" % api)
        if not os.path.isdir(root):
            problems.append("missing per-API artifact tree %s" % root)
            continue
        xml = _xml_files(os.path.join(root, "androidTest"))
        if not xml:
            problems.append("no JUnit XML under %s" % os.path.join(root, "androidTest"))
        shot = os.path.join(root, "screenshots", "device-pulled", "main-api%s.png" % api)
        if not os.path.isfile(shot):
            problems.append("missing device screenshot %s" % shot)
        manifest = os.path.join(root, "manifests", "screenshot-api%s.json" % api)
        if not os.path.isfile(manifest):
            problems.append("missing screenshot manifest %s" % manifest)
        for path in xml:
            digest = sha256_file(path)
            if digest in digests:
                problems.append("%s is byte-identical to %s in another API tree -- the trees "
                                "are not independent" % (path, digests[digest]))
            else:
                digests[digest] = path
    for problem in problems:
        print("  layout problem: %s" % problem)
    if problems:
        _fail("%d artifact layout problem(s) under %s" % (len(problems), base))
    print("artifact layout OK: %d per-API tree(s), no flattened collisions"
          % len(args.expect_api))
    return PASS


def cmd_check_gate(args):
    """The final gate: which signature statuses may pass, and on which ref.

    Exit codes are the contract: 0 = the run may go green, 1 = FAIL, 3 = BLOCKED
    (the tool or the environment could not decide). BLOCKED is never a pass.
    """
    ref = args.ref or ""
    production = bool(re.match(r"^refs/(tags/.+|heads/main)$", ref)) or args.production
    sig = classify_status(args.signature_status)
    sel = classify_status(args.selftest_status)
    print("gate: ref=%r production=%s signature=%r -> %s, selftest=%r -> %s"
          % (ref, production, args.signature_status, sig, args.selftest_status, sel))
    hard = {"UNSIGNED", "INVALID", "CERT_MISMATCH", "FAILED", "UNKNOWN"}
    if sig in hard:
        _fail("signature status %r is a failure state (%s): an APK in this state must never "
              "be treated as a release artifact" % (args.signature_status, sig))
    if sel in {"FAILED", "INVALID", "UNSIGNED", "UNKNOWN"}:
        _fail("signature selftest status %r is a failure state (%s): the signature gate "
              "itself did not behave" % (args.selftest_status, sel))
    apk_sha = _norm_hex(args.apk_sha256)
    if apk_sha:
        if len(apk_sha) != 64:
            _fail("--apk-sha256 %r is not a SHA-256 digest" % args.apk_sha256)
        files = _iter_files(args.artifacts, ".apk") if args.artifacts else []
        if args.artifacts:
            matched = [p for p in files if sha256_file(p) == apk_sha]
            if not matched:
                _fail("no APK under %s has the recorded sha256 %s -- the verified APK and "
                      "the archived APK are not the same file" % (args.artifacts, apk_sha))
            print("final APK bound to %s (%s)" % (apk_sha[:16], matched[0]))
    elif production:
        print("BLOCKED: no APK sha256 was recorded for this run")
        return BLOCKED
    if not production:
        print("GATE: NOT APPLICABLE -- ref %r is not main or a v* tag; the signature status "
              "is reported but the production gate is not asserted" % ref)
        return PASS
    if sig in {"NOT_CHECKED", "BLOCKED", "VERIFIED_UNPINNED"}:
        print("BLOCKED: production ref %r cannot be accepted with signature status %r"
              % (ref, args.signature_status))
        return BLOCKED
    if sel not in {"VERIFIED"}:
        print("BLOCKED: production ref %r requires a passing signature selftest, got %r (%s)"
              % (ref, args.selftest_status, sel))
        return BLOCKED
    if args.expect_cert_sha256:
        want = _norm_hex(args.expect_cert_sha256)
        got = _norm_hex(args.cert_sha256)
        if len(want) != 64:
            _fail("--expect-cert-sha256 %r is not a SHA-256 fingerprint" % args.expect_cert_sha256)
        if not got:
            print("BLOCKED: no signer certificate fingerprint was recorded")
            return BLOCKED
        if got != want:
            _fail("signer certificate %s does not match the pinned %s" % (got, want))
        print("signer certificate matched the pinned fingerprint")
    else:
        print("BLOCKED: no pinned certificate fingerprint is configured, so identity of the "
              "signer cannot be asserted")
        return BLOCKED
    print("GATE: PASS -- production signature verified, certificate pinned, APK bound")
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
    t.add_argument("--expect-sha", default="")
    t.add_argument("--expect-run-id", default="")
    t.add_argument("--require-manifest", action="store_true")
    t.set_defaults(func=cmd_check_tests)

    s = sub.add_parser("check-screenshots", help="require real, non-empty, non-flat PNG evidence")
    s.add_argument("--dir", required=True)
    s.add_argument("--min-files", type=int, default=1)
    s.add_argument("--min-bytes", type=int, default=1000)
    s.add_argument("--require-subdir", default="")
    s.add_argument("--min-width", type=int, default=320)
    s.add_argument("--min-height", type=int, default=480)
    s.add_argument("--min-content-ratio", type=float, default=0.004)
    s.add_argument("--min-colours", type=int, default=64)
    s.set_defaults(func=cmd_check_screenshots)

    v = sub.add_parser("check-visual",
                       help="device-pulled, test/run-bound, pixel-checked visual gate")
    v.add_argument("--dir", required=True)
    v.add_argument("--manifest", default="")
    v.add_argument("--require-subdir", default="device-pulled")
    v.add_argument("--expect-sha", required=True)
    v.add_argument("--expect-run-id", required=True)
    v.add_argument("--expect-api", required=True)
    v.add_argument("--xml-dir", default="")
    v.add_argument("--min-files", type=int, default=1)
    v.add_argument("--min-width", type=int, default=320)
    v.add_argument("--min-height", type=int, default=480)
    v.add_argument("--min-content-ratio", type=float, default=0.004)
    v.add_argument("--min-colours", type=int, default=64)
    v.set_defaults(func=cmd_check_visual)

    n = sub.add_parser("manifest", help="write the screenshot → test/API/SHA/run manifest")
    n.add_argument("--dir", required=True)
    n.add_argument("--api", required=True)
    n.add_argument("--sdk-int", default="")
    n.add_argument("--serial", default="emulator-5554")
    n.add_argument("--test-class", required=True)
    n.add_argument("--test-method", required=True)
    n.add_argument("--out", required=True)
    n.set_defaults(func=cmd_manifest)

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

    k = sub.add_parser("check-apk", help="assert APK signature verdict (signed/unsigned)")
    k.add_argument("--apk", required=True)
    k.add_argument("--expect",
                   choices=["signed", "unsigned", "invalid", "not-verified",
                            "tampered", "any"],
                   required=True)
    k.add_argument("--apksigner", default="")
    k.add_argument("--report-dir", default="")
    k.add_argument("--cert-sha256", default="")
    k.add_argument("--apk-sha256", default="")
    k.set_defaults(func=cmd_check_apk)

    r = sub.add_parser("check-report-files",
                       help="fail when a mandatory report artefact is missing/empty/invalid")
    r.add_argument("--dir", required=True)
    r.add_argument("--require", action="append", default=[],
                   help="file name that must exist and be non-empty (repeatable)")
    r.add_argument("--json-require", action="append", default=[],
                   help="dotted key that must exist in every required .json file")
    r.add_argument("--json-false", action="append", default=[],
                   help="dotted key that must be present and exactly false")
    r.add_argument("--json-key", action="append", default=[],
                   help="NAME:dotted.key -- required key in that one report file only")
    r.add_argument("--json-false-key", action="append", default=[],
                   help="NAME:dotted.key -- NAME must carry the key and it must be false")
    r.set_defaults(func=cmd_check_report_files)

    tm = sub.add_parser("check-tamper-manifest",
                        help="prove a tampered APK still carries its APK Signing Block")
    tm.add_argument("--manifest", required=True)
    tm.add_argument("--apk", required=True)
    tm.set_defaults(func=cmd_check_tamper_manifest)

    m = sub.add_parser("summary", help="write test-summary.json bound to the run")
    m.add_argument("--artifacts", required=True)
    m.add_argument("--out", required=True)
    m.add_argument("--require-screenshots", action="store_true")
    m.add_argument("--min-screenshots", type=int, default=1)
    m.add_argument("--fail-on-duplicates", action="store_true")
    m.set_defaults(func=cmd_summary)

    lay = sub.add_parser("check-layout",
                         help="require disjoint per-API artifact trees after the merge")
    lay.add_argument("--dir", required=True)
    lay.add_argument("--expect-api", action="append", required=True)
    lay.set_defaults(func=cmd_check_layout)

    g = sub.add_parser("check-gate",
                       help="decide whether this run may be green, by signature status and ref")
    g.add_argument("--signature-status", default="")
    g.add_argument("--selftest-status", default="")
    g.add_argument("--ref", default="")
    g.add_argument("--production", action="store_true")
    g.add_argument("--apk-sha256", default="")
    g.add_argument("--cert-sha256", default="")
    g.add_argument("--expect-cert-sha256", default="")
    g.add_argument("--artifacts", default="")
    g.set_defaults(func=cmd_check_gate)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

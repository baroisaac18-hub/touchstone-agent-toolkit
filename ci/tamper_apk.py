#!/usr/bin/env python3
"""Tamper with an APK *without* destroying its APK Signing Block.

Review finding (D5): the previous selftest rebuilt the APK with python
``zipfile`` and then appended a byte to ``classes*.dex``. Re-zipping drops the
APK Signing Block entirely, so the resulting file is not "a signed APK with
modified content" -- it is an unsigned APK. apksigner rejecting it therefore
proved nothing about tamper detection.

This tool edits the signed APK *in place*, byte for byte:

  [local headers + entry data][APK Signing Block][central directory][EOCD]

  * one byte of one *stored* (method 0) entry's data is flipped,
  * the APK Signing Block is left byte-identical (same offset, same size),
  * the central directory is left byte-identical (entry offsets/sizes/CRCs),
  * the file length is unchanged,
  * exactly one byte differs from the signed original.

Because the signing block and CD survive, the file is still structurally a
signed APK, so apksigner reaches the signature/digest comparison and must fail
for that reason instead of reporting a missing signature.

Usage:
    tamper_apk.py --src signed.apk --dst tampered.apk [--manifest out.json]
    tamper_apk.py --src apk --require-block present|absent

Exit codes: 0 ok, 1 the requested property does not hold (message on stdout).
"""
import argparse
import hashlib
import json
import os
import struct
import sys

EOCD_SIG = b"PK\x05\x06"
CD_SIG = b"PK\x01\x02"
LOCAL_SIG = b"PK\x03\x04"
BLOCK_MAGIC = b"APK Sig Block 42"

SCHEME_IDS = {
    0x7109871A: "v2",
    0xF05368C0: "v3",
    0x1B93AD61: "v3.1",
    0x6DFF800D: "source-stamp",
    0x42726577: "padding",
}


class TamperError(Exception):
    pass


def _u16(b, off):
    return struct.unpack_from("<H", b, off)[0]


def _u32(b, off):
    return struct.unpack_from("<I", b, off)[0]


def _u64(b, off):
    return struct.unpack_from("<Q", b, off)[0]


def read_eocd(data):
    """Locate the ZIP End of Central Directory record."""
    limit = max(0, len(data) - (22 + 0xFFFF))
    pos = data.rfind(EOCD_SIG, limit)
    if pos < 0:
        raise TamperError("no ZIP End of Central Directory record")
    disk, cd_disk, count_here, count_total = struct.unpack_from("<HHHH", data, pos + 4)
    cd_size, cd_offset = struct.unpack_from("<II", data, pos + 12)
    if 0xFFFF in (count_here, count_total) or cd_size == 0xFFFFFFFF or cd_offset == 0xFFFFFFFF:
        raise TamperError("ZIP64 APKs are not handled by this tool")
    if disk or cd_disk:
        raise TamperError("multi-disk ZIP is not a valid APK")
    return {"eocd_offset": pos, "cd_size": cd_size, "cd_offset": cd_offset,
            "entries": count_total}


def read_signing_block(data, cd_offset):
    """Return the APK Signing Block bounds and the scheme ids it contains."""
    if cd_offset < 24:
        return None
    if data[cd_offset - 16:cd_offset] != BLOCK_MAGIC:
        return None
    size = _u64(data, cd_offset - 24)
    start = cd_offset - size - 8
    if start < 0:
        raise TamperError("APK Signing Block size %d does not fit before the CD" % size)
    if _u64(data, start) != size:
        raise TamperError("APK Signing Block header sizes disagree (%d vs %d)"
                          % (_u64(data, start), size))
    ids, p, end_pairs = [], start + 8, cd_offset - 24
    while p + 12 <= end_pairs:
        pair_len = _u64(data, p)
        if pair_len < 4 or p + 8 + pair_len > end_pairs:
            raise TamperError("malformed APK Signing Block pair at %d" % p)
        ids.append(_u32(data, p + 8))
        p += 8 + pair_len
    return {"start": start, "end": cd_offset, "size": size,
            "schemes": [SCHEME_IDS.get(i, "0x%08x" % i) for i in ids]}


def read_central_directory(data, eocd):
    """Parse CD records: name, method, sizes and the local header offset."""
    entries, p = [], eocd["cd_offset"]
    end = eocd["cd_offset"] + eocd["cd_size"]
    while p + 46 <= end and data[p:p + 4] == CD_SIG:
        method = _u16(data, p + 10)
        crc = _u32(data, p + 16)
        csize = _u32(data, p + 20)
        usize = _u32(data, p + 24)
        nlen = _u16(data, p + 28)
        elen = _u16(data, p + 30)
        clen = _u16(data, p + 32)
        lho = _u32(data, p + 42)
        name = data[p + 46:p + 46 + nlen].decode("utf-8", "replace")
        entries.append({"name": name, "method": method, "crc": crc,
                        "csize": csize, "usize": usize, "local_offset": lho,
                        "cd_record_offset": p})
        p += 46 + nlen + elen + clen
    if not entries:
        raise TamperError("central directory contains no entries")
    return entries


def local_data_offset(data, entry):
    """Offset of the entry's first data byte (after the local header)."""
    off = entry["local_offset"]
    if data[off:off + 4] != LOCAL_SIG:
        raise TamperError("bad local header signature for %s" % entry["name"])
    nlen = _u16(data, off + 26)
    elen = _u16(data, off + 28)
    return off + 30 + nlen + elen


def pick_entry(entries):
    """Prefer a stored, non-empty entry; changing it cannot break deflate."""
    candidates = [e for e in entries if e["method"] == 0 and e["csize"] > 2]
    if not candidates:
        raise TamperError("no stored (method 0) entry to tamper with -- refusing to "
                          "rewrite compressed data, which would break the archive")
    for preferred in ("resources.arsc", "AndroidManifest.xml"):
        for e in candidates:
            if e["name"] == preferred:
                return e

    def weight(e):
        return (e["name"].endswith(".dex"), e["csize"])
    return sorted(candidates, key=weight)[-1]


def check_block(path, require):
    with open(path, "rb") as fh:
        data = fh.read()
    eocd = read_eocd(data)
    block = read_signing_block(data, eocd["cd_offset"])
    present = block is not None
    if require == "present" and not present:
        raise TamperError("%s has no APK Signing Block (it is not signed)" % path)
    if require == "absent" and present:
        raise TamperError("%s still carries an APK Signing Block at offset %d"
                          % (path, block["start"]))
    print("block check: %s -> signing block %s" % (os.path.basename(path),
                                                   "present" if present else "absent"))
    if present:
        print("  signing block: offset=%d size=%d schemes=%s"
              % (block["start"], block["size"], ",".join(block["schemes"]) or "none"))
    return 0


def tamper(src, dst, manifest_path=None, entry_name=None, offset=None):
    with open(src, "rb") as fh:
        data = bytearray(fh.read())
    eocd = read_eocd(data)
    block = read_signing_block(data, eocd["cd_offset"])
    if block is None:
        raise TamperError("%s has no APK Signing Block -- tampering it would only prove "
                          "that an unsigned APK is rejected" % src)
    entries = read_central_directory(data, eocd)
    entry = None
    if entry_name:
        for e in entries:
            if e["name"] == entry_name:
                entry = e
                break
        if entry is None:
            raise TamperError("entry %r not found in %s" % (entry_name, src))
        if entry["method"] != 0:
            raise TamperError("entry %r is compressed; use a stored entry" % entry_name)
    else:
        entry = pick_entry(entries)
    base = local_data_offset(data, entry)
    pos = entry["csize"] // 2 if offset is None else offset
    if not 0 <= pos < entry["csize"]:
        raise TamperError("offset %d is outside entry %r (%d bytes)"
                          % (pos, entry["name"], entry["csize"]))
    before = data[base + pos]
    data[base + pos] = before ^ 0xFF

    with open(src, "rb") as fh:
        original = fh.read()
    differing = [i for i, (a, b) in enumerate(zip(original, bytes(data))) if a != b]
    if len(differing) != 1 or len(data) != len(original):
        raise TamperError("expected exactly one changed byte, got %d differing bytes "
                          "and a length change of %d"
                          % (len(differing), len(data) - len(original)))
    # The signing block and the central directory must be untouched.
    cd_now = read_central_directory(bytes(data), eocd)
    block_now = read_signing_block(bytes(data), eocd["cd_offset"])
    if block_now is None:
        raise TamperError("tampering destroyed the APK Signing Block")
    if bytes(data[block["start"]:block["end"]]) != original[block["start"]:block["end"]]:
        raise TamperError("APK Signing Block bytes changed during tampering")
    if [(e["name"], e["local_offset"], e["csize"], e["crc"]) for e in cd_now] != \
       [(e["name"], e["local_offset"], e["csize"], e["crc"]) for e in entries]:
        raise TamperError("central directory changed during tampering")

    with open(dst, "wb") as fh:
        fh.write(bytes(data))

    report = {
        "source": src,
        "target": dst,
        "bytes": len(data),
        "entry": entry["name"],
        "entry_method": "stored",
        "entry_size": entry["csize"],
        "tampered_file_offset": base + pos,
        "tampered_entry_offset": pos,
        "before_byte": before,
        "after_byte": data[base + pos],
        "bytes_changed_total": len(differing),
        "signing_block_present_before": True,
        "signing_block_present_after": True,
        "signing_block_schemes": block["schemes"],
        "signing_block_offset_before": block["start"],
        "signing_block_offset_after": block_now["start"],
        "signing_block_size": block["size"],
        "central_directory_offset": eocd["cd_offset"],
        "central_directory_size": eocd["cd_size"],
        "central_directory_sha256": hashlib.sha256(
            original[eocd["cd_offset"]:eocd["cd_offset"] + eocd["cd_size"]]).hexdigest(),
        "central_directory_sha256_after": hashlib.sha256(
            bytes(data[eocd["cd_offset"]:eocd["cd_offset"] + eocd["cd_size"]])).hexdigest(),
        # A fixed claim is not evidence: the flag is derived from the two digests above,
        # and ci/verify_evidence.py re-derives both digests from the APK on disk.
        "central_directory_unchanged": (
            original[eocd["cd_offset"]:eocd["cd_offset"] + eocd["cd_size"]] ==
            bytes(data[eocd["cd_offset"]:eocd["cd_offset"] + eocd["cd_size"]])),
        "signing_block_sha256_before": hashlib.sha256(
            original[block["start"]:block["end"]]).hexdigest(),
        "signing_block_sha256_after": hashlib.sha256(
            bytes(data[block_now["start"]:block_now["end"]])).hexdigest(),
        "source_apk": os.path.basename(src),
        "source_sha256": hashlib.sha256(open(src, "rb").read()).hexdigest(),
        "source_size": os.path.getsize(src),
        "tampered_sha256": hashlib.sha256(data).hexdigest(),
        "tampered_size": len(data),
        "note": ("One byte of signed entry data was changed in place. The APK Signing "
                 "Block and the central directory are identical before and after by "
                 "SHA-256 (see central_directory_sha256 / central_directory_sha256_after "
                 "and signing_block_sha256_before / _after), so the file is still a signed "
                 "APK and apksigner must reject it on the signature digest, not because the "
                 "signature is missing."),
    }
    print("tampered APK written: %s (%d bytes, entry=%s, 1 byte changed at file offset %d)"
          % (dst, len(data), entry["name"], base + pos))
    print("  signing block: present before (offset %d, %s) and after (offset %d)"
          % (block["start"], ",".join(block["schemes"]) or "no scheme ids", block_now["start"]))
    if manifest_path:
        with open(manifest_path, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2)
        print("  tamper manifest: %s" % manifest_path)
    return 0


def main(argv):
    ap = argparse.ArgumentParser(description="APK tamper tool that preserves the APK "
                                            "Signing Block")
    ap.add_argument("--src", required=True)
    ap.add_argument("--dst", default="")
    ap.add_argument("--manifest", default="")
    ap.add_argument("--entry", default="")
    ap.add_argument("--offset", type=int, default=None)
    ap.add_argument("--require-block", choices=["present", "absent"], default="")
    args = ap.parse_args(argv)
    try:
        if args.require_block:
            return check_block(args.src, args.require_block)
        if not args.dst:
            ap.error("--dst is required unless --require-block is used")
        return tamper(args.src, args.dst, args.manifest or None,
                      args.entry or None, args.offset)
    except (TamperError, OSError) as exc:
        print("TAMPER FAILED: %s" % exc)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

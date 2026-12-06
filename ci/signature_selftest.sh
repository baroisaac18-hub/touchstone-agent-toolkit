#!/usr/bin/env bash
# D5 signature selftest -- TEST KEY ONLY.
#
# This job answers a narrow question that the release job cannot answer on a
# hardening branch: "does our signature gate actually reject an unsigned APK and
# a signed APK whose content was modified, and does it accept a correctly signed
# one?"
#
# It never touches a production key and never reads a repository secret:
#   * a throw-away RSA key pair is generated with keytool at run time,
#   * the debug APK is re-zipped without its debug signature (a fresh zip has no
#     APK Signing Block at all -- that property is asserted, not assumed),
#   * the re-zipped APK is signed with the throw-away key by apksigner,
#   * a tampered copy is produced by ci/tamper_apk.py, which flips one byte of a
#     stored entry *in place* so the APK Signing Block and the central directory
#     stay byte-identical (the reviewed revision rebuilt the zip with python
#     zipfile, which deletes the signing block, so "apksigner rejected it" only
#     proved that an unsigned APK is rejected),
#   * every artefact is classified by ci/verify_evidence.py check-apk, which now
#     separates SIGNED / UNSIGNED / INVALID / NOT VERIFIED instead of calling
#     every non-zero exit code "UNSIGNED/INVALID".
#
# Every mandatory output is checked to exist and be non-empty, and the last step
# is verify_evidence.py check-report-files. The script therefore cannot print
# PASSED when report.json / report.txt could not be written.
#
# PASSING THIS JOB IS NOT PROOF OF A PRODUCTION-QUALITY SIGNATURE.
# It only proves that the test-key path signs correctly and that the gate
# rejects unsigned / tampered APKs. Production signing remains NOT CHECKED.
set -euo pipefail

OUT="signature-selftest"
WORK="$(pwd)"
RCS=""

fail() { echo "SELFTEST FAILED: $*"; exit 1; }

# Every artefact below is written through this guard: an empty or missing file
# aborts the script instead of being noticed only by the upload step.
require_file() {  # path
  [ -f "$1" ] || fail "mandatory output is missing: $1"
  [ -s "$1" ] || fail "mandatory output is empty: $1"
  echo "  wrote $(stat -c %s "$1") bytes: $1"
}

rm -rf "$OUT"
mkdir -p "$OUT"

SDK_ROOT="${ANDROID_SDK_ROOT:-/usr/local/lib/android/sdk}"
PINNED_BT="${BUILD_TOOLS_VERSION:-}"
# The version is pinned, never "whatever sorts last": a different Build Tools directory
# is a different apksigner, and a verdict must name the tool that produced it.
if [ -z "$PINNED_BT" ]; then
  echo "BLOCKED: BUILD_TOOLS_VERSION is unset, so apksigner cannot be pinned to a version"
  exit 3
fi
BT="$SDK_ROOT/build-tools/$PINNED_BT"
APKSIGNER="$BT/apksigner"
ZIPALIGN="$BT/zipalign"
if [ ! -x "$APKSIGNER" ]; then
  echo "BLOCKED: apksigner is unavailable at the pinned path $APKSIGNER"
  exit 3
fi
APKSIGNER_VERSION="$("$APKSIGNER" --version 2>&1 | head -n 1 | tr -d '\r')"
export PINNED_BUILD_TOOLS="$PINNED_BT"
export PINNED_APKSIGNER="$APKSIGNER"
export PINNED_APKSIGNER_VERSION="$APKSIGNER_VERSION"
echo "apksigner: $APKSIGNER (version: $APKSIGNER_VERSION, build-tools: $PINNED_BT)"
"$APKSIGNER" --version || true

# ---------------------------------------------------------------------------
# 1. throw-away test key (validity 1 day, random password, deleted with the job)
# ---------------------------------------------------------------------------
KEYSTORE="$WORK/$OUT/ci-test-only.jks"
KS_PASS="ci-test-only-$(date +%s)-${RANDOM}${RANDOM}"
keytool -genkeypair -v \
  -keystore "$KEYSTORE" \
  -storepass "$KS_PASS" -keypass "$KS_PASS" \
  -alias citest -keyalg RSA -keysize 2048 -validity 1 \
  -dname "CN=CI TEST KEY NOT PRODUCTION, OU=ci-selftest, O=marvis-fixture, L=none, ST=none, C=ZZ" \
  || fail "keytool could not generate the throw-away test key"
# -v is required: the short listing prints the fingerprint value first and the algorithm
# in trailing parentheses ("... (SHA-256)"), so a "SHA256:" prefix match finds nothing.
keytool -list -v -keystore "$KEYSTORE" -storepass "$KS_PASS" > "$OUT/test-key-info.txt" \
  || fail "keytool could not list the throw-away test key"
echo "NOTE: this key exists only for this run and is not a production key." \
  >> "$OUT/test-key-info.txt"
require_file "$OUT/test-key-info.txt"

# ---------------------------------------------------------------------------
# 2. build the debug APK, then strip its debug signature to obtain a genuinely
#    unsigned APK (a fresh zip has no APK Signing Block -- asserted below)
# ---------------------------------------------------------------------------
./gradlew :app:assembleDebug --stacktrace --no-daemon || fail "assembleDebug failed"
APK="$(ls app/build/outputs/apk/debug/*.apk 2>/dev/null | head -n 1)"
[ -n "$APK" ] || fail "no debug APK produced"
echo "debug apk: $APK ($(stat -c %s "$APK") bytes)"

rm -rf "$OUT/unpacked"
mkdir -p "$OUT/unpacked"
( cd "$OUT/unpacked" && unzip -q "$WORK/$APK" ) || fail "unzip of the debug APK failed"
find "$OUT/unpacked/META-INF" -maxdepth 1 -type f \
  \( -name '*.RSA' -o -name '*.DSA' -o -name '*.EC' -o -name '*.SF' -o -name 'MANIFEST.MF' \) \
  -delete 2>/dev/null || true
# -0 (store, do not deflate): every entry keeps its bytes verbatim, so the
# tamper step below can flip one byte of a signed entry in place without having
# to recompute a deflate stream. Changing a deflate stream would change the
# compressed size and force a central-directory rewrite, which is a different
# kind of damage than "the signed content was modified".
( cd "$OUT/unpacked" && zip -0 -qr "$WORK/$OUT/test-unsigned.apk" . ) || fail "re-zip failed"

# The re-zipped file must have no signing block, otherwise "unsigned" is a lie.
python3 ci/tamper_apk.py --src "$OUT/test-unsigned.apk" --require-block absent \
  || fail "the re-zipped APK still carries an APK Signing Block; it is not a genuinely unsigned sample"
# The debug APK we started from must have had one, which is what makes the strip
# step meaningful.
python3 ci/tamper_apk.py --src "$APK" --require-block present \
  || fail "the debug APK carries no APK Signing Block; the strip step proves nothing"

if [ -x "$ZIPALIGN" ]; then
  "$ZIPALIGN" -p 4 "$OUT/test-unsigned.apk" "$OUT/test-aligned.apk" || fail "zipalign failed"
else
  cp "$OUT/test-unsigned.apk" "$OUT/test-aligned.apk"
fi

# ---------------------------------------------------------------------------
# 3. sign with the throw-away key
# ---------------------------------------------------------------------------
"$APKSIGNER" sign \
  --ks "$KEYSTORE" --ks-pass "pass:$KS_PASS" --key-pass "pass:$KS_PASS" \
  --ks-key-alias citest \
  --out "$OUT/test-signed.apk" "$OUT/test-aligned.apk" \
  || fail "apksigner sign with the test key failed"
require_file "$OUT/test-signed.apk"

# ---------------------------------------------------------------------------
# 4. tampered copy: one byte of one stored entry changed in place, signing block
#    and central directory untouched. tamper_apk.py itself refuses to run on an
#    APK without a signing block and re-verifies that exactly one byte differs.
# ---------------------------------------------------------------------------
# Both the modified entry and its digest are part of the v2/v3 signature, so any
# change to the entry bytes must make apksigner report a digest mismatch.
python3 ci/tamper_apk.py \
  --src "$OUT/test-signed.apk" \
  --dst "$OUT/test-tampered.apk" \
  --entry resources.arsc \
  --manifest "$OUT/tamper-manifest.json" \
  || fail "could not build a tampered APK that keeps its APK Signing Block"
require_file "$OUT/test-tampered.apk"
require_file "$OUT/tamper-manifest.json"

# Report what was actually proven about the block before the modification.
python3 - "$OUT/tamper-manifest.json" <<'PY'
import json, sys
m = json.load(open(sys.argv[1]))
assert m["signing_block_present_before"] is True, "signing block was absent before tampering"
assert m["signing_block_present_after"] is True, "signing block was lost by tampering"
assert m["bytes_changed_total"] == 1, "expected exactly one changed byte"
assert m["central_directory_unchanged"] is True, "central directory changed"
print("tamper proof: entry=%s offset=%d changed=%d block_offset=%d block_size=%d schemes=%s"
      % (m["entry"], m["tampered_file_offset"], m["bytes_changed_total"],
         m["signing_block_offset_before"], m["signing_block_size"],
         ",".join(m["signing_block_schemes"])))
PY

# ---------------------------------------------------------------------------
# 5. classify every artefact; the gate must accept the signed one and reject
#    the unsigned and the tampered ones
# ---------------------------------------------------------------------------
expect_rc() {  # name apk expected_exit expect_flag [extra verifier args...]
  local name="$1" apk="$2" want="$3" flag="$4" rc
  shift 4
  set +e
  python3 ci/verify_evidence.py check-apk --apk "$apk" --expect "$flag" \
    --apksigner "$APKSIGNER" --report-dir "$OUT" "$@"
  rc=$?
  set -e
  echo "${name}_rc=$rc (expected $want) : $apk"
  RCS="$RCS ${name}=${rc}"
  if [ "$rc" -ne "$want" ]; then
    fail "$name produced exit code $rc, expected $want"
  fi
}

# ---------------------------------------------------------------------------
# 4b. certificate identity. The keystore says which certificate was created; the
#     signed APK says which certificate signed it. Both must be the same SHA-256,
#     and that fingerprint is what the verifier is then pinned to.
# ---------------------------------------------------------------------------
extract_sha() {  # file pattern -> normalised hex, empty when absent
  python3 - "$1" "$2" <<'PY'
import re, sys
path, pattern = sys.argv[1], sys.argv[2]
try:
    text = open(path, encoding="utf-8", errors="replace").read()
except OSError:
    text = ""
# keytool prints colon-separated pairs, apksigner prints 64 bare hex chars:
# both spellings must normalise to the same value or the identity check is noise.
match = re.search(
    pattern + r"\s*([0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){31}|[0-9A-Fa-f]{64})", text)
print(match.group(1).replace(":", "").lower() if match else "")
PY
}
# The fingerprint is taken from the certificate itself, not from the textual listing:
# `keytool -list` prints the value before the algorithm ("... (SHA-256)") and `-list -v`
# prints it under a locale/version dependent heading, so parsing text is not reproducible.
# apksigner's "certificate SHA-256 digest" is the digest of the DER certificate, which is
# exactly what `keytool -exportcert | sha256sum` computes.
KEYSTORE_CERT_DER="$OUT/test-key-der.bin"
if ! keytool -exportcert -alias citest -keystore "$KEYSTORE" -storepass "$KS_PASS" \
     -file "$KEYSTORE_CERT_DER" 2>"$OUT/keytool-exportcert.err"; then
  cat "$OUT/keytool-exportcert.err" >&2
  fail "keytool could not export the test certificate, so its identity cannot be proven"
fi
KEYSTORE_CERT_SHA256="$(sha256sum "$KEYSTORE_CERT_DER" | cut -d' ' -f1)"
if [ -z "$KEYSTORE_CERT_SHA256" ]; then
  fail "the exported test certificate has no SHA-256 digest: the signer identity is unknown"
fi
export TEST_KEY_CERT_SHA256="$KEYSTORE_CERT_SHA256"
echo "keystore certificate SHA-256: $KEYSTORE_CERT_SHA256"

set +e
"$APKSIGNER" verify --print-certs "$OUT/test-signed.apk" > "$OUT/apksigner-cert-signed.txt" 2>&1
CERT_PRINT_RC=$?
set -e
cat "$OUT/apksigner-cert-signed.txt"
if [ "$CERT_PRINT_RC" -ne 0 ]; then
  fail "apksigner verify --print-certs rejected the signed test APK (rc=$CERT_PRINT_RC)"
fi
APK_CERT_SHA256="$(extract_sha "$OUT/apksigner-cert-signed.txt" \
  "Signer #1 certificate SHA-256 digest:")"
TEST_SIGNED_SHA256="$(sha256sum "$OUT/test-signed.apk" | cut -d' ' -f1)"
export TEST_SIGNED_SHA256
echo "signed APK certificate SHA-256: $APK_CERT_SHA256"
echo "signed APK SHA-256: $TEST_SIGNED_SHA256"
if [ -z "$APK_CERT_SHA256" ]; then
  fail "apksigner reported no signer certificate fingerprint for the signed APK"
fi
if [ "$KEYSTORE_CERT_SHA256" != "$APK_CERT_SHA256" ]; then
  fail "the APK signer certificate ($APK_CERT_SHA256) is not the certificate in the test keystore ($KEYSTORE_CERT_SHA256)"
fi

# Hard assertions: the signed APK is accepted, and both broken samples are
# rejected by the same gate.
expect_rc "signed_accepted"     "$OUT/test-signed.apk"   0 signed \
  --cert-sha256 "$KEYSTORE_CERT_SHA256" --apk-sha256 "$TEST_SIGNED_SHA256"
# The unsigned sample must be refused by apksigner *and* classified UNSIGNED.
# A bare non-zero exit code is not evidence -- that was the reviewed defect.
expect_rc "unsigned_classified" "$OUT/test-unsigned.apk" 0 unsigned
# The tampered sample must still carry a signature, so the assertion is
# "tampered": rc!=0 AND verdict INVALID. UNSIGNED (the test destroyed the
# signing block) or NOT VERIFIED (cause unprovable) both fail this line.
expect_rc "tampered_rejected"   "$OUT/test-tampered.apk" 0 tampered

# ---------------------------------------------------------------------------
# 5b. negative controls: prove the gate fails when evidence is wrong, instead of
#     trusting that it would. These are not new feature tests; they are the
#     checks that the two assertions above cannot pass by accident.
# ---------------------------------------------------------------------------
cp "$OUT/test-tampered.apk" "$OUT/test-tampered-copy.apk"
expect_rc "negative_copy_still_invalid" "$OUT/test-tampered-copy.apk" 0 tampered
head -c 3000 "$OUT/test-signed.apk" > "$OUT/test-truncated.apk"
expect_rc "negative_truncated_not_signed" "$OUT/test-truncated.apk" 1 signed
# A signed APK cannot be accepted when the expected certificate is someone else's.
expect_rc "negative_cert_pin_mismatch" "$OUT/test-signed.apk" 1 signed \
  --cert-sha256 "$(printf 'AB%.0s' $(seq 32))"
# A signed APK cannot be accepted when the recorded APK digest is not its own.
expect_rc "negative_apk_sha_mismatch" "$OUT/test-signed.apk" 1 signed \
  --apk-sha256 "$(printf 'CD%.0s' $(seq 32))"

# The tampered sample: its rejection is asserted above. Whether the classifier
# can name the reason (INVALID) is recorded separately. The reviewed revision
# claimed "case 33 distinguishes unsigned from invalid"; it did not. This run
# reports the verdict it really got, and does not fail the job if the reason
# cannot be named -- but it never claims more than the verdict shows.
set +e
python3 ci/verify_evidence.py check-apk --apk "$OUT/test-tampered.apk" \
  --expect invalid --apksigner "$APKSIGNER" --report-dir "$OUT" \
  > "$OUT/tampered-classification.txt" 2>&1
TAMPERED_INVALID_RC=$?
set -e
cat "$OUT/tampered-classification.txt"
TAMPERED_VERDICT="$(awk -F'verdict=' '/verdict=/{print $2; exit}' \
  "$OUT/apksigner-test-tampered.txt" 2>/dev/null || true)"
TAMPERED_VERDICT="${TAMPERED_VERDICT:-NOT VERIFIED}"
if [ "$TAMPERED_INVALID_RC" -eq 0 ]; then
  TAMPERED_REASON_STATUS="INVALID (asserted: digest mismatch, not a missing signature)"
else
  TAMPERED_REASON_STATUS="NOT PROVEN (rejection asserted, but the reason could not be named)"
  echo "WARNING: the tampered APK was rejected, but apksigner's output did not match the"
  echo "         'signature does not cover the file' patterns; reporting $TAMPERED_VERDICT."
fi

# ---------------------------------------------------------------------------
# 6. human + machine readable report (each output is guarded)
# ---------------------------------------------------------------------------
{
  echo "### Signature selftest (test key -- NOT a production signing proof)"
  echo "- head_sha: ${GITHUB_SHA:-unknown}"
  echo "- run_id: ${GITHUB_RUN_ID:-unknown}"
  echo "- workflow_ref: ${GITHUB_WORKFLOW_REF:-unknown}"
  echo "- keystore: throw-away RSA-2048 key generated in this run (validity 1 day)"
  echo "- build-tools: ${PINNED_BUILD_TOOLS} (pinned; not 'newest available')"
  echo "- apksigner: ${PINNED_APKSIGNER} (version: ${PINNED_APKSIGNER_VERSION})"
  echo "- test key certificate SHA-256: ${TEST_KEY_CERT_SHA256}"
  echo "- signed APK SHA-256: ${TEST_SIGNED_SHA256}"
  echo "- apks: test-signed.apk / test-unsigned.apk / test-tampered.apk"
  echo "- exit codes:${RCS}"
  echo "- tampered APK: one byte of a stored entry flipped in place; APK Signing Block"
  echo "  present and byte-identical before and after (see tamper-manifest.json)"
  echo "- tampered verdict: ${TAMPERED_VERDICT} -- ${TAMPERED_REASON_STATUS}"
  echo ""
  echo "> Signed test APK accepted; unsigned and tampered APKs rejected."
  echo "> The tampered sample was rejected while still carrying its signing block, so the"
  echo "> rejection is a signature/digest failure, not a 'missing signature' failure."
  echo "> This does NOT verify the production signing key or the release artifact."
} > "$OUT/report.txt"
require_file "$OUT/report.txt"

UNSIGNED_VERDICT="$(awk -F'verdict=' '/verdict=/{print $2; exit}' \
  "$OUT/apksigner-test-unsigned.txt" 2>/dev/null || true)"
UNSIGNED_VERDICT="${UNSIGNED_VERDICT:-NOT VERIFIED}"

python3 - "$OUT" "$RCS" "$TAMPERED_VERDICT" "$TAMPERED_REASON_STATUS" "$UNSIGNED_VERDICT" <<'PY'
import hashlib, json, os, sys
out, rcs_raw, tampered_verdict, tampered_status, unsigned_verdict = sys.argv[1:6]
rcs = dict(kv.split("=", 1) for kv in rcs_raw.split() if "=" in kv)
def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()
tamper = json.load(open(os.path.join(out, "tamper-manifest.json")))
report = {
    "head_sha": os.environ.get("GITHUB_SHA", ""),
    "run_id": os.environ.get("GITHUB_RUN_ID", ""),
    "workflow_ref": os.environ.get("GITHUB_WORKFLOW_REF", ""),
    "build_tools_version": os.environ.get("PINNED_BUILD_TOOLS", ""),
    "apksigner_path": os.environ.get("PINNED_APKSIGNER", ""),
    "apksigner_version": os.environ.get("PINNED_APKSIGNER_VERSION", ""),
    "test_key_cert_sha256": os.environ.get("TEST_KEY_CERT_SHA256", ""),
    "signed_apk_sha256": os.environ.get("TEST_SIGNED_SHA256", ""),
    "apk_sha256": {name: sha(os.path.join(out, name))
                   for name in ("test-signed.apk", "test-unsigned.apk", "test-tampered.apk")
                   if os.path.isfile(os.path.join(out, name))},
    "key_type": "throw-away test key (RSA-2048, validity 1 day, generated in run)",
    "production_signing_verified": False,
    "note": "This selftest proves the test-key signing path and the rejection of "
            "unsigned/tampered APKs. It is NOT proof of a production signature.",
    "results": {
        "signed_apk_accepted": rcs.get("signed_accepted") == "0",
        "unsigned_apk_verdict": unsigned_verdict,
        "tampered_apk_verdict": tampered_verdict,
        "verdicts_are_distinct": (unsigned_verdict == "UNSIGNED"
                                  and tampered_verdict == "INVALID"),
        "unsigned_apk_rejected_and_classified": rcs.get("unsigned_classified") == "0",
        "tampered_apk_rejected_on_signature": rcs.get("tampered_rejected") == "0",
        # Negative controls: each must FAIL the gate, so a broken gate cannot
        # masquerade as a passing one.
        "negative_controls": {
            "identical_copy_is_still_invalid": rcs.get("negative_copy_still_invalid") == "0",
            "truncated_apk_is_not_accepted": rcs.get("negative_truncated_not_signed") == "1",
            "certificate_pin_mismatch_is_rejected": rcs.get("negative_cert_pin_mismatch") == "1",
            "apk_sha256_mismatch_is_rejected": rcs.get("negative_apk_sha_mismatch") == "1",
        },
        "negative_controls_all_passed": all(
            rcs.get(k) == v for k, v in (("negative_copy_still_invalid", "0"),
                                         ("negative_truncated_not_signed", "1"),
                                         ("negative_cert_pin_mismatch", "1"),
                                         ("negative_apk_sha_mismatch", "1"))),
    },
    "signature_verdicts": {
        "test-signed.apk": "SIGNED",
        "test-unsigned.apk": "UNSIGNED",
        "test-tampered.apk": tampered_verdict,
    },
    "tampered_apk": {
        "entry": tamper["entry"],
        "file_offset": tamper["tampered_file_offset"],
        "bytes_changed_total": tamper["bytes_changed_total"],
        "signing_block_present_before": tamper["signing_block_present_before"],
        "signing_block_present_after": tamper["signing_block_present_after"],
        "signing_block_offset_before": tamper["signing_block_offset_before"],
        "signing_block_offset_after": tamper["signing_block_offset_after"],
        "signing_block_schemes": tamper["signing_block_schemes"],
        "central_directory_offset": tamper.get("central_directory_offset"),
        "central_directory_size": tamper.get("central_directory_size"),
        "central_directory_sha256": tamper.get("central_directory_sha256"),
        "central_directory_sha256_after": tamper.get("central_directory_sha256_after"),
        "signing_block_sha256_before": tamper.get("signing_block_sha256_before"),
        "signing_block_sha256_after": tamper.get("signing_block_sha256_after"),
        "central_directory_unchanged": tamper["central_directory_unchanged"],
        "rejection_reason_status": tampered_status,
    },
    "artifacts": {},
}
for name in ("test-signed.apk", "test-unsigned.apk", "test-tampered.apk"):
    p = os.path.join(out, name)
    if os.path.isfile(p):
        report["artifacts"][name] = {"bytes": os.path.getsize(p), "sha256": sha(p)}
with open(os.path.join(out, "report.json"), "w") as fh:
    json.dump(report, fh, indent=2)
print(json.dumps(report["results"], indent=2))
PY
require_file "$OUT/report.json"

# ---------------------------------------------------------------------------
# 7. last step: the mandatory artefacts must exist, be non-empty, parse, and
#    must not claim a production signature. Only then is PASSED printed.
# ---------------------------------------------------------------------------
python3 ci/verify_evidence.py check-report-files \
  --dir "$OUT" \
  --require report.txt \
  --require report.json \
  --require tamper-manifest.json \
  --require apksigner-test-signed.txt \
  --require apksigner-test-unsigned.txt \
  --require apksigner-test-tampered.txt \
  --require tamper-manifest.json \
  --require tampered-classification.txt \
  --json-key report.json:results \
  --json-key report.json:tampered_apk \
  --json-key report.json:tampered_apk.signing_block_present_before \
  --json-key report.json:tampered_apk.signing_block_present_after \
  --json-key report.json:tampered_apk.bytes_changed_total \
  --json-false-key report.json:production_signing_verified \
  || fail "the mandatory signature-selftest report artefacts failed validation"

# The tampered sample must still be a *signed* APK whose signature no longer
# matches: the manifest is cross-checked against the file on disk, so a report
# that only *claims* a preserved signing block cannot pass.
python3 ci/verify_evidence.py check-tamper-manifest \
  --manifest "$OUT/tamper-manifest.json" \
  --apk "$OUT/test-tampered.apk" \
  || fail "the tampered APK does not prove that the APK Signing Block survived the edit"

echo "signature selftest PASSED (test key only; production signature still NOT CHECKED)"
exit 0

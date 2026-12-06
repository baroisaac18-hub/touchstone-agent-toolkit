#!/usr/bin/env bash
# D5 signature selftest -- TEST KEY ONLY.
#
# This job answers a narrow question that the release job cannot answer on a
# hardening branch: "does our signature gate actually reject an unsigned or a
# tampered APK, and does it accept a correctly signed one?"
#
# It never touches a production key and never reads a repository secret:
#   * a throw-away RSA key pair is generated with keytool at run time,
#   * the debug APK is re-zipped without its debug signature,
#   * the re-zipped APK is signed with the throw-away key by apksigner,
#   * a tampered copy is produced by rewriting one entry,
#   * every artefact is classified by ci/verify_evidence.py check-apk.
#
# PASSING THIS JOB IS NOT PROOF OF A PRODUCTION-QUALITY SIGNATURE.
# It only proves that the test-key path signs correctly and that the gate
# rejects unsigned / invalid signatures. Production signing remains NOT CHECKED.
set -uo pipefail

OUT="signature-selftest"
WORK="$(pwd)"
RCS=""

fail() { echo "SELFTEST FAILED: $*"; exit 1; }

rm -rf "$OUT"
mkdir -p "$OUT"

BT="$(ls -d "${ANDROID_SDK_ROOT:-/usr/local/lib/android/sdk}"/build-tools/* 2>/dev/null \
  | sort -V | tail -n 1)"
APKSIGNER="$BT/apksigner"
ZIPALIGN="$BT/zipalign"
if [ ! -x "$APKSIGNER" ]; then
  APKSIGNER="$(command -v apksigner || true)"
fi
if [ -z "$APKSIGNER" ] || [ ! -x "$APKSIGNER" ]; then
  echo "BLOCKED: apksigner is unavailable in build-tools '$BT' -- signature selftest cannot run"
  exit 3
fi
echo "apksigner: $APKSIGNER"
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
keytool -list -keystore "$KEYSTORE" -storepass "$KS_PASS" | tee "$OUT/test-key-info.txt"
echo "NOTE: this key exists only for this run and is not a production key." \
  | tee -a "$OUT/test-key-info.txt"

# ---------------------------------------------------------------------------
# 2. build the debug APK, then strip its debug signature to obtain a genuinely
#    unsigned APK (a fresh zip has no APK Signing Block)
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
( cd "$OUT/unpacked" && zip -qr "$WORK/$OUT/test-unsigned.apk" . ) || fail "re-zip failed"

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

# ---------------------------------------------------------------------------
# 4. tampered copy: same bytes except one entry is modified after signing
# ---------------------------------------------------------------------------
python3 - "$OUT/test-signed.apk" "$OUT/test-tampered.apk" <<'PY' || fail "could not build the tampered APK"
import sys, zipfile
src, dst = sys.argv[1], sys.argv[2]
with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zout:
    for item in zin.infolist():
        data = zin.read(item.filename)
        if item.filename.startswith("classes") and item.filename.endswith(".dex"):
            data = data + b"\x00"
        zout.writestr(item, data)
print("tampered APK written:", dst)
PY

# ---------------------------------------------------------------------------
# 5. classify every artefact; the gate must accept the signed one and reject
#    the unsigned and the tampered ones
# ---------------------------------------------------------------------------
expect_rc() {  # name apk expected_exit expect_flag
  local name="$1" apk="$2" want="$3" flag="$4" rc
  python3 ci/verify_evidence.py check-apk --apk "$apk" --expect "$flag" \
    --apksigner "$APKSIGNER" --report-dir "$OUT"
  rc=$?
  echo "${name}_rc=$rc (expected $want) : $apk"
  RCS="$RCS ${name}=${rc}"
  if [ "$rc" -ne "$want" ]; then
    fail "$name produced exit code $rc, expected $want"
  fi
}

expect_rc "signed_accepted"            "$OUT/test-signed.apk"     0 signed
expect_rc "unsigned_rejected"          "$OUT/test-unsigned.apk"   1 signed
expect_rc "tampered_rejected"          "$OUT/test-tampered.apk"   1 signed
expect_rc "unsigned_classified"        "$OUT/test-unsigned.apk"   0 unsigned

# ---------------------------------------------------------------------------
# 6. human + machine readable report
# ---------------------------------------------------------------------------
{
  echo "### Signature selftest (test key -- NOT a production signing proof)"
  echo "- head_sha: ${GITHUB_SHA:-unknown}"
  echo "- run_id: ${GITHUB_RUN_ID:-unknown}"
  echo "- workflow_ref: ${GITHUB_WORKFLOW_REF:-unknown}"
  echo "- keystore: throw-away RSA-2048 key generated in this run (validity 1 day)"
  echo "- apksigner: $("$APKSIGNER" --version 2>/dev/null | head -n1)"
  echo "- apks: test-signed.apk / test-unsigned.apk / test-tampered.apk"
  echo "- exit codes:${RCS}"
  echo ""
  echo "> Signed test APK accepted; unsigned and tampered APKs rejected."
  echo "> This does NOT verify the production signing key or the release artifact."
} | tee "$OUT/report.txt"

python3 - "$OUT" "$RCS" <<'PY'
import hashlib, json, os, sys
out = sys.argv[1]
rcs = dict(kv.split("=") for kv in sys.argv[2].split() if "=" in kv)
def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()
report = {
    "head_sha": os.environ.get("GITHUB_SHA", ""),
    "run_id": os.environ.get("GITHUB_RUN_ID", ""),
    "workflow_ref": os.environ.get("GITHUB_WORKFLOW_REF", ""),
    "key_type": "throw-away test key (RSA-2048, validity 1 day, generated in run)",
    "production_signing_verified": False,
    "note": "This selftest proves the test-key signing path and the rejection of "
            "unsigned/tampered APKs. It is NOT proof of a production signature.",
    "results": {
        "signed_apk_accepted": rcs.get("signed_accepted") == "0",
        "unsigned_apk_rejected": rcs.get("unsigned_rejected") == "1",
        "tampered_apk_rejected": rcs.get("tampered_rejected") == "1",
        "unsigned_apk_classified_as_unsigned": rcs.get("unsigned_classified") == "0",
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

echo "signature selftest PASSED (test key only; production signature still NOT CHECKED)"
exit 0

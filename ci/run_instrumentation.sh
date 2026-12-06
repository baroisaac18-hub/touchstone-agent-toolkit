#!/usr/bin/env bash
# Instrumentation run + ADB screenshot pull.
#
# This script is invoked from the `script:` input of
# reactivecircus/android-emulator-runner@v2. That action executes the script
# line by line through `sh -c <line>` (dash), so:
#   - bash-only options such as `set -o pipefail` are not available,
#   - shell variables defined in the workflow YAML do NOT survive between lines.
# Keeping the whole sequence in one bash file removes both problems and makes
# the step testable outside CI.
#
# Screenshot delivery: the test writes its PNG into
#   externalFilesDir/additional_test_output/screenshots
# which maps to /sdcard/Android/data/<pkg>/files/... . Since API 30 the `shell`
# user cannot traverse /sdcard/Android/data/<pkg>, so a plain `adb pull` reports
# "no such file" even when the file exists. The pull therefore goes through
# `run-as <pkg>` (valid because the debug variant is debuggable) and a tar
# stream. A plain adb pull is still attempted and its output is recorded, so a
# failure is visible in the artifact rather than silently swallowed.
set -uo pipefail

API="${1:?usage: run_instrumentation.sh <api-level>}"
SERIAL="${ADB_SERIAL:-emulator-5554}"
PKG="${APP_PACKAGE:-com.marvis.cifixture}"
DEVICE_DIR="/sdcard/Android/data/${PKG}/files/additional_test_output/screenshots"
# Per-API artifact root: API 26 and API 34 runs are uploaded as separate artifacts and
# later downloaded side by side, so they must not share any path inside the archive.
ART="ci-artifacts/api${API}"
SHOTS="$ART/screenshots"
LOGS="$ART/logs"

mkdir -p "$SHOTS/runner-captures" "$SHOTS/device-pulled" "$ART/androidTest" "$LOGS"

echo "=== emulator boot proof (D3) ==="
python3 ci/verify_evidence.py check-boot --serial "$SERIAL" --timeout 420
BOOT_RC=$?
if [ "$BOOT_RC" -ne 0 ]; then
  echo "BLOCKED: emulator did not report sys.boot_completed=1 (check-boot rc=$BOOT_RC)"
  exit "$BOOT_RC"
fi

{
  echo "api_level=$API"
  echo "sdk_int=$(adb -s "$SERIAL" shell getprop ro.build.version.sdk | tr -d '\r')"
  echo "release=$(adb -s "$SERIAL" shell getprop ro.build.version.release | tr -d '\r')"
  echo "runner_image=${ImageOS:-unknown} ${ImageVersion:-}"
  echo "adb=$(adb version | head -n1)"
} 2>&1 | tee "$LOGS/emulator-api${API}.txt"

echo "=== runner-side capture before tests ==="
adb -s "$SERIAL" exec-out screencap -p > "$SHOTS/runner-captures/pre-tests-api${API}.png"
stat -c '%n %s bytes' "$SHOTS/runner-captures/pre-tests-api${API}.png"

echo "=== connected instrumentation tests ==="
# AGP >= 8.1 uninstalls the test APKs when the task finishes, which also wipes
# /sdcard/Android/data/<pkg>. Keep them installed so the PNG written by the test
# can still be pulled; the emulator is destroyed right after this job anyway.
./gradlew :app:connectedDebugAndroidTest --stacktrace --no-daemon \
  -Pandroid.injected.androidTest.leaveApksInstalledAfterRun=true
TEST_RC=$?
echo "gradle_connected_test_rc=$TEST_RC"

echo "=== pull device screenshots via ADB (in-test capture is not artifact delivery) ==="
{
  echo "device_dir=$DEVICE_DIR"
  echo "--- probe as app uid via run-as (debuggable debug build) ---"
  if adb -s "$SERIAL" shell run-as "$PKG" ls -l "$DEVICE_DIR"; then
    echo "run_as_probe=ok"
    TAR="$LOGS/device-shots-api${API}.tar"
    adb -s "$SERIAL" exec-out "run-as $PKG sh -c 'cd $DEVICE_DIR && tar -cf - .'" > "$TAR"
    echo "tar_stream_rc=$? size=$(stat -c %s "$TAR" 2>/dev/null || echo 0)"
    if tar -xf "$TAR" -C "$SHOTS/device-pulled"; then
      echo "untar=ok"
    else
      echo "untar=failed"
    fi
  else
    echo "run_as_probe=failed (app not debuggable, or test wrote nothing to externalFilesDir/additional_test_output/screenshots)"
  fi
  echo "--- plain adb pull (control: the shell user cannot read /sdcard/Android/data/<pkg> on API>=30) ---"
  adb -s "$SERIAL" pull "$DEVICE_DIR/." "$SHOTS/device-pulled" 2>&1 | tail -n 3
  echo "adb_pull_rc=$?"
} 2>&1 | tee "$LOGS/adb-pull-api${API}.txt"

echo "pulled PNGs:"
find "$SHOTS/device-pulled" -maxdepth 1 -name '*.png' -printf '%p %s bytes\n' 2>/dev/null || echo "(none)"

echo "=== bind every device screenshot to test / API / commit / run ==="
# A PNG is only evidence when it can be traced to the test case that produced it,
# to this API level, to this commit and to this workflow run.
mkdir -p "$ART/manifests"
SDK_INT="$(adb -s "$SERIAL" shell getprop ro.build.version.sdk | tr -d '\r')"
python3 ci/verify_evidence.py manifest \
  --dir "$SHOTS/device-pulled" \
  --api "$API" \
  --sdk-int "$SDK_INT" \
  --serial "$SERIAL" \
  --test-class "${TEST_CLASS:-com.marvis.cifixture.SmokeTest}" \
  --test-method "${TEST_METHOD:-launchActivityAndCaptureScreenshot}" \
  --out "$ART/manifests/screenshot-api${API}.json"
echo "screenshot_manifest_rc=$?"

echo "=== screenshot inventory (total vs unique by SHA-256) ==="
TOTAL=$(find "$SHOTS" -name '*.png' | wc -l)
UNIQUE=$(find "$SHOTS" -name '*.png' -exec sha256sum {} \; 2>/dev/null | awk '{print $1}' | sort -u | wc -l)
echo "png_total=$TOTAL png_unique=$UNIQUE"
echo "--- per-file sha256 ---"
find "$SHOTS" -name '*.png' -exec sha256sum {} \; 2>/dev/null | sort || true
if [ "$TOTAL" -ne "$UNIQUE" ]; then
  echo "::warning title=DUPLICATE SCREENSHOTS::$((TOTAL - UNIQUE)) PNG(s) are byte-identical copies and are counted once."
fi

adb -s "$SERIAL" exec-out screencap -p > "$SHOTS/runner-captures/post-tests-api${API}.png" \
  || echo "post-test runner capture failed"

echo "=== exit with gradle rc=$TEST_RC ==="
exit "$TEST_RC"

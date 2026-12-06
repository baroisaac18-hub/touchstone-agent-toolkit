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
set -uo pipefail

API="${1:?usage: run_instrumentation.sh <api-level>}"
SERIAL="${ADB_SERIAL:-emulator-5554}"
PKG="${APP_PACKAGE:-com.marvis.cifixture}"
DEVICE_DIR="/sdcard/Android/data/${PKG}/files/additional_test_output/screenshots"
SHOTS="ci-artifacts/screenshots"
LOGS="ci-artifacts/logs"

mkdir -p "$SHOTS/runner-captures" "$SHOTS/device-pulled" ci-artifacts/androidTest "$LOGS"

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
./gradlew :app:connectedDebugAndroidTest --stacktrace --no-daemon
TEST_RC=$?
echo "gradle_connected_test_rc=$TEST_RC"

echo "=== pull device screenshots via ADB (in-test capture is not artifact delivery) ==="
{
  echo "device_dir=$DEVICE_DIR"
  if adb -s "$SERIAL" shell test -d "$DEVICE_DIR"; then
    echo "device_dir_present=yes"
    adb -s "$SERIAL" shell ls -l "$DEVICE_DIR"
    if adb -s "$SERIAL" pull "$DEVICE_DIR/." "$SHOTS/device-pulled"; then
      echo "adb_pull=ok"
    else
      echo "adb_pull=failed, falling back to tar stream"
      adb -s "$SERIAL" exec-out "cd $DEVICE_DIR && tar -cf - ." > "$LOGS/device-shots-api${API}.tar"
      tar -xf "$LOGS/device-shots-api${API}.tar" -C "$SHOTS/device-pulled"
      echo "tar_fallback_rc=$?"
    fi
  else
    echo "device_dir_present=no (test wrote nothing to externalFilesDir/additional_test_output/screenshots)"
  fi
} 2>&1 | tee "$LOGS/adb-pull-api${API}.txt"

echo "pulled PNGs:"
find "$SHOTS/device-pulled" -name '*.png' -printf '%p %s bytes\n' 2>/dev/null || echo "(none)"

adb -s "$SERIAL" exec-out screencap -p > "$SHOTS/runner-captures/post-tests-api${API}.png" \
  || echo "post-test runner capture failed"

echo "=== exit with gradle rc=$TEST_RC ==="
exit "$TEST_RC"

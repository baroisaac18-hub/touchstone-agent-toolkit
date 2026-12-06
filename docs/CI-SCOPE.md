# android-ci.yml — scope, prerequisites, evidence contract

## 1. What this workflow is (D4)

`.github/workflows/android-ci.yml` is a **template**, not a self-sufficient pipeline.
It only executes inside a repository that actually contains an Android application
project. It cannot run, and is not claimed to run, inside the governance repository
(`Marvis-Android-Agent-OS`), which contains documents and rules but no
`settings.gradle` / `gradlew` / `app/` sources.

The template makes this explicit instead of failing obscurely: the
`Verify Android project present (template precondition)` step checks for the project
skeleton and exits with `::error title=BLOCKED - not an Android project::` plus an
explicit `BLOCKED:` line. There is no fallback path that produces a hollow green run.

## 2. Required in the target repository

| Requirement | Why |
| --- | --- |
| `settings.gradle` or `settings.gradle.kts` | Gradle project root |
| `gradlew` with the executable bit | The workflow invokes `./gradlew`, not a system Gradle |
| `gradle/wrapper/gradle-wrapper.properties` | Wrapper version pin (mirrored by `GRADLE_VERSION`) |
| `app/` module with `app/src/main/AndroidManifest.xml` | `:app:*` tasks are hard-coded |
| `app/build.gradle` with `testInstrumentationRunner` | Instrumentation tests need a runner |
| `app/src/androidTest/**` | Otherwise zero tests run and the run must fail (D1) |
| `ci/verify_evidence.py` | Evidence gates; copy verbatim, no modification |
| `ci/tests/run_cases.py` | Guard self-test job |
| Runner with KVM | x86_64 emulator without hardware acceleration is not reliable |

Pinned toolchain in the template: Java 17 (temurin), Gradle 8.7, build-tools 34.0.0,
emulator build 12414864, runner image `ubuntu-22.04`.

## 3. Evidence contract

1. A job conclusion is **not** a test result. Counts are parsed from JUnit XML only.
2. Every reported number is bound to `head_sha` + `run_id` + `workflow_ref` of the
   run that produced it (D2).
3. Missing, empty (0-byte), unparsable, or zero-test XML is **not** evidence.
4. `failures > 0` or `errors > 0` fails the run.
5. `if-no-files-found` is always `error`; there is no `warn` path left (D1/D6).
6. A stage that cannot be executed for environmental reasons (no `/dev/kvm`,
   no `apksigner`) is reported as **BLOCKED / NOT VERIFIED**, never PASS.
7. Visual PASS requires real PNG bytes inside the uploaded artifact, pulled from the
   device via `adb` — a screenshot taken inside the test process is not delivery (D1 visual).

## 4. Defect mapping

| ID | Change |
| --- | --- |
| D1 | `check-tests` gate in both test jobs; XML parsed; zero tests, empty XML, failures, errors all fail; `check-screenshots` requires real PNGs; `if-no-files-found: error` everywhere |
| D2 | `test-summary.json` written by `ci/verify_evidence.py summary` with `head_sha`, `run_id`, `run_attempt`, `workflow_ref`, per-suite counts, list of analysed XML, rejected XML reasons, screenshot inventory, signature status; step fails on zero tests / failures / no valid XML / unbound run |
| D3 | `/dev/kvm` device-node assertion (a udev rule alone is explicitly called out as not proof), explicit BLOCKED messages, toolchain versions recorded to `ci-artifacts/toolchain/toolchain.txt`, all tool versions pinned, runner image pinned |
| D4 | This document + in-file scope block + fast-fail project precondition |
| D5 | `apksigner verify` classification; unsigned APK is uploaded as `release-apk-unsigned-do-not-release`, never as `release-apk`; a tag build fails when the signature is not VERIFIED; branch builds record `NOT VERIFIED` |
| D6 | `ci/verify_evidence.py collect` replaces `find … \|\| true`; writes `collect-manifest.json` with copied/skipped counts and per-file skip reasons; report job prints XML/PNG inventory |
| D7 | `permissions: contents: read` at workflow level and per job; `persist-credentials: false` on every checkout; no artifact/release write scopes |

## 5. Known limitations (stated, not hidden)

- The template hard-codes `:app` and `com.marvis.cifixture` (package used by the
  fixture repository). Forking it into a real product repository requires changing
  those two values.
- The KVM assertion proves the device node exists and is accessible; it does not
  prove the emulator boots. Boot is proven separately by
  `check-boot` (`sys.boot_completed=1`).
- `apksigner` proves the APK signature is cryptographically valid; it says nothing
  about key provenance or Play/release trust.
- The guard self-test job proves the gates reject bad evidence; it cannot prove that
  a future edit of the gates still rejects them.

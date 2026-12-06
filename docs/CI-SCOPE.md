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

## 6. Screenshot counting and artifact layout (D6 follow-up)

The screenshot evidence used to be archived twice: the instrumentation reports
artifact was uploaded with `path: ci-artifacts`, while the screenshots artifact
used `path: ci-artifacts/screenshots`. Every PNG therefore existed in two
artifacts and `screenshot_count` reported 12 for 6 real images.

Current contract:

- `instrumentation-reports-api<N>` uploads `ci-artifacts` **minus**
  `ci-artifacts/screenshots/**`, so each PNG is archived exactly once.
- `instrumentation-screenshots-api<N>` remains the only screenshot artifact.
- Screenshots are counted twice over: `screenshot_count` (files) and
  `screenshot_unique_count` (distinct SHA-256 values). Duplicates never add
  evidence: a byte-identical copy is counted once.
- `ci/run_instrumentation.sh` prints the per-file SHA-256 list and warns when
  `png_total != png_unique`.
- `ci/tests/run_cases.py` case 22 proves that three copies of one file do not
  satisfy `--min-files 3`; case 23 proves that three different files do.

## 7. Visual evidence gate (replaces the old byte-size check)

`check-screenshots` accepted any PNG >= 1000 bytes inside `device-pulled`. A
15197-byte fully black capture passed. The gate is now `check-visual`, which
requires all of the following:

1. **Device origin.** The image must live in `screenshots/device-pulled`, i.e. it
   was pulled with `run-as` from the app's own
   `additional_test_output/screenshots` directory. Anything in
   `runner-captures` is ignored, and a runner capture copied into
   `device-pulled` is rejected because its SHA-256 matches a runner capture.
2. **Manifest binding.** `ci-artifacts/manifests/screenshot-api<N>.json` is
   written by `verify_evidence.py manifest` and records `head_sha`, `run_id`,
   `workflow_ref`, `api_level`, `sdk_int`, `serial`, `test_class`, `test_method`,
   `capture_api` and the size + SHA-256 of every pulled PNG. The gate fails when
   the manifest is missing, bound to another commit/run/API level, or when a
   file changed after the manifest was written.
3. **Test binding.** `--xml-dir` must contain the JUnit report with a testcase
   whose `classname`/`name` equal the manifest's `test_class`/`test_method`, so a
   screenshot cannot be attributed to a test that did not run.
4. **Dimensions.** Width and height must be at least 320x480 and not implausible
   (> 40000000 px).
5. **Content.** The image is decoded (bytes are not trusted, the PNG signature is
   not trusted) and rejected when it is effectively black (`> 99.9%` of sampled
   pixels at luminance <= 3) or has no visible structure (`content_ratio` below
   `--min-content-ratio` **and** fewer than `--min-colours` distinct colours).

The rule is deliberately **not** "monochrome means reject". Calibration on the
real captures of run `47659015388` (1080x2340):

| capture | colours | content_ratio | near_black | verdict |
| --- | --- | --- | --- | --- |
| `device-pulled/main-api26.png` | 29 | 0.0838 | 0.0544 | accepted |
| `device-pulled/main-api34.png` | 28 | 0.0894 | 0.0268 | accepted |
| `runner-captures/pre-tests-api26.png` | 30 | 0.0028 | 0.9970 | rejected |
| `runner-captures/pre-tests-api34.png` | 1 | 0.0000 | 1.0000 | rejected |

A legitimately dark UI (dark background, bright text) has a low median luminance
but a high `content_ratio`, and is accepted; see case 18.

## 8. Signature selftest (D5 on a non-release branch)

The `release` job only runs on `refs/tags/v*` or `refs/heads/main`, so a branch
build legitimately reports `NOT CHECKED (release job not run)`. To prove the
signature *gate* works without touching a production key, the separate
`signature-selftest-testkey` job runs `ci/signature_selftest.sh`:

1. builds the debug APK;
2. strips its debug signature and re-zips it (no APK Signing Block);
3. zipaligns and signs it with a throw-away RSA-2048 key generated by `keytool`
   in that run (validity 1 day, random password, no secret is read);
4. signs nothing else, and produces a tampered copy by rewriting one DEX entry
   after signing;
5. classifies all three with `check-apk --expect signed|unsigned`.

Expected verdicts: signed test APK accepted, unsigned APK rejected, tampered APK
rejected, unsigned APK classified as unsigned. Reports (`report.txt`,
`report.json`, per-APK `apksigner-*.txt`, the APKs themselves) are uploaded as
`signature-selftest-reports`.

**This is not proof of a production signature.** `report.json` states
`"production_signing_verified": false`, and the summary page lists the two
signature statuses separately.

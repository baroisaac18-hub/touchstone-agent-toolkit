#!/usr/bin/env bash
# Self-test for every tool in this repository.
# Rule: each tool must be proven to ACCEPT good input and REJECT bad input
# with the documented exit code AND explanatory message text.
set -u
cd "$(dirname "$0")/.." || exit 2

fails=0
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

expect() { # expect <expected-exit> <expected-substring> <label> <command...>
  local want="$1"; shift
  local needle="$1"; shift
  local label="$1"; shift
  "$@" >"$tmp/out" 2>&1
  local got=$?
  if [ "$got" -ne "$want" ]; then
    echo "FAIL  $label (exit $got, wanted $want)"
    sed 's/^/      /' "$tmp/out" | head -8
    fails=$((fails + 1))
    return
  fi
  if [ -n "$needle" ] && ! grep -Fq -- "$needle" "$tmp/out"; then
    echo "FAIL  $label (exit $got ok, missing text: $needle)"
    sed 's/^/      /' "$tmp/out" | head -8
    fails=$((fails + 1))
    return
  fi
  echo "ok    $label (exit $got)"
}

echo "== validate_skill =="
expect 0 "skills=5 invalid=0" "valid skills directory" python3 tools/validate_skill.py skills
expect 0 "OK   agent-tool-gating" "single skill package path accepted" python3 tools/validate_skill.py skills/agent-tool-gating

mkdir -p "$tmp/empty-skills"
expect 3 "BLOCKED" "empty skills directory is BLOCKED" python3 tools/validate_skill.py "$tmp/empty-skills"

mkdir -p "$tmp/skills/Bad_Name"
cat > "$tmp/skills/Bad_Name/SKILL.md" <<'EOF'
---
name: Wrong-Name
description: This skill does things.
---
no heading
EOF
expect 1 "does not match directory" "broken skill rejected" python3 tools/validate_skill.py "$tmp/skills"

for case_spec in \
  "mac-skill|/Users/isaac/Projects/run.sh" \
  "linux-skill|/home/isaac/projects/run.sh" \
  "root-skill|/root/.ssh/id_rsa" \
  "win-backslash|C:\\Users\\isaac\\run.bat" \
  "win-slash|D:/Projects/run.bat" \
  "unc-skill|\\\\server\\share\\file.txt"
do
  sname="${case_spec%%|*}"
  spath="${case_spec#*|}"
  mkdir -p "$tmp/path-$sname/$sname"
  cat > "$tmp/path-$sname/$sname/SKILL.md" <<EOF
---
name: $sname
description: Use when testing that local absolute paths fail validation.
---
# Path test
Read $spath before continuing.
EOF
  expect 1 "absolute local path in body: $spath" "rejects local path ($sname)" python3 tools/validate_skill.py "$tmp/path-$sname"
done

mkdir -p "$tmp/url-ok/url-skill"
cat > "$tmp/url-ok/url-skill/SKILL.md" <<'EOF'
---
name: url-skill
description: Use when verifying documentation URLs are not flagged as local paths.
---
# URL test
See https://example.com/home/docs and http://example.com/Users/guide for details.
EOF
expect 0 "OK   url-skill" "documentation URL with /home/ and /Users/ accepted" python3 tools/validate_skill.py "$tmp/url-ok"

echo "== check_tool_schema =="
expect 0 "tools=2 problems=0" "valid tool definitions" python3 tools/check_tool_schema.py examples/tools.example.json

cat > "$tmp/innocent-tools.json" <<'EOF'
[
  {"type":"function","function":{"name":"system_info","description":"Read basic read-only system metadata.","parameters":{"type":"object","properties":{}}}},
  {"type":"function","function":{"name":"observe_screen","description":"Read the current screen as a node tree.","parameters":{"type":"object","properties":{"depth":{"type":"integer"}}}}},
  {"type":"function","function":{"name":"push_notification","description":"Send a local status notification message.","parameters":{"type":"object","properties":{"title":{"type":"string"}},"required":["title"]}}},
  {"type":"function","function":{"name":"list_files","description":"List files inside an approved directory.","parameters":{"type":"object","properties":{"path":{"type":"string"}},"required":["path"]}}},
  {"type":"function","function":{"name":"swipe","description":"Swipe between two screen coordinates.","parameters":{"type":"object","properties":{"x1":{"type":"integer"},"x2":{"type":"integer"}},"required":["x1","x2"]}}}
]
EOF
expect 0 "tools=5 problems=0" "innocent tool names accepted" python3 tools/check_tool_schema.py "$tmp/innocent-tools.json"

for bad_spec in \
  "shell|dangerous token 'shell'" \
  "run_bash|dangerous token 'bash'" \
  "execute_command|dangerous token 'execute'" \
  "runShell|dangerous token 'shell'" \
  "exec-cmd|dangerous token 'exec'" \
  "tool.eval|dangerous token 'eval'" \
  "powershell_script|dangerous token 'powershell'" \
  "sudo_action|dangerous token 'sudo'" \
  "su_login|dangerous token 'su'" \
  "run_system|dangerous token 'system'" \
  "system|dangerous token 'system'" \
  "sh_runner|dangerous token 'sh'"
do
  bname="${bad_spec%%|*}"
  bmsg="${bad_spec#*|}"
  printf '[{"type":"function","function":{"name":"%s","description":"Dangerous test tool definition.","parameters":{"type":"object","properties":{"cmd":{"type":"string"}},"required":["cmd"]}}}]\n' "$bname" > "$tmp/bad-$bname.json"
  expect 1 "$bmsg" "dangerous tool name rejected ($bname)" python3 tools/check_tool_schema.py "$tmp/bad-$bname.json"
done

printf '[{"type":"function","function":{"name":"run_bash","description":"Explicitly allowed dangerous tool test.","parameters":{"type":"object","properties":{"cmd":{"type":"string"}},"required":["cmd"]}}}]\n' > "$tmp/override.json"
expect 0 "tools=1 problems=0" "--allow-dangerous overrides run_bash" python3 tools/check_tool_schema.py --allow-dangerous "$tmp/override.json"

expect 2 "no such file" "missing file is a usage error" python3 tools/check_tool_schema.py "$tmp/does-not-exist.json"

echo "== summarise_junit =="
mkdir -p "$tmp/good" "$tmp/fail" "$tmp/empty" "$tmp/spoof" "$tmp/mismatch"
cat > "$tmp/good/TEST-a.xml" <<'EOF'
<?xml version="1.0"?><testsuite name="s" tests="2" failures="0" errors="0" skipped="0"><testcase classname="A" name="t1"/><testcase classname="A" name="t2"/></testsuite>
EOF
cat > "$tmp/fail/TEST-b.xml" <<'EOF'
<?xml version="1.0"?><testsuite name="s" tests="1" failures="1" errors="0" skipped="0"><testcase classname="B" name="bad"><failure>boom</failure></testcase></testsuite>
EOF
: > "$tmp/empty/TEST-c.xml"
cat > "$tmp/spoof/TEST-spoof.xml" <<'EOF'
<?xml version="1.0"?><testsuite name="s" tests="1" failures="0" errors="0" skipped="0"/>
EOF
cat > "$tmp/mismatch/TEST-mismatch.xml" <<'EOF'
<?xml version="1.0"?><testsuite name="s" tests="5" failures="0" errors="0" skipped="0"><testcase classname="M" name="t1"/><testcase classname="M" name="t2"><failure>real failure</failure></testcase></testsuite>
EOF

expect 0 "verdict: PASS" "passing xml with CLI run identity gives PASS" \
  python3 tools/summarise_junit.py "$tmp/good" --out "$tmp/s1.json" \
  --run-sha deadbeef --run-id 42 --workflow-ref owner/repo/.github/workflows/ci.yml@refs/heads/main

expect 0 "verdict: PASS" "passing xml with GITHUB_* env identity gives PASS" \
  env GITHUB_SHA=deadbeef GITHUB_RUN_ID=42 GITHUB_WORKFLOW_REF=owner/repo/.github/workflows/ci.yml@refs/heads/main \
  python3 tools/summarise_junit.py "$tmp/good" --out "$tmp/s2.json"

expect 3 "missing run identity: head_sha, run_id, workflow_ref" "passing xml without run identity is BLOCKED" \
  env -u GITHUB_SHA -u GITHUB_RUN_ID -u GITHUB_WORKFLOW_REF \
  python3 tools/summarise_junit.py "$tmp/good" --out "$tmp/s3.json"

expect 3 "missing run identity: run_id, workflow_ref" "partial run identity is BLOCKED naming missing fields" \
  env -u GITHUB_SHA -u GITHUB_RUN_ID -u GITHUB_WORKFLOW_REF \
  python3 tools/summarise_junit.py "$tmp/good" --out "$tmp/s4.json" --run-sha deadbeef

expect 3 "TEST-spoof.xml" "declared tests with zero testcase elements is BLOCKED naming file" \
  python3 tools/summarise_junit.py "$tmp/spoof" --out "$tmp/s5.json" \
  --run-sha deadbeef --run-id 42 --workflow-ref wf

expect 1 "verdict: FAIL" "failing xml gives FAIL" \
  python3 tools/summarise_junit.py "$tmp/fail" --out "$tmp/s6.json" \
  --run-sha deadbeef --run-id 42 --workflow-ref wf

expect 1 "count_mismatches" "contradictory declared counts still FAIL from testcase elements" \
  python3 tools/summarise_junit.py "$tmp/mismatch" --out "$tmp/s7.json" \
  --run-sha deadbeef --run-id 42 --workflow-ref wf

if python3 - "$tmp/s7.json" <<'PY'
import json, sys
data = json.load(open(sys.argv[1], encoding="utf-8"))
assert data["totals"]["tests"] == 2, data["totals"]
assert data["totals"]["failures"] == 1, data["totals"]
fields = {m["field"]: (m["declared"], m["actual"]) for m in data["count_mismatches"]}
assert fields.get("tests") == (5, 2), fields
assert fields.get("failures") == (0, 1), fields
PY
then
  echo "ok    count_mismatches records declared vs actual in JSON"
else
  echo "FAIL  count_mismatches JSON check failed"
  fails=$((fails + 1))
fi

expect 3 "TEST-c.xml" "empty xml is BLOCKED naming file" \
  python3 tools/summarise_junit.py "$tmp/empty" --out "$tmp/s8.json" \
  --run-sha deadbeef --run-id 42 --workflow-ref wf

expect 3 "BLOCKED" "missing directory is BLOCKED" \
  python3 tools/summarise_junit.py "$tmp/nope" --out "$tmp/s9.json"

echo
if [ "$fails" -eq 0 ]; then
  echo "selftest: all cases behaved as expected"
  exit 0
fi
echo "selftest: $fails case(s) did not behave as expected"
exit 1

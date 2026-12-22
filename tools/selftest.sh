#!/usr/bin/env bash
# Self-test for every tool in this repository.
# Rule: each tool must be proven to ACCEPT good input and REJECT bad input.
set -u
cd "$(dirname "$0")/.." || exit 2

fails=0
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

expect() { # expect <expected-exit> <label> <command...>
  local want="$1"; shift
  local label="$1"; shift
  "$@" >"$tmp/out" 2>&1
  local got=$?
  if [ "$got" -eq "$want" ]; then
    echo "ok    $label (exit $got)"
  else
    echo "FAIL  $label (exit $got, wanted $want)"
    sed 's/^/      /' "$tmp/out" | head -5
    fails=$((fails + 1))
  fi
}

echo "== validate_skill =="
expect 0 "valid skills directory" python3 tools/validate_skill.py skills

mkdir -p "$tmp/skills/Bad_Name"
cat > "$tmp/skills/Bad_Name/SKILL.md" <<'EOF'
---
name: Wrong-Name
description: This skill does things.
---
no heading
EOF
expect 1 "broken skill rejected" python3 tools/validate_skill.py "$tmp/skills"

echo "== check_tool_schema =="
expect 0 "valid tool definitions" python3 tools/check_tool_schema.py examples/tools.example.json

printf '%s' '[{"type":"function","function":{"name":"shell","description":"run anything","parameters":{"type":"object","properties":{"cmd":{}},"required":["nope"]}}}]' > "$tmp/bad-tools.json"
expect 1 "dangerous tool name rejected" python3 tools/check_tool_schema.py "$tmp/bad-tools.json"
expect 2 "missing file is a usage error" python3 tools/check_tool_schema.py "$tmp/does-not-exist.json"

echo "== summarise_junit =="
mkdir -p "$tmp/good" "$tmp/fail" "$tmp/empty"
cat > "$tmp/good/TEST-a.xml" <<'EOF'
<?xml version="1.0"?><testsuite name="s" tests="2" failures="0" errors="0" skipped="0"><testcase classname="A" name="t1"/><testcase classname="A" name="t2"/></testsuite>
EOF
cat > "$tmp/fail/TEST-b.xml" <<'EOF'
<?xml version="1.0"?><testsuite name="s" tests="1" failures="1" errors="0" skipped="0"><testcase classname="B" name="bad"><failure>boom</failure></testcase></testsuite>
EOF
: > "$tmp/empty/TEST-c.xml"

expect 0 "passing xml gives PASS" python3 tools/summarise_junit.py "$tmp/good" --out "$tmp/s1.json"
expect 1 "failing xml gives FAIL" python3 tools/summarise_junit.py "$tmp/fail" --out "$tmp/s2.json"
expect 3 "empty xml is BLOCKED, not PASS" python3 tools/summarise_junit.py "$tmp/empty" --out "$tmp/s3.json"
expect 3 "missing directory is BLOCKED" python3 tools/summarise_junit.py "$tmp/nope" --out "$tmp/s4.json"

echo
if [ "$fails" -eq 0 ]; then
  echo "selftest: all cases behaved as expected"
  exit 0
fi
echo "selftest: $fails case(s) did not behave as expected"
exit 1

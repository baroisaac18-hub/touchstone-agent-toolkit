# Agent Toolkit

Reusable, testable pieces for people who build AI agents: skills an agent can load, and small tools
that check the things agents usually get wrong.

Everything here is dependency-free Python 3 (standard library only) or plain Markdown. Nothing phones
home, nothing needs a key.

## What is in here

```
skills/          agent skills, one directory each, SKILL.md inside
tools/           validators and summarisers, each with a self-test
examples/        sample inputs used by the tests
```

### Skills

| Skill | What it is for |
| --- | --- |
| [`agent-tool-gating`](skills/agent-tool-gating/SKILL.md) | Put a consent gate between the model and every mutating action |
| [`agent-workflow-design`](skills/agent-workflow-design/SKILL.md) | Plan, approve, dispatch once and resume — a loop that can be stopped |
| [`agent-management`](skills/agent-management/SKILL.md) | Delegate to sub-agents: roles, hand-offs, cost ceilings, reading results |
| [`agent-evidence-gates`](skills/agent-evidence-gates/SKILL.md) | Stop a green status from being read as a test result |
| [`mcp-tool-integration`](skills/mcp-tool-integration/SKILL.md) | Wire a tool server in with schemas that can be validated |

Each skill is a directory with `SKILL.md`: front matter (`name`, `description`) and a body an agent
reads when the description matches the task.

### Tools

| Tool | What it does |
| --- | --- |
| `tools/validate_skill.py` | Checks skill packages: front matter, name/directory match, description length, body heading, no secrets, no absolute local paths |
| `tools/check_tool_schema.py` | Checks OpenAI-style tool definitions: name pattern and uniqueness, description, JSON Schema shape, `required` entries present, dangerous names refused |
| `tools/summarise_junit.py` | Parses JUnit XML into counts bound to the run identity; refuses to pass on zero tests or unparsable XML |

## Why the tools refuse instead of warn

Every check here fails closed. A validator that only prints warnings is theatre: the pipeline stays
green and the defect ships. The exit codes are meaningful:

| Code | Meaning |
| --- | --- |
| 0 | valid / PASS |
| 1 | invalid / FAIL |
| 2 | usage error (bad path, unreadable input) |
| 3 | BLOCKED — the input needed to decide was missing |

`BLOCKED` exists because "we could not tell" is not "it is fine".

## Usage

```bash
python3 tools/validate_skill.py skills
python3 tools/check_tool_schema.py examples/tools.example.json
python3 tools/summarise_junit.py path/to/test-results --out test-summary.json
```

Run all self-tests:

```bash
bash tools/selftest.sh
```

## Design rules this repository follows

1. **A check must be proven to reject.** Each tool is tested against a deliberately broken input, not
   only a good one.
2. **No hidden state.** Tools read files, write one output file, print a verdict.
3. **Standard library only.** A validator you cannot run on a bare runner is not a validator.
4. **Text is the interface.** Skills are Markdown; tools take paths and print lines.

## Contributing

Add a skill as `skills/<kebab-name>/SKILL.md`, then run `python3 tools/validate_skill.py skills`. Add a
tool with a matching case in `tools/selftest.sh`, and make sure the case fails before your tool exists.

## License

MIT. See [LICENSE](LICENSE).

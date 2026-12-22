---
name: mcp-tool-integration
description: Wire an MCP or function-calling tool server into an agent safely, covering schema design, discovery, allow-listing and failure reporting.
---

# MCP and tool integration

Adding a tool to an agent is adding a capability to a language model. The work is mostly in what you
refuse, not in what you expose.

## Schema design

- One verb per tool. `open_settings_panel` is a tool; `do_something` is a wish.
- Names: `^[A-Za-z0-9_-]{1,64}$`, unique, and never `shell`, `exec`, `bash`, `su`, `eval`. A tool named
  after a shell will eventually be given a shell.
- Descriptions state the effect and the risk: "read-only", "mutates one field", "requires approval".
  The model reads this; it is prompt engineering, not documentation.
- Parameters: an object with typed properties and an explicit `required` list. Every `required` entry
  must exist in `properties` — a mismatch is silently dropped by some providers, not rejected.
- Never accept free-form command strings. Typed arguments let you validate; strings let the model
  invent.

## Discovery and allow-listing

Read the server's tool list at startup and validate it with `tools/check_tool_schema.py`. Then keep a
static allow-list in your own code and intersect. A server that later adds a tool must not silently
gain access.

## The three failure classes

1. **Transport**: the server is unreachable. Report it as unavailable, never as "no results".
2. **Schema**: the model produced arguments that do not validate. Refuse, name the offending field, and
   give the model the validation error so it can retry once.
3. **Effect**: the call succeeded but the world did not change. Verify after dispatch when possible, and
   downgrade the outcome rather than assuming success.

## Idempotency

The model retries. Give every mutating call an id, and refuse a second execution of the same id unless
the first one is known to have failed.

## What a good integration looks like

- Tool list validated at startup, allow-listed in code
- Every argument typed and range-checked before dispatch
- Mutating calls always go through the consent gate, one approval per call
- Failures returned with a stable code and a one-line human message
- The tool's output small enough to fit back into the context window

---
name: agent-tool-gating
description: Design consent and risk gates for agent tools so that every mutating action stops for explicit approval, and refusals are named rather than silent.
---

# Agent tool gating

A tool an agent can call is a capability you have handed to a language model. This skill covers the gate
that sits between the model's decision and the device or system change: what must be checked, in what
order, and what a refusal must look like.

## The rule that makes everything else work

The agent loop must never execute a mutating call itself. It proposes a call, the loop stops, the user
approves, and only then does a separate, narrow component dispatch it. If the loop can execute, every
other control you add is decoration.

Practical shape:

- The loop returns `PendingToolCall(name, arguments, callId)` and ends the turn.
- The UI renders the plan card: the target, the exact change, the arguments verbatim.
- Approval is recorded as a token **bound to that request** — not a boolean flag on the session.
- A resume path exists from the approved call, so the model sees its own step and continues.

## Order of checks

Cheap and certain checks first; expensive and uncertain ones last:

1. **Registry**: the tool name must be in the allow-list. Refuse unknown names by name.
2. **Shape**: arguments must validate against the declared schema. Refuse on the first violation.
3. **Policy**: the intent and the capability must be permitted for this request's autonomy level.
4. **Grants**: the OS-level permission or service the tool needs must actually be present right now.
5. **Freshness**: re-read the target state and confirm the approved target still exists, unchanged, unique.
6. **Dispatch**: exactly once, no retry, no fallback the user did not approve.

Step 5 is the one most implementations skip. It is also the one that prevents acting on a screen that
moved while the user was deciding.

## Refusals must be named

A silent refusal is indistinguishable from a bug. Every rejection returns a stable code that a log,
a test and a user message can all reference:

- `refused_unregistered` — tool not in the registry
- `refused_shape` — arguments do not match the schema
- `refused_stale` — target changed since approval
- `refused_ambiguous` — more than one target matches
- `refused_disconnected` — the required service is not connected
- `refused_shell` / `refused_wait` — a step the policy bans by name

## Evidence, not optimism

Record what was dispatched, not what you hope happened. A dispatch that was accepted is not proof the
UI changed. If a verification step is possible, run it and downgrade the outcome when it fails.

## Anti-patterns

- Treating "the API returned OK" as success.
- One approval for a whole multi-step task.
- Retrying a mutating dispatch automatically.
- Falling back to a broader capability (for example a shell) when the narrow one fails.
- Letting the model choose the tool list at runtime.

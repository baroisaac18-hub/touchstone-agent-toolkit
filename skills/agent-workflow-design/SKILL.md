---
name: agent-workflow-design
description: Structure a multi-step agent task so that each step is planned, approved, executed once and resumed, instead of one opaque run that cannot be stopped.
---

# Agent workflow design

Most agent failures are not model failures. They are workflow failures: the loop had no place to stop,
so it either did nothing or did too much.

## The shape that works

```
turn -> plan -> pending call -> approval -> dispatch -> outcome -> resume -> plan -> ...
```

Four properties matter:

1. **A place to stop.** After planning, the loop returns a pending call and ends the turn. The process
   that owns the UI decides whether to continue.
2. **Approval bound to a request.** Not a session flag. The approval records the request id; a different
   request needs a different approval.
3. **Exactly one dispatch.** No retry, no fallback to a broader capability when the narrow one fails.
4. **A resume path.** The approved outcome is appended to the history and the loop restarts from there,
   so the model sees its own step and chooses the next one.

Without (4) you do not have a loop; you have a chain of independent calls pretending to be a loop.

## Tool history wire format

When sending executed steps back to an OpenAI-compatible provider, each step is a **pair**:

- an `assistant` message carrying `tool_calls` (id, type, function name, arguments as a JSON string)
- a `tool` message carrying the matching `tool_call_id` and the result

Sending bare `tool` messages is invalid and providers may reject the whole request. Use deterministic
ids (`call_0`, `call_1`) so the pair survives a resume.

## Budgets

Every workflow needs three ceilings, or it will not terminate predictably:

- maximum turns
- wall-clock deadline per brain (a slow planner must not block the deterministic fallback)
- maximum mutating steps per task

When a ceiling is hit, return a named reason, not an empty result.

## Fallback chains

Order brains from most capable to most certain: model planner, then a constrained planner, then a
deterministic matcher. Wrap each network brain in a deadline. A failing planner must never cost you the
deterministic answer.

## Anti-patterns

- one approval for a multi-step task
- a loop that retries a mutating step
- clearing the pending call when the turn ends (the approval becomes unreachable)
- silently widening the capability when a step fails
- unbounded turns with no deadline

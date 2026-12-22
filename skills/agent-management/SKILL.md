---
name: agent-management
description: Manage a team of agents and sub-agents: define roles, hand off with enough context, bound cost, and decide when one agent should do the work instead.
---

# Agent management

Delegation is a cost, not a feature. A sub-agent gets a fresh context, so it must be told what the
parent already knows, and the parent must be able to check what came back.

## When to delegate

Delegate when the task needs a capability the current agent does not have, or when the work is long
enough that its intermediate output would pollute the parent's context.

Do not delegate when one agent can finish the job. Splitting a single-purpose task across three agents
adds three hand-off failures and returns nothing.

## What a hand-off must contain

| Element | Why |
| --- | --- |
| The goal, in the user's own words | Rewriting the goal is how scope silently changes |
| Confirmed objects: absolute paths, versions, ids | A sub-agent cannot see the parent's history |
| What is already settled | Prevents re-litigating decisions |
| What must not be touched | The cheapest guard you will ever write |
| How success will be judged | Otherwise the agent invents its own criteria |

Never paste a summary where an identifier would do. A path is smaller and more accurate than a
paragraph describing the file.

## Reading the result

Check three things before accepting a sub-agent's report:

1. **Goal**: does the output answer what was asked, not a nearby question?
2. **Artefact**: when a file was requested, is there a real path? Prose is not a deliverable.
3. **Gap**: if part failed, name the gap and route it — do not let the summary imply completeness.

A sub-agent that says "done" without an artefact is a sub-agent that did nothing.

## Cost and control

- Cap the number of delegations per task; three is generous.
- Bound each agent's wall clock, and treat a timeout as a failure with a named cause.
- Keep sub-agent contexts separate so they cannot trade unverified claims.
- Log what each agent produced, so a later question can be answered from a record rather than a guess.

## Role design

Give a role one job and a clear boundary:

- **Scout**: reads and reports. Produces no change.
- **Executor**: changes the world, only through an approval gate.
- **Reviewer**: checks an artefact against a stated rule. Never fixes what it reviews.

A single agent holding two of these roles will eventually mark its own work as passing.

## Anti-patterns

- delegating to avoid understanding the task
- passing a summary instead of the full requirement
- accepting a report with no artefact as complete
- unlimited retries of the same failing delegation
- an agent that both executes and certifies

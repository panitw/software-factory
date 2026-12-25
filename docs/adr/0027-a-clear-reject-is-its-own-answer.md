---
status: accepted
---

# A reject that says what to change is its own answer

A reject at Output Review can change approved content, such as the wording of an `AC-n`. Build can't change that, so the Intent goes `building → escalated → solution-proposed`. Before v2.25 the escalation had to ask someone a question, even when the DEV's reject had already said exactly what to change, so the factory made one up and stopped for the answer.

From v2.25, `finding escalate --decided` records that the reject decides it. The round in `escalations.md` has `### What was decided` instead of a question, and `intent advance <ID> solution-proposed --by dev` takes the reject's own words as the answer. The agent runs both and goes on to design.

- **Only a reject qualifies.** The helper refuses `--decided` when a Finding in the escalation came from a Review Lens or the gate, or when another group still needs the DEV.
- **The DEV still approves the result.** The changed Intent and design go through Technical Review and the DEV's approval before build, as after any escalation.
- **What the reject doesn't mention stays as approved,** and the round says so, where the DEV can see it.

## Considered Options

- **A direct `building → solution-proposed` transition.** It says what happens more plainly, but it changes the lifecycle, a major version, for the same stops and the same approvals.
- **Ask the DEV to confirm the new wording first.** Rejected because the DEV sees that wording at the approval of the solution anyway.
- **Let the helper judge whether a reject is clear.** It can't read meaning. The agent judges it, and the helper checks where the Findings came from.

## Consequences

- When a reject leaves open what should happen in a case it touches, it is still a question. An agent that misses one shows its reading at the approval of the solution, later than a question would have.

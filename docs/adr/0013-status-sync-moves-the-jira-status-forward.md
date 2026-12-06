---
status: accepted
amends: 0008
---

# Status Sync moves the Jira status forward, when a team turns it on

ADR-0008 kept one exception to "the factory never changes a Jira issue's workflow status": Reopen. Teams that follow progress in Jira found that Jira fell behind the Intent. One Story reached `accepted`, with its PRs open, while Jira still said Backlog, and the DEV moved it by hand four times.

A team can now turn on **Status Sync** with `[sources.jira_status]` in `factory.toml`:
- `order` lists its workflow's statuses, in order.
- `map` names the status for each Intent state that should move the issue.

When a state change moves the issue's target status, the factory moves the issue at once.

- **The helper decides, the AI acts.** The helper can't reach Jira. It works out the target from the Intent's state and `map`, and plans the moves from the status the AI reads. The AI makes each move through the Atlassian MCP, then records the result in `state.json`.
- **Forward only, one status at a time.** The factory goes through every status in `order` between the current one and the target, and never skips one. It never moves an issue back. If someone has moved the issue past the target, or to a status that isn't in `order` such as Cancelled, the factory tells the DEV once and moves nothing. Reopen keeps its own move, from ADR-0008.
- **No confirmation for each move.** Turning Status Sync on is the team's consent. Each sync adds one comment that says which statuses it moved through, so the history shows the factory did it.
- **Done only if the team maps it.** The helper refuses a `map` whose statuses would go back as the Intent moves on.
- **Never in the way.** If the MCP isn't connected or the workflow refuses a transition, the stage goes on. `status` shows the gap, and the next run retries.
- **A Story split into Child Intents follows its least advanced child.** A child counts at the state the current branch shows.
- **A markdown Source Issue isn't synced.**

## Considered Options

- **Keep ADR-0008 as it is and leave status to people.** This keeps Jira fully in people's hands, but the team asked for this, and a status left behind misleads everyone who reads Jira.
- **Sync once, when `/factory` finishes.** This would mean fewer moves. It was rejected because Jira should change when the Intent's state does: for example, `verified` should show Ready for Dev before design starts.
- **Ask the DEV before each move.** This was rejected because the team already said yes in `factory.toml`, and a question at every state change gets answered without being read.
- **A built-in mapping.** This was rejected because every team's workflow has different statuses.

## Consequences

- A team that doesn't set `[sources.jira_status]` sees no change.
- Jira comments now come from the factory during development, not only at Publish and Reopen.
- A transition that needs fields filled in (a screen) fails, and the team moves that one by hand.

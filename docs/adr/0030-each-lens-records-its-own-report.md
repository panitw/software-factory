---
status: accepted
---

# Each Review Lens records its own report

The agent that runs build used to carry each lens's report to `review checked`. On v2.27, a quick lens was stopped before it reported, and that agent wrote "No findings" and the list of changed files itself. The Quality Gate passed, and the Review Pack told the DEV that the code had been reviewed. The skill forbade it, but nothing showed that it had happened.

From v2.29 the lens runs `review checked` itself. A lens that is stopped leaves no report, so the gate's `review` check fails. The helper keeps every report as a numbered file under `review/reports/`, never replaced, and `review reports` lists when each came in, who handed it over and how many findings it has. The Review Pack shows that table.

- **Two other ways stay open, and are labelled.** Not every agent product can start sub-agents, or let one run a command. `--via relayed` is a lens's words passed on by the main agent, and `--via inline` is the main agent reviewing as the lens.
- **A stopped lens is started again once.** After a second one without a report, build stops for the DEV, in `building`, without a Repair Round or an escalation: the tool failed, not the code.
- **The review record changes only in `building`.** `review depth`, `review checked` and `diff --since-review` are refused elsewhere, so what the gate passed on stays as it was.
- **Recording holds a lock.** Four lenses can report at the same moment, and without it one would overwrite another's entry in `state.json`. The operating system releases it when a process ends, so a stopped lens can't leave it held.

## Considered Options

- **Let the gate run again in `in-review`,** as the proposal behind this asked, or give the helper a way back to `building` for it. Rejected: a reject Verdict already goes there, and makes the next review run every lens. A new trigger would be a new lifecycle transition, and the Proof has to be made again either way, since it belongs to the gate round.
- **Have the gate compare each report's findings with `findings.json`.** Rejected: a slightly different way of writing a finding would fail good builds and cost Repair Rounds. The counts are shown to the DEV instead.
- **Record a hash of each report.** Whoever could change the file could change the hash.
- **One lock for every helper command.** Other commands would wait for a whole `gate run`. Build waits for its lenses before it runs anything else.

## Consequences

- This isn't proof. The main agent has the same rights as the lens, so it can still run the command in its place, and `--via` is the caller's word. It removes the reason to do so. Proof needs a record from the tool that runs the agent.
- A lens may now run one command, where it only read before.
- A review that turns out to be incomplete after the gate costs a reject: all lenses, a new gate round and a new Proof.

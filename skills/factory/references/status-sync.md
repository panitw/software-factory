# Status Sync

Status Sync moves a Jira Source Issue's workflow status forward to the status the team mapped to its Intent's state (v2.6, ADR-0013). A team turns it on with `[sources.jira_status]` in `factory.toml`:

```toml
[sources.jira_status]
order = ["Backlog", "Requirement Analysis", "Ready for Dev", "In Progress", "CODE REVIEW", "Done"]
map = { gathered = "Requirement Analysis", verified = "Ready for Dev", solution-approved = "In Progress", in-review = "CODE REVIEW" }
```

- `order` lists the workflow's statuses in the order Jira moves through them.
- `map` names the status for each Intent state that should move the issue. A state that isn't in the map keeps the status of the last mapped state before it.

An issue type with a workflow of its own, such as Bug, gets its own table of the same shape (v2.8). Any other type uses the main one:

```toml
[sources.jira_status.Bug]
order = ["Open", "Analysis", "Fixing", "CODE REVIEW", "Ready to Test", "SIT Testing", "Done"]
map = { verified = "Analysis", solution-approved = "Fixing", in-review = "CODE REVIEW" }
```

The helper picks the table from the issue type `intent new --issue-type` recorded, so you sync a Bug the same way as a Story. A status that's in neither table's `order`, such as Reject or Deferred, is `unknown`: tell the DEV, and move nothing.

Turning it on is the team's consent, so you don't ask the DEV before a move.

## When to sync

Sync when a `factoryctl` command prints a line starting with `jira:`. This happens when a state change moves the issue's target status, and again on every command after a sync that didn't finish. Sync before you go on with the stage, so Jira changes the moment the Intent's state does.

## How to sync

1. **Read the status.** Use the Atlassian MCP to read the issue's current status. The issue is the key the `jira:` line names.
2. **Plan.** Run `factoryctl jira plan <ID> --current "<status>"`. It answers with one action:
   - **`move`**: go on to step 3.
   - **`none`**: the issue is already where it should be, or the factory put it further on. Record it (step 5) and say nothing.
   - **`ahead`**: someone moved the issue past the target. Tell the DEV in one line, for example "PAY-182 is already CODE REVIEW in Jira, so I left it there". Don't move it back. Record it (step 5).
   - **`unknown`**: the issue's status isn't in `order`, such as Cancelled. Tell the DEV in one line, and don't move it. Record it (step 5).
3. **Move, one status at a time.** Go through `steps` in order. For each step, read the issue's transitions through the MCP, then make the one transition that leads to that status. Never skip a status, and never use a transition that leads somewhere else.
4. **Comment once.** After the last step, add the plan's `comment` to the issue as one comment. Write it in the workspace's language (`[workspace] language`), keeping the status names exactly as Jira shows them. Example: "Software Factory: PAY-182 is verified. Moved Requirement Analysis → Ready for Dev."
5. **Record.** Run `factoryctl jira synced <ID> --status "<status the issue is at now>"`.
6. **Tell the DEV** in one line what moved, for example "Jira PAY-182: Requirement Analysis → Ready for Dev".

## When a sync fails

If the MCP isn't connected, or the workflow refuses a transition:
- Say so in one line and go on with the stage. A sync never stops the stage.
- Record the status the issue reached, if you read it.
- `factoryctl status` shows the gap until a later run finishes the sync.

## What Status Sync never does

- **It never moves a status back.** Reopen moves the issue to `jira_reopen_status`, and asks the DEV first, as `/factory` step 9 says.
- **It never changes anything else in the issue,** such as its description, fields, assignee or links.
- **It never syncs a markdown Source Issue.**
- **It never moves an issue to Done, unless the team mapped Done in `map`.**

A Story split into Child Intents follows its least advanced child. The helper works this out for you, so sync a Child Intent's issue the same way.

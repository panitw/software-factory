> Part of `factory`, read only when its `SKILL.md` says so (v2.30). Its ground rules apply here too. Paths are relative to the folder of that `SKILL.md`, and a step or section not found here is there.

## 10. Housekeeping

Housekeeping (v2.7, ADR-0014) tidies the workspace after Publish. The DEV asks for it: the factory never runs it on its own.

1. **Dry run.** Run `factoryctl housekeeping`. It changes nothing, and lists:
   - **Archive:** each group (a top-level Intent with its Child Intents) to move to `intents/_archive/<EPIC>/`. The newest `[housekeeping] keep_published` published groups (5 unless set) stay where they are. A group moves only once every member is published.
   - **Epic folders** (v2.18, ADR-0021): each published group still in the layout from before v2.18 (`intents/<ID>/`), or whose Epic changed at Publish, moves into `intents/<EPIC>/`, and its Epic is recorded in the top-level Intent's `state.json` when it wasn't. A group with a member under way never moves. The helper reads a markdown Source Issue's `epic` front matter itself. A Jira one is listed as **waiting for its Epic**: for each, read the Source Issue through the Atlassian MCP and get its parent's key, issue type and summary, then run the dry run again with `--epic <ID> <KEY> "<issue type>" "<summary>"` for each. The helper refuses a parent that isn't an Epic. Only when Jira shows no parent Epic and the DEV agrees it has none, give `--no-epic <ID>`: the trail goes to `intents/_no-epic/`, and every run lists it until someone gives it an Epic in Jira and you run it again with `--epic`. Never guess an Epic, and never take it from `source.md`.
   - **Attachments** to move after them on this machine. They stay out of git (ADR-0011), so git doesn't move them: the dry run lists those of trails it is about to move as "then, once merged", and the first run after the merge moves them.
   - **Local branches** to delete: the branches the trails name, in the workspace and in each App repo, once their pull request merged with the branch's last commit as its head (on GitHub), or once they are merged into the Base Branch (without GitHub).
   - **Skipped** branches, each with its reason: checked out, not merged, or with commits origin doesn't have.
   - **Merged branches on origin**, with the command to delete each.
2. **Confirm once.** Show the list in plain terms, and ask: "Shall I do this?" Nothing else needs a yes.
3. **On yes,** run `factoryctl housekeeping --apply`, with the same `--epic` and `--no-epic` options as the dry run, and report what it did:
   - **The archive, the moves into Epic folders and the Epics recorded** are one commit, `chore: housekeeping`, on a branch of its own (`chore/housekeeping-<date>`), made from the Base Branch without switching the DEV's checkout. On GitHub the helper pushes it and opens its pull request; without GitHub it names the branch to merge. People merge it, as any workspace pull request. Until it merges, a new run doesn't archive again. Once it has merged, the next run moves the attachments and deletes that branch.
   - **Remote branches are never deleted by the factory.** Give the DEV the commands the helper listed, and suggest turning on GitHub's "Automatically delete head branches" in each repo's settings, so a merged branch goes from origin by itself.
   - Every action is logged to `.software-factory/cache/housekeeping.log`, with each branch's last commit, to restore it from.

An archived Intent, or one not moved yet, is still found everywhere: `status <ID>`, a `depends_on`, the SDS, and Reopen, which brings its group back first (step 9).

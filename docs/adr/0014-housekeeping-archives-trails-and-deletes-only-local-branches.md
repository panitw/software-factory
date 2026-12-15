---
status: accepted
amends: 0006, 0012
---

# Housekeeping archives Intent Trails, and deletes only local branches

ADR-0006 keeps every Intent Trail in the Factory Workspace after Publish, and ADR-0012 gives every Intent an Intent Branch, in the workspace and in each App repo it changes. Neither says when either goes away. One team had 17 trail folders after two weeks, 8 of them published, and every published Intent left its branches behind: the workspace's, one per App repo, and one per Reopen. With 1–4 Child Intents per Story and 1–3 repos each, that is hundreds of branches within a few sprints, and the open Intents get harder to find, in the IDE and in `status`.

`/factory housekeeping` (`factoryctl housekeeping`) tidies both. The DEV runs it. A dry run lists what it would do and why it skips the rest, and `--apply` does it after one yes.

- **Archive, don't delete.** The newest `[housekeeping] keep_published` published groups (5 by default) stay at the top of `intents/`. Older ones move to `intents/_archive/<ID>/`, and a trail never changes. A group is a top-level Intent with its Child Intents. It moves only once every member is published, and it is ordered by its last member's publish. One lookup finds a trail in either place, so `status <ID>`, `depends_on`, the Technical Record backfill and Reopen all still find it. `status` lists only what is at the top, and counts the rest.
- **The move merges like any workspace change.** `git mv` keeps each trail's history. The move is one `chore: housekeeping` commit on `chore/housekeeping-<date>`, made in a temporary worktree from the Base Branch, so the DEV's checkout never switches. It becomes a pull request on GitHub, and a branch to merge without one. A new run waits until it has merged.
- **Reopen brings the whole group back,** as the first commit on its new `-r<n>` Intent Branch, so a group is never split between the two places.
- **Delete only local branches, only the ones the trails name, and only once merged.** Candidates come from `state.json` (`repos.<repo>.branch`, `workspace_branch`, and past cycles in `deliveries`), never from branch names, so `develop`, `factory/gates` or `chore/*` are never touched. On GitHub a branch counts as merged when its pull request merged **with the branch's last commit as its head**, which also covers squash merges and catches a commit added after the PR. Without GitHub, it counts as merged when it is in the Base Branch. A branch that is checked out, or has commits origin lacks, is skipped with the reason.
- **The factory never deletes a remote branch.** It lists the merged ones with the command to delete each, and the setup recommends GitHub's "Automatically delete head branches".
- **Logged, not committed.** Each action, with the branch's last commit, goes to `.software-factory/cache/housekeeping.log`. A published trail is on the Base Branch, so writing there would need a commit of its own.

Considered and rejected:
- **Only filter `status`.** This leaves the trails where they are, but the folders keep growing in the IDE.
- **Delete published trails,** since Jira and Confluence hold the record (ADR-0003). The trail is also the audit record of how the work was done (ADR-0006), and Reopen starts from it.
- **Delete remote branches too, after a yes.** That would be the helper's first push that destroys something, on a branch other people may still use. GitHub already does this safely when a pull request merges, and a deleted branch can still be restored from its pull request.
- **`git branch --merged`.** A squash merge isn't an ancestor, so this would miss most merged branches, or with `-D` delete unmerged ones.
- **Commit the archive straight to the Base Branch.** It is usually protected, and every other workspace change reaches it through a pull request.

Consequences:
- A DEV's attachments (ADR-0011) stay behind when git moves a trail. The next run on that machine moves them after it, and `.gitignore` gains `.software-factory/intents/_archive/*/attachments/`.
- Remote branches left from before, or in repos without the GitHub setting, stay until someone deletes them.
- Each run that archives makes a workspace pull request, which someone has to merge.

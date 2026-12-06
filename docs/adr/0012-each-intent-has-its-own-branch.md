---
status: accepted
amends: 0006
---

# Each Intent has its own branch, in the workspace as in its App repos

ADR-0006 commits each Intent Trail to the Factory Workspace, but on whatever branch the workspace is on. In practice that is the Base Branch, so every Intent's unfinished documents land there unreviewed. Several DEVs share one workspace, each in their own clone or worktree, and their trail commits then meet on one branch. There is also no way to tell that an Intent is already being worked on, or to hand an unfinished one to someone else.

Each Intent now has an **Intent Branch** in the workspace, named exactly like its branches in the App repos.

- **Created at intake, not at build.** `intent new` creates the branch from `origin/<base_branch>`, named by `branch_pattern`, with `-r<n>` after Reopen n. The App repos keep creating theirs at `branch create`, so the name is the same everywhere. The Trail is committed only on its Intent Branch. A command that would commit an Intent's Trail refuses while the workspace is on another branch; `state.json` records the branch. Batch intake switches the workspace to each Intent's branch in turn, and only when the working tree is clean.
- **One Intent, one branch, one person at a time.** `intent new` refuses when a branch for the ID already exists, locally or on `origin`. It points to `intent checkout <ID>`, the only way to take over an unfinished Intent. `intent checkout` switches the workspace to the Intent Branch, or with `--worktree <path>` creates a worktree there and clones the submodules. It also puts each plan repo on its own Intent branch from `origin`. It refuses a dirty tree, and a branch already open in another worktree, naming where. Git allows a branch in only one worktree, so on one machine that also keeps two people off one Intent. A handover across machines or worktrees needs the App branches pushed, since every worktree has its own submodules. The workspace branch needs pushing only across machines. The helper pushes the Intent Branch only in `pr workspace`, as it pushes App branches in `pr open`.
- **Read only what is merged.** Skills and the helper read other Intents' Trails only from the current branch, that is, those merged into the Base Branch plus the Intent's own. `status` lists each unmerged Intent Branch, local or on `origin`, as in progress. It shows the worktree for a local one, and never reads the files inside.
- **A Reopen gets a new branch too,** `-r<n>`, started from the Intent as it merged into the Base Branch, or from its own branch when the workspace is on it. While that branch is unmerged, the Intent's dependents wait for it, which the helper tells from the branch name alone.
- **Child Intents mirror their App branches.** Each Child Intent gets its own Intent Branch from the Base Branch, as in the App repos. Its folder is created when the parent's breakdown is approved, so the parent's branch merges into the Base Branch at `broken-down`. A child starts only once that has happened.
- **Rebase and check again before merging.** When the Intent is `published`, the helper opens the workspace pull request on GitHub, or lists the branch with `git_host = "none"`. It first requires the branch to contain `origin/<base_branch>`. A conflicting Technical Record ledger is rebuilt from the Trails, and the diagram and Field Mapping conflict checks of Publish run again. In the App repos, a passing Quality Gate requires each branch to contain `origin/<Base Branch>`. A branch that doesn't fails that check, and the fix is a Repair Round that rebases and runs the gates again.
- **Intents created before this change** stay where their Trails are. `intent checkout <ID>` gives an unfinished one its Intent Branch from the current Base Branch, and records it. Its earlier commits stay on the Base Branch.

Considered and rejected:
- **Keep one branch for every Trail.** That is the status quo: unreviewed documents on the Base Branch, and no signal that an Intent is taken.
- **A worktree per Intent, always.** The helper would manage directories and submodule clones for every Intent, even for a DEV who works on one at a time. Worktrees stay an option of `intent checkout`.
- **Child Intents on the parent's branch** (workspace and App repos), merged into the Base Branch once, when every child is done. That changes what `merged` and `published` mean for a child, and the Publish and `depends_on` guards that rely on them. It is a lifecycle change for a major release, and is deferred.

Consequences:
- DEVs push the Intent Branch, and the workspace's history lives on many branches until each merges.
- Publish runs in turn: a second Intent rebases on the first one's merged ledger before its pull request merges.
- Every DEV runs `intent checkout` once for each unfinished Intent created before this change.
- A Repair Round spent on a rebase counts towards the repair cap.

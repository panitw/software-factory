---
status: accepted
supersedes: 0004
---

# App repos are submodules inside the Factory Workspace

ADR-0004 cloned each App repo beside the workspace folder and listed them in `repos.txt`, following the team's `vrm-workspace` convention. Trying it on a real workspace showed that the layout works against the tools around it. The repos landed among unrelated folders. An editor opened on the workspace couldn't see them, so a separate `.code-workspace` file had to be found and opened. Opening that file then moved the agent's working folder, so the skills installed in the workspace stopped showing. A joining DEV also had a separate clone step.

The App repos are now **git submodules at the workspace's top level** (`vrm-workspace/vrm-api/`). Everything sits in one folder: one `git clone --recurse-submodules`, one folder to open, and the skills installed in the workspace work. `/factory init` is the single command to get started. It clones any submodule that's missing and puts each clean repo on its Base Branch, up to date with `origin`.

- **`.gitmodules` is the list of repos.** It records each repo's `url` and its `branch`, which is the Base Branch. `repos.txt`, `repo_root`, `workspace sync` and the generated `.code-workspace` file are gone.
- **The workspace doesn't track the commit a submodule points at.** Each submodule has `ignore = all`, and the factory never commits submodule updates. Otherwise every Intent commit would leave the workspace modified. What matters is the Base Branch, which `branch create` fetches from `origin`.
- **GitHub repos use HTTPS URLs** (`https://github.com/<org>/<repo>.git`), which work for anyone signed in with `gh` after `gh auth setup-git`. Without GitHub, the DEV gives each repo's URL or path.
- **The workspace commits its skill install** (`.agents/skills/`, `.claude/skills/`, `skills-lock.json`), so a clone already has `/factory` at the version the team pinned.

Considered and rejected:
- **Keeping siblings with a generated `.code-workspace` file.** That is what failed.
- **Cloning the repos into a gitignored folder of the workspace.** That's simpler for git, but a joining DEV would still need a clone step that `git clone` doesn't do. The team would also have no shared, reviewed list of repos.

Breaks with ADR-0004: the team's existing `make sync` scripts read `repos.txt`, and they don't work with this layout. Nobody uses the factory for real yet, so there's no migration.

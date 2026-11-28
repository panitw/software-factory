---
status: superseded by ADR-0005
---

> **Superseded by [ADR-0005](0005-app-repos-are-submodules-of-the-workspace.md):** App repos are now submodules inside the workspace, not sibling clones listed in `repos.txt`. The rest of this decision stands: the workspace is a committed, shared repo that holds the configuration, write modes and gate commands.

# A Factory Workspace is a shared team repo with App repos cloned beside it

This follows the pattern the teams have just established with `vrm-workspace`. A Factory Workspace is a committed git repository that lists the repos of the Apps it works on. Those repos are cloned as **siblings** of the workspace folder, not inside it. The factory's configuration lives in the workspace repo and is reviewed like code: Apps, repo write modes, gate commands, KB locations and publish targets. Intent Trails live there too, but gitignored (ADR-0003).

The existing `repos.txt` stays the clone manifest. Gate commands are declared per repo in the workspace's `factory.toml`, not in each code repo. The workspace repo is just as reviewed as a code repo, and no App repo has a gate file today. A repo may later add its own gate file, which can only tighten them. A `write` repo with no gate commands fails the Quality Gate.

Each repo carries a write mode. Only `write` repos may be changed by the factory. A `read` repo, such as deployment or Kubernetes config, may be changed only when the approved Technical Solution names it and the DEV confirms. Any repo not explicitly set to `write` is `read`.

This plugin replaces the trial `/factory` skill in `vrm-workspace` (branch `develop_init_skill`). It does not depend on BMad.

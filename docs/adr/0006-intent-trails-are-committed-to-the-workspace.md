---
status: accepted
amends: 0003
---

# Intent Trails are committed to the Factory Workspace

ADR-0003 kept each Intent Trail as gitignored working state, which meant a trail was lost with the machine it was on, other DEVs couldn't see it, and nothing recorded how an Intent reached its Verdict. The trail is now committed to the Factory Workspace repo, which ADR-0004 and ADR-0005 already made shared, and it is kept after Publish as the working and audit record. Jira (the Delivery Record) and Confluence (the App pages) remain the record for business readers. The code repos still hold only code and repo-bound Design Artifacts.

- **The helper commits.** When an Intent is created, and on every state transition, it commits `intents/<ID>/` to the workspace repo, with the message `<ID>: created (gathered)` or `<ID>: <from> → <to>`. At `broken-down` the commit also holds the new Child Intents' folders. The commit is local, and the DEV pushes the workspace. The trail's history therefore matches the lifecycle exactly.
- **Secrets stay out, deterministically.** The helper scrubs gate output against `secret_patterns` before writing it (`[redacted: pattern n]`). It refuses to commit any trail file that still matches a pattern. `cache/` stays ignored.
- **One DEV per Intent is the norm.** Two clones advancing the same Intent conflict on `state.json`, and people resolve the conflict in git. The helper refuses to run on a `state.json` that has conflict markers.

Considered and rejected:
- **Commit the trail to the App repos.** ADR-0003 rejected this because it fills the code repos with process files. That reason still holds; the workspace repo has no such cost.
- **Skills or the DEV commit.** Commits would then depend on AI judgement or memory. Lifecycle bookkeeping belongs in the helper.
- **An Intent owner field.** Locking an Intent to one DEV is a bigger feature than this needs for now.

Consequences: the workspace repo now holds Source Issue snapshots, including Jira comments, so access to it should match access to the Jira project. Workspace history grows with every transition.

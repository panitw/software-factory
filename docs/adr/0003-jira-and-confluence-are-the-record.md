---
status: accepted, its Intent Trail part superseded by ADR-0006, amended by ADR-0008 (Reopen moves the Jira status), its App page part superseded by ADR-0009 (the Technical Record)
---

# Jira and Confluence are the permanent record; the repo holds only code and Design Artifacts

An Intent's process trail (Intent, Impact Analysis, Technical Solution, Development Tasks, Findings, Verdicts) is kept as gitignored working state in the Factory Workspace. It is never committed. A Design Artifact that belongs to one repo, such as the API spec of the service that serves it, is committed in that repo in the same PR as the code. App-level Design Artifacts, such as cross-repo sequence diagrams and architecture decisions, are not committed: Apps don't have doc repos yet. They stay in the Intent Trail until Publish, and from then on live only on the App's Confluence page. After every PR of the Intent has merged, one retryable Publish step does two things. It writes the Delivery Record to the Story's Jira issue, as a comment plus attachments that leave the description untouched. It also updates the marked factory-owned sections of each affected App's Confluence page, which is that App's Existing Apps KB entry. The Intent is done only when every target has been written.

## Considered Options

- **Commit the trail to the repo.** This was rejected because it fills the code repo with process files, and Jira is already the place the organisation looks for the history of a Story.
- **Publish at Output Review acceptance.** This was rejected because Confluence would then document code that might never merge.

## Consequences

If a developer's machine is lost before Publish, that Intent's trail is lost with it. Because Stories are small, this was accepted. Nothing appears in Jira until the very end, so Enrichment questions to the PO travel outside Jira.

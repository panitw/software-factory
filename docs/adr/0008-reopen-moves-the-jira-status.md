---
status: accepted, amended by ADR-0013 (Status Sync moves the status forward, when a team turns it on)
amends: 0003
---

# Reopen moves the Jira status back

The factory never changes a Jira issue's workflow status. That is how ADR-0003 keeps Jira the team's record. Reopen (ADR-0007) is the one exception: a reopened issue that still shows "Done" would mislead everyone who reads Jira.

At Reopen, the factory moves the Source Issue to the status named in `[sources] jira_reopen_status`, such as "In Progress". It also adds a comment with the reason, who found the problem and who reopened it. Both writes need the DEV's yes, given in the same confirmation.

The exception is kept narrow:
- **Without `jira_reopen_status`,** the factory changes no status and only adds the comment.
- **If the workflow refuses the transition,** the factory reports it, and the Reopen still happens.
- **The factory never moves a status forward.** After the reopened Intent is published again, the team moves the issue on, as it does for a first delivery.
- **A markdown Source Issue isn't edited.** The Reopen is recorded in the Intent Trail.

## Considered Options

- **Comment only, and leave the status to people.** This keeps the old rule whole, but this team wants the reopened issue to read as in progress at once, and that status is easy to forget.
- **Also set a "Done" status at Publish.** This was rejected because it widens the exception to every Intent, and Jira workflows and team habits for closing an issue differ.

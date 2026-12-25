---
status: accepted
amends: 0009
---

# A Child Intent's SDS pages are written with its last sibling

Every **Child Intent** publishes on its own, and before v2.19 each one wrote the App's SDS to Confluence: the shared pages (4.2 Application Architecture, 4.3, 4.4, 4.6, page 7, Test Coverage and the change record), its parent's page and its own. A shared page changes with every child, so skipping a page whose digest is unchanged doesn't help. In one team's workspace, six children of one parent published on one day. The Architecture page alone was written six times, about 612,000 characters in all, and nobody opened Confluence in between. Every page also passes through the model twice: the agent reads its `html` from the helper and sends it through the Atlassian MCP. A child's Publish was the most expensive step of its loop, and it made no decisions.

From v2.19, `[publish] children = "with-parent"` is the default. A Child Intent's `confluence:<APP>` target is **held** while any of its siblings isn't published yet. Held counts as written: the child becomes `published` and its Intent Branch merges as before. The last sibling to publish writes the whole group: the shared pages once, the parent's page once and every child's page once. Its `build()` always includes every published sibling's page, and the page digests decide which are written. It writes to every App that a held sibling changed, even an App it doesn't change itself. Everything else about a child's Publish stays per child: `publish plan` applies the delivery to each App's ledger and runs reconcile, the Delivery Record goes to the parent's Jira issue, and the `record:` and `local:` targets are written.

- **One rule, no special cases.** A child holds when a sibling is unpublished, and writes otherwise. A Child Intent reopened after its parent was published sends the parent back to `broken-down` and is then the only unpublished child, so it writes. A workspace that switches to `each` while a group is under way has its next child write the pages the earlier ones held.
- **A held target stays held.** The group's Publish doesn't edit its siblings' `publish.json`. The ledger records which Intent wrote each page.
- **A group that waits too long.** `/factory <PARENT> publish` writes the held children's pages now. It runs like a Service Request's review and release (ADR-0019): on a `chore/sds-<PARENT>-publish` branch with its own workspace pull request, and Publish of any other Intent waits until that merges. The parent's state doesn't change.
- **The Delivery Record says so.** For a held child, the helper adds a line saying that the SDS pages are written once every Child Intent of the parent is delivered. `/factory status` shows on the parent's line how many children wait.

## Considered Options

- **Keep `each`, one write per child, as the default.** Rejected because nobody reads the SDS while the children are still being built, and PO, BA and QA follow progress in Jira, which still gets one comment per child. A team that needs Confluence to match the code at every child sets `children = "each"`.
- **Send the pages without passing them through the model.** That would cut the token cost without delaying anything. It isn't possible: Jira and Confluence are reached only through the host agent's Atlassian MCP, never by the helper with a token of its own. (Since v2.30 an agent whose code can call its MCP tools does this: ADR-0033.)
- **Only make the pages smaller** (from the same feedback). v2.19 does that too: 4.2 lists decisions as a table, and `publish plan` warns about large pages. But smaller pages are still written once per child. The two changes reduce different factors and work together.
- **Hold Stories of the same Epic as well.** Rejected because an Epic has no end the loop can see, while a parent's children do: when the last one is published.
- **A lifecycle state for a delivered child whose pages wait.** Rejected because it would be a major version for what is only a Publish target's bookkeeping. The child's lifecycle is unchanged.

## Consequences

- Confluence is behind the code until a parent's last child is published. Jira is not, and the local target is not: neither is held.
- The last child's Publish writes more pages than before, at most once each. It may name an App among its targets that it didn't change.
- `publish.json` has a fourth status, `held`, beside `pending`, `ok` and `failed`. Every check that waited for `ok` now accepts `held` too.

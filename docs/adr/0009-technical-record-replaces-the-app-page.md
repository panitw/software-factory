---
status: accepted
amends: 0003
---

# The Technical Record replaces the App page

ADR-0003 published Design Artifacts into factory-owned sections of one Confluence page per App. One page couldn't show an App's current architecture, the current state of every API and the history of each Intent without becoming an ever-growing list. Each App now has a **Technical Record**: a tree of generated pages under a root page that the DEV chooses for that App when it is added. The root can sit anywhere in the App's space. Under it:

- an Architecture page: the current component diagram, state diagrams, architecture decisions and change log
- an ER diagram page: the App's current ER diagram
- APIs: a page per service, and under it a page per API path with all of its methods, each with its sequence diagram
- Intents: a page per Intent that changed the App, with Child Intents as sub-pages

The Technical Record is also the Existing Apps KB that design reads.

- **The factory owns every page below the root outright.** It regenerates each page in full on every Publish, and a banner on the page says that edits will be overwritten. The root page and its text belong to people. The factory never writes to it, and design reads that text as the App's overview. Pages are found by the IDs recorded in the Factory Workspace once they are created, never by title, so people can rename or move them.
- **API pages come from the merged spec.** At Publish, the helper reads each touched repo's `api_spec` from the Base Branch and regenerates every path page, so a page matches the code even after changes made outside the factory. An Intent page keeps the Intent's own copy of what it changed.
- **Nothing is deleted.** The page of a path that is removed from the spec is kept, with `[DELETED]` before its title and a banner naming the Intent that removed it.

## Considered Options

- **Keep marked sections, on more pages.** People could write next to the factory's content, but every Publish would have to read and merge every page. Whole-page ownership lets the helper render each page deterministically and test it offline.
- **One root per Factory Workspace.** It is simpler to configure, but an App usually has a Confluence space of its own, and teams want its technical pages inside that space.
- **API pages from the trail's copy of the spec.** This is what ADR-0003 did, but such a page only shows the paths the factory last changed, and it falls behind on changes made outside the factory.

## Consequences

- An Intent that spans Apps gets a page in each App's Technical Record, showing only that App's changes, with links between the pages.
- A component or ER diagram that an Intent writes is the whole App's diagram after the change, not a delta, because the Architecture and ER diagram pages show it as the current diagram.
- App-wide pages are rebuilt from every published Intent's trail in the Factory Workspace, so Publish refuses while the workspace is behind `origin`. Otherwise a DEV who hasn't pulled would drop teammates' entries.
- When another Intent has published a whole-App diagram since this Intent's design read it, Publish stops. Accept merges the two diagrams and publishes only after the DEV says yes.
- Existing App pages aren't migrated automatically. `confluence_page_id` is replaced by the App's root. When the old App page is kept, the factory names the sections it used to own there and offers to remove them. It removes nothing without the DEV's yes, and the same goes for old local `published/<APP>.md` files.

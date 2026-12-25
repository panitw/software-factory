---
status: accepted
amends: 0009, 0010
---

# The SDS follows a Template Application Structure

Before v2.16, the factory's Technical Record (ADR-0009) was a tree of its own, `<APP> · Architecture / ER diagram / APIs / Intents / Tests`. An application's design documentation holds more than that: its business objective, approvals, guidelines, operations and service levels, which people write. With the factory's pages in a separate tree, an App had two descriptions of itself, or one with holes in it.

From v2.16, each App's Technical Record is laid out in one numbered template for an application's whole design documentation, the Template Application Structure, and is called the **SDS** (System Design Spec). The helper still renders every page it owns from the ledger, deterministically, and writes them through the host agent's Atlassian MCP.

- **One App, one Confluence space.** Template titles are exact, such as `4.3 ER Diagram`, and Confluence titles are unique in a space, so two Apps can't share one. Each App records its `confluence_space`, and the factory drops the `<APP> · ` title prefix.
- **The factory owns these sections:**
  - 4.2 Application Architecture: the component, state and data flow diagrams, and the architecture decisions.
  - An `RFC No. [<SR>]` page per **Service Request** under 4.2, with its Sequence, ER and Flow Diagram pages.
  - 4.3 ER Diagram.
  - 4.4 Data Dictionary/Data Catalogue, drawn from the ER diagram.
  - 4.6 API Specification / Swagger, with a page per service and per API path.
  - 7. Change History & Traceability: the Service Request table, a change record per Service Request with a page per Intent under it, and Test Coverage.
- **People own every other section:** the root page and sections 1, 2, 3, 4.1, 4.5, 4.7, 4.8, 5 and 6. `/factory init` finds the template's structure in the App's space, or offers to create it once from `references/application-structure.toml`. It never writes those pages again. `4. Implementation` is created once in the same way when it is missing.
- **A Service Request groups Intents.** Its number (`SR-…`) is the business's request in the service desk. It is read from the Source Issue or its Epic. Several Stories usually deliver one Service Request, which has one change record and one RFC. An Intent with no Service Request stands in for one under its own ID.
- **Every field on a factory page has a source the helper can read.** Squad / Team comes from the Source Issue's Jira Team field. Approvers come from the Intent's history, and co-authors from its commits. The review and the release (the Change Number, the deployment date) are recorded through `factoryctl publish review` and `publish release`. Nothing on a factory page is typed by hand on Confluence, so whole-page ownership (ADR-0009) still holds.

## Considered Options

- **Publish both trees, the Technical Record and the SDS.** Rejected because an App would have two descriptions of itself, and readers couldn't tell which one is right.
- **Have an AI write the pages from the code.** The 4.x pages would match the code even after changes made outside the factory. Rejected because Publish would depend on an AI reading of the code, and the Design Artifacts that only the factory has would still need their own pages: decisions, Field Mappings, state diagrams and tests.
- **Keep the name Technical Record.** Rejected because SDS is the more common name for the whole tree, and DEVs and QA should use the same word.

## Consequences

- The people's pages of the template are data, in `references/application-structure.toml`. An organisation with a template of its own changes that file in a fork. The titles of the factory's pages are in the helper (`techrecord.TITLES`). Nothing is checked against another template at run time.
- The ER diagram carries what 4.4 needs. Design adds a `%% table <NAME> <M|L|T|C|R|I> "<description>"` line per entity, and `plan check` refuses an entity without one. Length is read from the column type, and accepted values from `values:` in the column comment. This extends ADR-0010.
- The first Publish after upgrading renames and moves the App's existing pages, which it finds by their recorded IDs, after one yes from the DEV. A page that has the title of a factory page but isn't in the ledger is overwritten only after the DEV's yes.
- An Intent that spans Apps no longer needs ` · <APP>` in its titles, because each App's pages are in that App's own space.
- The ledger moves from `.software-factory/technical-record/` to `.software-factory/sds/`; `/factory upgrade` moves it. ADRs before this one keep the name Technical Record.

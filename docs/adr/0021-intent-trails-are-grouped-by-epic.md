---
status: accepted
amends: 0006, 0014
---

# Intent Trails are grouped by Epic

ADR-0006 keeps every Intent Trail in the Factory Workspace, at `intents/<ID>/`, and ADR-0014 archives older ones to `intents/_archive/<ID>/`. All trails sit side by side. One team had 25 folders after one Epic, and Jira numbers run across the whole project, so a second Epic's folders would mix in with the first's. The Epic was recorded nowhere the helper could read: only in a table in `source.md` that the AI writes. So `status` couldn't group by it either.

Every Source Issue the Development Loop takes now belongs to an **Epic** (GLOSSARY "Epic"). The record of it is `epic` in the top-level Intent's `state.json`, and the trail's folder follows that record:

- **Intake refuses a Source Issue without an Epic, deterministically.** For a Jira issue, the AI passes the parent it read through MCP (`intent new --epic <KEY> --epic-type <type> --epic-title <title>`), and the helper refuses a missing key, a key that isn't a valid folder name, the Intent's own ID, or a parent whose type isn't `Epic`. For a markdown issue, the helper reads the `epic` front matter itself. On a refusal nothing is written. There is no setting to relax this: workspace settings only tighten.
- **`intents/<EPIC>/<ID>/`, and a Child Intent beside its parent.** A Child stores no Epic of its own: it takes its parent's, so a change of Epic touches only the parent's `state.json`. The archive keeps the layer: `intents/_archive/<EPIC>/<ID>/`.
- **The folder is fixed when the trail is created, and never moves while an Intent is under way.** Housekeeping moves a group only once every member is published, in the `chore: housekeeping` pull request it already makes, with `git mv`. That is also how trails from before v2.18 move in. For those, it reads a markdown issue's `epic` front matter itself, and takes a Jira issue's from the AI (`housekeeping --epic <ID> <KEY> <type> <title>`), checked like intake's. `--no-epic <ID>` files a trail whose issue has no Epic in `intents/_no-epic/`: an escape for old trails only, listed on every run until it gets one.
- **The Epic is checked again only at Publish.** The AI reads the issue there anyway, and `intent epic` records what Jira shows. A change of Epic is noted in `epic_changes`, and the next Housekeeping moves the group. If Jira shows no Epic, or a parent of another type, the recorded Epic stays and Publish goes on: blocking finished work over untidy Jira data would help no one.
- **Lookups find a trail in every layout,** so `status <ID>`, `depends_on`, Reopen and the SDS keep working before, during and after the migration. `status` lists Intents by Epic, then the ones with no Epic recorded, and `status <ID>` gives the trail's folder, which the stages read instead of building the path.

Considered and rejected:
- **Child Intents inside their parent's folder** (`OPS-183/OPS-183.1/`), as the feedback proposed. A Child's ID already sorts next to its parent's, and Housekeeping already moves the group together. Nesting would add a rule to every walk over a trail's files (its digests, its commits, its secret scan): skip the folders that are other trails. A walk that missed it would mix a child's files into its parent's without anyone noticing.
- **Settings for the layout** (`group_by_epic`, `nest_children`, `no_epic_dir`). Each would mean keeping two layouts working and tested for good. The old layout is only read now, until Housekeeping moves it.
- **Filter `status` by Epic, and leave the folders.** That gives the grouping but not what the team asked for: seeing it in the IDE, where most trails are read.
- **A one-off `/factory migrate` at upgrade.** It is simpler, but doesn't help when an Epic changes later. Housekeeping handles both, and already has the dry run, the pull request, and moving attachments after the merge.
- **Parse the Epic from `source.md`.** Its table is written by the AI, has no fixed format, and names the parent of a Child Intent, which isn't the Epic.
- **Store the Epic on every member,** copied at breakdown. A change of Epic at a Child's Publish would then rewrite the state of siblings still under way on their own branches, and conflict with them.

Consequences:
- ADR-0014's "a trail never changes" now has one exception: Housekeeping records the Epic of a trail that lacks one, in the same pull request that moves it.
- A Story with no Epic in Jira can't start until someone gives it one. A team whose QA files Bugs without an Epic has to fix that first.
- `.gitignore` gains the attachment lines for the Epic layer, and `/factory init` adds them to an existing workspace.
- A group partly under way when the workspace upgrades stays in the old layout until all of it is published.

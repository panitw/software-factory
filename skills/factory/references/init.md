> Part of `factory`, read only when its `SKILL.md` says so (v2.30). Its ground rules apply here too. Paths are relative to the folder of that `SKILL.md`, and a step or section not found here is there.

### `init`

`/factory init` is the one command to get started. Everyone runs it once, on their own machine, and may run it again at any time to re-check. The first run for a workspace also sets it up. A later run, such as a DEV joining the team, clones the App repos, which are submodules at the workspace's top level, and puts each one on its Base Branch. It never overwrites anything and records nothing: what's set up is read from the files every time.

1. **Basic checks.** Run `factoryctl preflight --json`.
   - **The helper can't start** ("Python 3.11+ is required"): report ✗ Python with the fix "install Python 3.11 or newer, or set `FACTORY_PYTHON`", and stop.
   - **`python`, `git` or `git-user` fails:** show each fix, and stop.
   - **`workspace-git` fails:** ask "This folder isn't a git repo. Is it the new Factory Workspace? I can run `git init` here." Run `git init` only on a yes. Otherwise ask the DEV to clone the team's workspace, or `cd` into it, and stop.
2. **Set up what's missing.** Run `factoryctl workspace init`. It adds only missing files, and names what it created.
   - **It created `factory.toml`:** this is the workspace's first run. Do the first-run setup below.
   - **Then, every run:** run `factoryctl workspace checkout`. Don't ask first. It clones any App repo that's missing, and puts each clean repo on its Base Branch (the `branch` in `.gitmodules`), fast-forwarded to `origin`. It never touches a repo with uncommitted changes or on an Intent branch. Report what it cloned, switched and updated, each repo it left, with the reason, and the repos already up to date (v2.22), so the report names every repo. A clone that fails is reported, and the rest carry on.
   - **Then, every run, when `[e2e]` has `setup`:** run `factoryctl e2e setup`. Don't ask first. It installs the End-to-End Suite's dependencies on this machine, such as `npm ci` and the Playwright browsers, and commits nothing. Report it. If it fails, show the last lines of its output and go on: until it passes, the gate's `e2e` check fails for every Intent on this machine.
3. **Set up test and lint where the factory will write without them.** Every repo the factory changes must have gates of the required kinds (`test` and `lint` by default), or its changes can never pass the Quality Gate. Two places name a repo that lacks them: `config check` (a `write` repo with no gate of a required kind), and `preflight`'s `gates-needed:<repo>` check (a `read` repo an Intent's plan will change). For each one, ask the DEV: "**May I set up test and lint for `<repo>`?**", and do it only on a yes:
   - **The repo already has tooling** (a test runner, a linter, a `Makefile`, `package.json` scripts, `go test`, …): add only the gates, as argv arrays that run its own commands, with `factoryctl workspace add-app <APP> --gate <repo> <kind> '<argv as JSON>'`, once per gate (v2.22). It writes them to the repo's table in `factory.toml` and skips one it has already. Run them once on the Base Branch to check they pass.
   - **The repo has none:** add a minimal setup that fits its language (one smoke test and the standard linter's config, say) in the repo itself, on a local branch named `factory/gates`, committed, never pushed. Tell the DEV to have it reviewed, merged into the Base Branch and pushed like any other change: Intent branches start from `origin/<Base Branch>`, so the gates work for the factory only once they are there. Then add the gates with `--gate`, as above.
   - A `read` repo stays `read`; it just gains gates.
   - Then, in a workspace from before v2.21, do its API specs step (below). Then go on to step 4.
4. **Offer the End-to-End Suite** (v2.12, ADR-0016) when `factory.toml` has no `[e2e]` (below). Ask once per run, and go on whatever the answer.
5. **Check again.** Run `factoryctl preflight --json`, with `--deep` if the DEV wrote `init --deep`. Then run its `agent_checks`, and install the missing Tech Gov skills (below).
6. **Report** (below).

**Language first** (v2.10). Until there is a `factory.toml`, speak the language the DEV wrote their request in. On the first run, ask for `[workspace] language` before anything else, in that language, proposing the code of the language the DEV writes in, such as `th`. Write it to `factory.toml` as soon as they confirm, and say everything after it in that language: the rest of the setup, the checks and the report. On a later run, take it from `factoryctl config check --json` (`language`) before you report anything.

**First-run setup.** Go through `factory.toml` with the DEV one group at a time, after the language. Ask for each value, and write only what they confirm. Where the Atlassian MCP can list the options, show them and let the DEV choose. If it isn't connected yet, ask the DEV to type the value; step 5 then reports the sign-in.
- **`[workspace]`:** `name`, `git_host`, `git_org` and `base_branch`: the Base Branch that work starts from and PRs merge into, such as `develop`. `add-app` gives it to every repo that has that branch; leave it out to use each repo's default branch. `language` was asked first (above): the language the factory speaks to the DEV and writes the trail in, as a code such as `en` or `th`; English when left out.
- **`[sources]`:** `tracker`. When Jira or Confluence is used (tracker `jira`, `existing_apps = "confluence"` or `publish.target = "confluence"`):
  - **`atlassian_site`:** list the sites with `getAccessibleAtlassianResources`, and write the host the DEV picks, such as `example.atlassian.net`.
  - **`jira_ac_field`** (tracker `jira`): show the Jira fields with "acceptance" in their name, plus "none: the acceptance criteria are in the description". Write the chosen display name, or leave the key out.
  - **`jira_squad_field`** (tracker `jira`, v2.16): don't ask when the site has Jira's Team field (`customfield_10001`), the default: leave the key out. Otherwise show the fields with "team" or "squad" in their name, and write the ID of the one the DEV picks. It gives the Squad / Team on the SDS.
  - **`jira_issue_types`:** don't ask (v2.11). Story, Task and Bug are taken by default, and any other type is refused at intake. A team that files work under another type, such as `Defect` for Bugs, adds it to `factory.toml` by hand.
- **`[knowledge]`:** the Tech Gov KB entries, `existing_apps` and, if the organisation has them, `gate_rules`. Ask for the organisation's Skill Marketplace first (below, v2.9). For any other `skill` entry, ask where a DEV gets the skill, and write it as `source`: `owner/repo` or a git URL, which `/factory init` can install, or else a link or a line of instructions, so the next DEV who lacks it can install it.
- **`[publish]`:** `target` (where each App's SDS is written) and `local_dir`. Don't ask about `diagrams` (v2.11): they are Mermaid macros on Confluence (`diagrams = "mermaid-macro"`, the default). With `target = "confluence"`, also write `mermaid_extension`, the extension key of the site's Mermaid app. Find it: search Confluence for a page with a Mermaid diagram (`text ~ "sequenceDiagram"`, in the App's space first), read it as HTML, and take the `data-extension-key` of the extension titled "Mermaid diagram". Show the DEV the key and the page it came from. The helper draws a diagram the way that app takes one: an extension whose only parameter is `guestParams.index`, the n-th Mermaid code block on the page. If no page has one, or the site's app keeps its diagram another way, use `diagrams = "image"`. Don't ask about `children` or `warn_page_kb` either (v2.19): a Child Intent's Confluence pages are written with its last sibling, and `publish plan` warns about pages over 50 KB. Leave them out unless the DEV asks for a child's pages at each child's Publish (`children = "each"`).
- **Apps:** ask which Apps this workspace works on, and do `add-app` (below) for each one.

**Tech Gov skills from the Skill Marketplace** (v2.9). Run `factoryctl knowledge available --json`. When its `source` is empty, no marketplace is bundled: ask the DEV once whether the organisation has one, a repository with a `skills/<name>/SKILL.md` per skill, as `owner/repo` or a git URL. On a no, skip this. Otherwise run it again with `--source <the DEV's answer>`. It lists the marketplace's skills, any recommended ones first, and marks those already in `tech_gov`. Show the list with the recommended ones ticked, and let the DEV untick them or tick others. Only Tech Gov skills belong in `tech_gov`, since every stage loads all of it: a tool skill, such as one that logs work time, doesn't. If the result says it couldn't read the marketplace, show its note: the list then has only the recommended skills. Write each skill the DEV picks to `[knowledge] tech_gov` as `{ kind = "skill", name = "<name>", source = "<the result's source>" }`. Never remove or change an entry already there. The skills are installed after the agent checks (below).

Then run `factoryctl config check` and fix what it reports with the DEV. Suggest committing, so the rest of the team gets the same setup:
- `.software-factory/factory.toml`, `.gitignore`, `.gitmodules` and the App repo folders (the submodules)
- the installed skills, if they were installed in this workspace (`.agents/skills/`, `.claude/skills/`, `skills-lock.json`), so a clone already has `/factory`

A teammate then runs `git clone --recurse-submodules <workspace>`, opens the folder, and runs `/factory init`.

**A workspace from before v2.21** (at the end of step 3, before step 4). For each App, run `factoryctl workspace add-app NAME --list`. When it lists OpenAPI files in a write repo, ask about them as in `add-app`'s API specs step (below): a write repo with a spec but no `api_spec` has no pages under 4.6. Then tie the sequence diagrams designed before the spec, and write the pages under 4.6 with `sds pages`, as in the step after it. Without the Atlassian MCP, the next Intent's Publish writes them.

**A workspace from before v2.16.** When the SDS is in Confluence, `config check` refuses an App with no `confluence_space`, and `preflight`'s `confluence-roots` check names it (ADR-0019). Run `/factory upgrade` first if `.software-factory/technical-record/` is still there. Then, for each App it names, one at a time, ask for its space and root as `add-app` does (below), and run `factoryctl workspace add-app NAME --space <KEY> [--root <link or page ID>]`: with only these, it adds no repos and says `updated App`. Then find or create the template's pages in that space (below).

**A workspace from before v2.1.** `config check` refuses `confluence_page_id`: each App's single page has become a Technical Record, the SDS's name before v2.16, a tree of pages under a root page (ADR-0009). For each App, ask the DEV for the root (as in `add-app`) and replace `confluence_page_id` with `confluence_root`. The root may be the old App page itself. That page still holds the sections the factory used to write there: App overview (draft, generated from code), API spec, Sequence diagrams, State diagrams, Activity diagrams, Component diagrams, Data model, Architecture decisions and Change log. Name the ones it has, say they are now stale and that the SDS replaces them, and offer to remove them. Remove nothing without the DEV's yes. On a yes, update the page through the MCP with only those sections taken out. On a local target, the same goes for each old `<local_dir>/<APP>.md`: offer to delete it, or to move the text people wrote into `<local_dir>/<APP>/index.md`, the new root. The first Publish to each App backfills its SDS from the Intents already published.

**The End-to-End Suite** (v2.12). The API and UI tests that exercise the Apps from outside live at the workspace's top level, under `tests/`. App unit tests stay in their repos. When `[e2e]` is configured, the Quality Gate runs the suite after every repo gate passes, and design picks a test level for each Edge-Case Matrix row (`references/test-design.md`). Ask: "**May I set up an End-to-End Suite under `tests/`, with Playwright for the API and UI tests?**" On a no, leave `[e2e]` out: Intents then have unit tests only. On a yes:
- **Ask whether the Apps have a user interface** that the suite should drive in a browser: "**Do the Apps have a web UI to test, or only APIs?**" With only APIs, there is no UI project, no `tests/ui/` and no `ui` in `[e2e]`.
- **`tests/` already has a suite:** keep its framework. Ask the DEV for the commands that install its dependencies, run its API tests and, with a UI, its UI tests.
- **Otherwise, copy the Playwright scaffold** (v2.20, ADR-0023) from `templates/e2e/` to `tests/`: `package.json`, `playwright.config.ts`, `.gitignore`, `support/` (v2.24: what records a Proof), `api/smoke.spec.ts` and, with a UI, `ui/smoke.spec.ts`. With only APIs, don't copy `ui/`: the config adds its `ui` project only when `tests/ui/` exists. Copy the files as they are; never write them yourself, so every workspace has the same suite. You may change two things: the default ports in `playwright.config.ts` to the local stack's, and each smoke test's path to one the App always serves, such as its health check or login page.
  - **Why the config must load without env:** the Quality Gate sets `BASE_URL` (the web UI, project `ui`) and `API_BASE_URL` (the API, project `api`) from `[e2e] env`, but the editor's Playwright extension and a plain `npx playwright test` load the config with no environment. A config that throws or exits when a variable is unset shows as an error there and lists no tests. So both fall back to localhost. Don't add fail-fast validation, even though `references/testing/playwright-config.md` shows it for its own environment map.
  - Run `npm install` in `tests/` once, so `tests/package-lock.json` exists. Then, with no `BASE_URL` or `API_BASE_URL` set, run `npx --prefix tests playwright test --config tests/playwright.config.ts --list` from the workspace's top level: it must list the smoke tests, under `[api]` and, with a UI, `[ui]`. If it doesn't, show its output and fix the copy before going on.
- **Ask how the Apps are started and stopped** for the suite, such as `docker compose up -d --build --wait` and `docker compose down`. Never guess them. Leave `start` and `stop` out when the suite runs against Apps that are already up.
- Write `[e2e]` to `factory.toml`: `setup` as a list of argv arrays that install the suite's dependencies (for the Playwright scaffold, `[["npm", "ci", "--prefix", "tests"]]`, plus `["npx", "--prefix", "tests", "playwright", "install", "chromium"]` with a UI), then `start`, `stop`, `api`, `ui` as argv arrays (no shell), and `env` for what the tests read: for the Playwright scaffold, `API_BASE_URL` and, with a UI, `BASE_URL`, at the URLs `start` brings the Apps up on. Never put a credential in `env`: `config check` refuses a value that matches a secret pattern. Tests get their secrets another way, such as the DEV's own environment.
- **Commit the suite and the `[e2e]` table together** on a local branch `factory/e2e` of the workspace, never pushed: `tests/` and `.software-factory/factory.toml` in one commit. Tell the DEV to have it reviewed and merged into the workspace's Base Branch like any change. Intent Branches start from there, and the suite and its configuration only work together.
- Then run `factoryctl e2e setup`, as every later run does (step 2).
- Step 5 checks that the commands are found and the dependencies installed (`e2e-setup`), and `--deep` runs the suite once on the Base Branch.

**Agent checks.** The helper lists in `agent_checks` the checks only this agent can do, and only those the configuration needs. Run each one:

| Check | How | ✓ shows |
|---|---|---|
| `atlassian-signin` | `atlassianUserInfo` | the account name |
| `atlassian-site-access` | `getAccessibleAtlassianResources` lists `atlassian_site`. Use that site's cloud ID from now on | the site |
| `jira-ac-field` | a Jira field with that display name exists | the field |
| `confluence-root:<APP>` | `getConfluenceContent` reads the page | the page title and its space, so the DEV can confirm it's the root of the App's SDS, in the App's `confluence_space` |
| `tech-gov-skill:<name>` | the skill is among the skills available to you | the skill |

A missing tool or an error is ✗, with the check's `fix`. If `atlassian-signin` fails, show the other Atlassian checks as "– needs sign-in". Never try a write to test access: the helper's notes say write access is first used at Publish.

**Install the missing Tech Gov skills** (v2.9). This runs on every `/factory init`, so a DEV joining the team gets the skills too. If `tech_gov` has no entries yet, as in a workspace set up before v2.9, first ask for the Skill Marketplace as in the first-run setup. Then take each `tech-gov-installed:<name>` check in `preflight`'s result that is `!` (v2.11): the skill isn't installed in the workspace itself. Offer it even when your agent already has the skill from somewhere else, such as the DEV's own skills folder, because a clone of the workspace has only what is installed in it. Ask "**May I install `<names>` into this workspace, so everyone who clones it has them?**", and only on a yes, run `factoryctl knowledge install <names> --json`. It installs them with `npx skills add` into the workspace (`.agents/skills/`, `.claude/skills/`, `skills-lock.json`), and reports:
- `installed`: show them, and suggest committing them, as above.
- `failed`: show each `error`, and the `command` the DEV can run once they have fixed the cause, such as installing Node.js or getting access to the repository. A failed install doesn't stop `/factory init`.
- `manual`: a skill whose `source` is instructions, not a repository. Show its `fix`.

Some agents load skills only when they start. If a skill installed now still isn't available to you, tell the DEV to restart the agent, and show its check as "– restart to load".

**Report.** One line per group, then a line for each ✗ and ! with its fix:

```
/factory init: not ready (1 to fix, 1 warning)
Machine     ✓ Python 3.12  ✓ git  ✓ git user: Dev Example <dev@example.com>
Workspace   ✓ git repo  ✓ factory.toml  ✓ .gitignore
GitHub      ✓ gh  ✓ signed in  ✓ can see example-org
Repos       ✓ pay-api (write, develop)  ✗ pay-api gates  ✓ pay-config (read, develop)
E2E         ✓ start: docker  api: npx  ui: npx  stop: docker · dependencies installed
Knowledge   ✓ Tech Gov KB  ! no SDS for PAY yet
Atlassian   ✓ signed in as Dev Example  ✓ example.atlassian.net  ✓ PAY root "Application Structure - PAY" in space PAY  – write access not checked
✗ pay-api gates: not found: golangci-lint. Install the tools the gate commands need, or fix them in factory.toml.
! app-pages: design writes an App overview from the code until the App's root page has one.
```

- **✓** passed, **✗** a required check failed, **!** a warning, **–** not needed by this configuration, or not run.
- **A required check that couldn't run** (v2.22), such as an agent check without the Atlassian MCP: show it as "– not checked" with the reason, and say so in the first line: "ready, N checks not run", never just "ready". Name them, and say a run of `/factory init` with the tool available checks them.
- A check is required only when the configuration needs it. The helper's `fail`, and a failed agent check, are ✗; its `warn` is !.
- Any ✗: "Fix these, then run `/factory init` again." Otherwise say it's ready, and what's next: `/factory add-app NAME` if there are no Apps, or `/factory <KEY>`.
- Without `--deep`, gate commands are only looked up, not run. Mention `/factory init --deep`, which runs each `write` repo's gates once on its base branch, and the End-to-End Suite once. A `deep:<repo>` or `deep:e2e` warning means the base branch already fails, so every Intent's Quality Gate will fail too.

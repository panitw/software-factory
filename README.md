# Software Factory v2.31: the Development Loop as agent skills

Software Factory takes each Story or Jira Task (a **Source Issue**) through the Development Loop to merged code, and records the result in Jira and Confluence. AI does the work at every stage. People decide only at fixed points: answering questions, approving the solution, the Output Review Verdict, merging PRs and saying yes to Publish.

```
Source Issue ─▶ intake ─▶ scope ─▶ design ─▶ build ─▶ accept ─▶ (a person merges the PRs) ─▶ publish
```

- **Vocabulary:** [GLOSSARY.md](GLOSSARY.md).
- **Design:** [docs/spec/v2.31-development-loop.md](docs/spec/v2.31-development-loop.md).
- **Decisions:** [docs/adr/](docs/adr/).
- **Pre-development** (Brainstorming → BRS → Stories) lives in Prologue, a separate app ([ADR-0002](docs/adr/0002-pre-development-lives-in-prologue.md)). The factory reads Prologue's Story format, as a markdown file or a Jira issue.
- **History:** v0.3 replaced the v0.2 engine (Codex in Docker) with these skills ([ADR-0001](docs/adr/0001-replace-v02-engine-with-skills.md)).

## Install

Inside your Factory Workspace (a new or existing git repo):

```bash
npx skills add panitw/software-factory
```

This installs every skill in `skills/` into the workspace and registers the short `/factory` command. It works with any agent that supports `SKILL.md` skills. Commit the install (`.agents/skills/`, `.claude/skills/`, `skills-lock.json`), so everyone who clones the workspace has `/factory` at the same version. To get a newer version, see [Upgrade](#upgrade).

Other options for Claude Code:
- **As a plugin:** `/plugin install software-factory --marketplace panitw/software-factory`. Plugin skills are namespaced, so the command becomes `/software-factory:factory`.
- **Without installing:** `claude --plugin-dir /path/to/software-factory`.

**Install by copying** (no installer CLI, so no install telemetry, and no symlinks): download or clone this repository, then copy the folders in its `skills/` into your agent's skills folder in the workspace, such as `.claude/skills/`:

```bash
git clone --depth 1 https://github.com/panitw/software-factory /tmp/software-factory
mkdir -p .claude/skills && cp -R /tmp/software-factory/skills/* .claude/skills/
```

Commit the copied folders. To upgrade, copy them again.

**Install on Windows.** Use the copy install: an installer that links skill folders makes symlinks, which git on Windows (`core.symlinks=false`) checks out as small text files, and the agent then finds no skill. `/factory init` reports such a file. In PowerShell:

```powershell
git clone --depth 1 https://github.com/panitw/software-factory $env:TEMP\software-factory
New-Item -ItemType Directory -Force .claude\skills | Out-Null
Copy-Item -Recurse -Force $env:TEMP\software-factory\skills\* .claude\skills\
```

When neither Git Bash nor WSL works, the skills call `scripts\factoryctl.cmd` instead of `scripts/factoryctl`.

**Requirements:**
- Python 3.11 or newer, standard library only
- git
- `gh`, when the workspace uses GitHub
- the official Atlassian MCP connected in your agent, when the workspace uses Jira or Confluence
- Node.js (`npx`), for `/factory init` to install Tech Gov skills (v2.9). Without it, init shows the command to run and carries on.

`/factory init` checks all of these.

## Upgrade

Run this in your agent at the top of the workspace, on the Base Branch or a branch of its own, never an Intent Branch:

```
> /factory upgrade
```

It asks once, then:
- updates the factory's skills from this repository's `main`, adding a skill a release adds and removing one it drops;
- updates the Tech Gov skills installed in the workspace, from where each came, such as the Skill Marketplace;
- pulls the Tech Gov KB and the Gate Rules kept in git, so design and the Quality Gate read the latest.

It reports the version before and after, with a link to "What changed in v<version>" in [docs/spec/](docs/spec/), and each step that failed, with the command to run yourself. A new release can add a guard that refuses a step an Intent already in progress used to pass, so check the Intents under way (`/factory status`).

Then:
1. **Commit** `.agents/skills/`, `.claude/skills/` and `skills-lock.json`, and merge them through a pull request like any other change. Teammates get the new version when they pull. Anyone whose skills folder is out of step can run `npx skills install` to restore the versions in `skills-lock.json`.
2. **Restart your agent** and run `/factory init`, which checks the workspace against the new version. The agent still holds the old version's instructions until it restarts.

**A workspace on a version before v2.11** has no `/factory upgrade` yet. Upgrade it once by hand, at the top of the workspace:

```bash
npx skills update -p --source panitw/software-factory --discover --prune
```

**A workspace installed from another repository.** When `skills-lock.json` names another source for the factory, such as a fork, `/factory upgrade` offers to reinstall the skills from `panitw/software-factory`. Before v2.11, do it by hand:

```bash
npx skills remove factory factory-intake factory-scope factory-design factory-build factory-accept
npx skills add panitw/software-factory
```

**Installed by copying?** `/factory upgrade` can't update a copy install. Copy the `skills/` folders again from a fresh clone, as in [Install](#install), and commit them.

## Getting started: `/factory init`

`/factory init` is the one command to remember. To join a team that already has a workspace:

```bash
git clone --recurse-submodules <workspace-repo>
code <workspace-folder>          # open the folder itself: the App repos are inside it
> /factory init
```

Everyone runs `/factory init` once on their own machine, and can run it again at any time to re-check. It never overwrites anything.

1. **Basic checks:**
   - Python 3.11 or newer
   - git
   - `git config user.name` and `user.email`
   - the folder is a git repo
2. **Set up what's missing:**
   - **The first run for a workspace,** usually by the tech lead, creates `factory.toml` and goes through the settings one group at a time, starting with the language the factory speaks and writes in, and including the Base Branch that work starts from, such as `develop`. The Atlassian site and the Jira acceptance-criteria field are chosen from what the MCP finds. Then it adds the Apps, asking each one's own Confluence space and the root page of its SDS, and offers to create the template's pages the space lacks (v2.16).
   - **Tech Gov skills** (v2.9). If your organisation has a **Skill Marketplace**, a shared repository of agent skills, the first run asks for it and lists its skills. The ones you pick go into `[knowledge] tech_gov`. Every run asks to install any of them the workspace doesn't have yet, even if your agent has them from elsewhere, so you don't install them yourself and everyone who clones the workspace gets them. Commit them with the rest of the setup.
   - **Every run** clones any App repo that's missing and puts each clean repo on its Base Branch, up to date with `origin`. A repo with uncommitted changes, or in the middle of an Intent, is left alone and reported.
   - **Test and lint gates.** Every repo the factory changes needs them, or its changes could never pass the Quality Gate. This covers a `read` repo that an Intent's plan will change. For each repo without them, init asks "May I set up test and lint for `<repo>`?":
     - **If the repo has its own tooling,** init adds gates that run it.
     - **If it has none,** init adds a minimal setup on a local `factory/gates` branch, for you to review and merge.
   - **The End-to-End Suite** (v2.12). The API and UI tests that exercise the Apps from outside live at the top of the workspace, under `tests/` (`tests/api/`, `tests/ui/`). Unit tests stay in each App's repo. Init offers to set the suite up. It asks whether the Apps have a web UI and how they start and stop, copies the factory's Playwright scaffold to `tests/` (v2.20: its config loads with no environment, so your editor's Playwright extension lists the tests too), and commits it with `[e2e]` in `factory.toml` on a local `factory/e2e` branch, for you to review and merge. The Quality Gate then runs the suite after every repo's own gates pass. Every later init run installs the suite's dependencies on your machine (`[e2e] setup`, such as `npm ci` and the Playwright browser).
3. **Checks that depend on the configuration:**
   - each repo is cloned, has its Base Branch, and is checked out on it
   - the gate commands' tools are installed
   - the Tech Gov KB can be read
   - `gh` is signed in and can see the org
   - the Atlassian MCP is signed in, can reach the site, and can read each App's root page

Each check is reported as ✓ passed, ✗ must fix, ! warning, or – not needed, with a one-line fix. A check is required only when the configuration needs it.

`--deep` also runs each write repo's tests and lint once on its base branch, and the End-to-End Suite once.

## Usage

Run `/factory` inside a Factory Workspace:

```
/factory init [--deep]                 check this machine and workspace, and set up what's missing
/factory upgrade                       the factory and the Tech Gov KB to their latest versions (v2.11)
/factory add-app PAY                   add an App's repos
/factory PAY-123 [PAY-201 …]           start or resume a Story, Task or Bug (paths work too: stories/PAY-1.md)
/factory epic PAY-100                  every issue in the epic, in Jira rank order
/factory PAY-123 <reply>               answer questions, approve, or ask for changes ("approved")
/factory PAY-123 accept | reject: <reason>
/factory PAY-123 publish
/factory PAY-123 reopen                a technical decision proved wrong after delivery
/factory tests PAY-123                 a Test Backfill: end-to-end tests for what the Apps already do
/factory coverage                      which tests cover each delivered Intent's rows
/factory status
/factory housekeeping                  archive older published Intents, delete merged branches here
/factory review SR-1042 by <name>    a reviewer approved a Service Request's change record (v2.16)
/factory release SR-1042 <number> <date>   it was released to production under that Change Number (v2.16)
```

- **Plain language works too.** If a request is ambiguous, the factory asks first.
- **It speaks the workspace's `language`** (v2.10), such as `th`: everything it says to you, and the text of the trail files, except `design/` and JSON files. Headings, IDs, status words, technical terms and the helper's own messages stay in English.
- **It keeps going** until an Intent waits on a person, then says who it waits on and what comes next.
- **Every call checks** whether accepted PRs have merged, and offers to publish them.
- **A Bug is an Intent of its own** (v2.8). It is checked for the Story whose testing found it, clear reproduce steps, an expected result and evidence, then designed from its root cause and built regression test first.
- **Each Edge-Case Matrix row gets a test level** (v2.12) when the workspace has an End-to-End Suite: Unit in the App repo, or API or UI in the workspace's `tests/`, with a priority from P0 to P3. QA sees which tests cover each row, and where, in the Review Pack and the Delivery Record (`factoryctl coverage report <ID>`).
- **Test Backfill** (v2.13). `/factory tests <KEY>` writes End-to-End Suite tests for behaviour the Apps already have, from a Story, Task or already fixed Bug, and changes no App repo. Its Edge-Case Matrix describes the App as it is, citing the code, and a Unit row can point at a unit test the App repo already has. Its workspace pull request is the delivery. Each App's SDS has a `Test Coverage` page under page 7, and the workspace has `.software-factory/sds/test-coverage.md`: every delivered Intent's rows and the tests that cover them, a backfill's tests included under the earlier rows they cover.
- **A later Story can change an earlier one** (v2.14). When a Source Issue changes what an earlier delivered Intent's Edge-Case Matrix row says, the new row names it in a `Supersedes` column, and QA confirms it. The Quality Gate lets an earlier Intent's test go only with a superseded row, and the Test Coverage page shows which row replaced it. `factoryctl e2e run <ID>` runs the End-to-End Suite without recording a gate round.
- **Publish leaves the workspace clean** (v2.15). It commits the Delivery Record and the local SDS pages it writes, and `verdict <ID> accept --note "…"` keeps what the DEV confirmed with the PO, BA and QA for the Delivery Record.
- **The SDS follows a template** (v2.16, [ADR-0019](docs/adr/0019-the-sds-follows-a-template-application-structure.md)). What was the Technical Record is now each App's **SDS** (System Design Spec), in the App's own Confluence space, laid out as the factory's Template Application Structure. Publish writes 4.2, 4.3, 4.4 (the Data Dictionary, from the ER diagram) and 4.6, and files each Intent under its **Service Request** in 7. Change History & Traceability, with a change record per Service Request. `/factory review` and `/factory release` record its review and its release to production. `/factory upgrade` moves the ledgers, and the next Publish to each App moves its pages into the new tree.
- **Every Intent belongs to an Epic** (v2.18, [ADR-0021](docs/adr/0021-intent-trails-are-grouped-by-epic.md)). Intake refuses a Source Issue without a parent Epic, and records it. Each trail sits in its Epic's folder, `intents/<EPIC>/<ID>/`, a Child Intent beside its parent, and `status` lists Intents by Epic. Housekeeping moves trails from before v2.18 into their Epic's folder.
- **A Child Intent's SDS is written once, with its last sibling** (v2.19, [ADR-0022](docs/adr/0022-a-child-intents-sds-pages-are-written-with-its-last-sibling.md)). Each child still posts its Delivery Record to the parent's Jira issue, but its Confluence pages wait: the last child to publish writes the shared pages, the parent's page and every child's page once. `/factory <PARENT> publish` writes them earlier, and `[publish] children = "each"` keeps the earlier behaviour. 4.2 lists architecture decisions as a table that links to each Intent's page, the Test Coverage page has a row per Intent, and an Intent's page shows only the Field Mapping rows it changed. Publish warns about pages over 50 KB and refuses one over 100 KB, which the agent can't carry to Confluence in one call.
- **The End-to-End Suite's scaffold is the same everywhere** (v2.20, [ADR-0023](docs/adr/0023-the-end-to-end-suite-is-scaffolded-from-templates.md)). `/factory init` copies the Playwright config, `package.json` and smoke tests from `skills/factory/templates/e2e/` instead of writing them. The config loads with no environment: `API_BASE_URL` (API tests) and `BASE_URL` (UI tests) default to localhost, so your editor's Playwright extension lists the tests, and the Quality Gate sets them from `[e2e] env`.
- **`add-app` asks for each repo's API specs** (v2.21, [ADR-0024](docs/adr/0024-a-repo-may-serve-several-api-specs-and-add-app-asks-for-them.md)). It lists the OpenAPI and Swagger files in each write repo, and you say which ones describe the APIs the repo serves. They become its `api_spec`, the specs design updates and the pages under 4.6 API Specification / Swagger. A repo may serve more than one, such as its API and a test API: `api_spec = ["api/inbound-v1.yaml", "api/test-v1.yaml"]`. For a workspace set up earlier, `/factory init` asks the same once. The sequence diagrams designed before a repo had a spec can then be tied to the methods they follow, so each method's page shows its diagram. A diagram you leave on its Intent's page only is recorded with `sds tie <APP> <INTENT> <file> --none`, and isn't asked about again (v2.23). `factoryctl sds pages <APP>` writes those method pages at once (v2.22), without waiting for the App's next Publish. The test, lint and spec-check commands you give are written with `add-app --gate`, so nobody edits the gates in `factory.toml` by hand.
- **It runs on its own, and another program can drive it** (v2.31.1, [ADR-0036](docs/adr/0036-the-factory-runs-alone-and-a-controller-drives-it-from-outside.md)). You need only a coding agent and a workspace. A program that drives the factory for a team uses the same `/factory` messages and the helper's `--json` output; the [spec](docs/spec/v2.31-development-loop.md) lists what it can rely on, in §7 "Driving the factory from a controller".
- **It costs less to run** (v2.30). Publish writes its Confluence pages from one script where your agent can run code that calls its MCP tools ([ADR-0033](docs/adr/0033-publish-writes-its-pages-from-one-script.md)), each reviewer and implementer opens one file instead of many ([ADR-0032](docs/adr/0032-a-role-gets-its-inputs-in-one-file.md)), and the skills are shorter. An agent that can't run such a script writes the pages in batches (v2.31, [ADR-0035](docs/adr/0035-pages-are-written-in-batches.md)). You can lower it further:
  - **Start a new session** when the factory suggests it, after you approve a solution and before Publish. Everything it needs is in the trail.
  - **Turn off MCP servers and plugins the factory doesn't use,** for this workspace. Their descriptions can be sent with every model call. The factory needs only the Atlassian MCP, and never changes your settings.
- **Each Review Lens records its own report** (v2.29, [ADR-0030](docs/adr/0030-each-lens-records-its-own-report.md)). A lens that is stopped halfway leaves no report, so the Quality Gate fails instead of passing on a review nobody did. The reports are kept in the trail under `review/reports/`, and the Review Pack lists when each came in and who handed it over.
- **New suite tests have to pass twice** (v2.28, [ADR-0029](docs/adr/0029-changed-suite-tests-pass-twice.md)). The API and UI tests an Intent changes run a second time on the same running Apps, without retries, so a test that passes only sometimes, or only on fresh data, fails the Quality Gate. A suite set up before v2.28 runs the whole level again. To run only the changed files, copy the `FACTORY_SUITE_FILES` and `FACTORY_NO_RETRIES` lines from `skills/factory/templates/e2e/playwright.config.ts`.
- **You can see that it works** (v2.24, [ADR-0026](docs/adr/0026-a-proof-comes-from-the-gated-tests-first.md)). After the Quality Gate, each acceptance criterion gets a **Proof**. The files are in the trail's `proofs/` folder on your machine, never in git. When the Source Issue is in Jira, the factory asks before it attaches them there. A Proof that failed is at the top of the Review Pack. A suite set up before v2.24 doesn't record by itself: copy `support/` and `playwright.config.ts` from `skills/factory/templates/e2e/`, or the agent captures instead.
- **A Child Intent is worth its own loop** (v2.17, [ADR-0020](docs/adr/0020-a-child-intent-must-be-worth-its-own-loop.md)). Every child runs the whole loop, so a small outcome of one or two Development Tasks goes into a child that touches the same repos instead of becoming its own. The breakdown shows each child's estimated tasks and lines, the helper refuses a child too small for its own loop without a reason, and each child's Delivery Record compares the estimate with what was delivered.

## Try the demo

The demo runs offline: no Jira, Confluence or GitHub.

```bash
examples/demo/setup.sh /tmp/factory-demo
cd /tmp/factory-demo/demo-workspace
claude
> /factory init --deep
> /factory stories/PAY-1.md stories/PAY-2.md
```

[docs/walkthrough.md](docs/walkthrough.md) takes the demo Stories from a markdown file to `published`. Once PAY-1 is published, `stories/BUG-1.md` is a Bug to try against it. `setup.sh --with-e2e` adds a stand-in End-to-End Suite, in Python with no Node.js, to try the gate's `e2e` check and a Test Backfill (`/factory tests stories/PAY-4.md`). `stories/PAY-5.md` changes one of PAY-1's rows, to try a Superseded Row. It is a manual walkthrough of the skills, not automated proof that the AI behaves correctly.

## How it works

The factory carries each Source Issue through the Development Loop as an **Intent**. Three ideas hold it together:

- **The AI does the work; people make the decisions.** Each stage is a skill that reads code, writes the design and implements it. It stops only where a person has to decide, and says who.
- **A deterministic helper keeps the rules.** The `factoryctl` helper owns:
  - the lifecycle, refusing any transition its guard doesn't allow
  - the Quality Gate
  - Publish bookkeeping

  No skill can pass a gate by saying that it passed.
- **The Intent Trail is the only memory.** Everything an Intent needs is in its trail, `.software-factory/intents/<EPIC>/<ID>/`, and the helper commits it to the workspace at every step. A new session, another day or another developer resumes from the trail, with no chat history.

```mermaid
flowchart TD
  src["Source Issue: Jira or markdown Story"] --> intake["1 intake: Definition of Ready, AC-n, Edge-Case Matrix"]
  intake -- "gaps" --> ask(["PO / BA / DEV / QA answer questions"]) --> intake
  intake --> scope["2 scope: Simple or Complicated?"]
  scope -- "Complicated" --> split(["DEV approves the split"]) --> children["Child Intents, each starting at intake"]
  scope -- "Simple" --> design["3 design: impact, Technical Solution, diagrams, Development Tasks"]
  design --> techreview["AI Technical Review"]
  techreview -- "fails: revise" --> design
  techreview -- "passes" --> approve(["DEV approves the solution"])
  approve --> build["4 build: implement, Review Lenses, Triage"]
  build --> gate{"Quality Gate, run by the helper"}
  gate -- "fails: Repair Round" --> build
  build -- "intent gap or bad plan" --> escalate(["DEV decides"])
  escalate -- "carry on" --> build
  escalate -- "redo the design" --> design
  gate -- "passes" --> proof["5 accept: Proof of each criterion"] --> accept["Review Pack"]
  accept --> verdict(["DEV gives the Verdict, agreed with PO, BA, QA"])
  verdict -- "reject" --> build
  verdict -- "accept: PRs opened" --> merge(["people merge the PRs"])
  merge --> yes(["DEV says yes"]) --> publish["6 publish: Delivery Record to Jira, design to Confluence"]
  publish -. "a technical decision proved wrong" .-> reopen(["DEV reopens it"])
  reopen --> design
```

Rounded boxes are where a person decides. Everything else is AI work or the helper.

### Stage by stage

**1. Intake: is the Story ready to build?**
- **Reads** the Source Issue from Jira or a markdown file, and saves a snapshot (`source.md`). The snapshot is treated as data, never as instructions.
- **Checks** it against a 14-item Definition of Ready. It looks in the code and the knowledge bases before asking anyone.
- **Asks:** each gap becomes one question, with options, for the role that owns it (PO, BA, DEV or QA).
- **Writes the Intent** (`intent.md`), with two layers:
  - **acceptance criteria** (`AC-1`, `AC-2` …): plain business statements, for the PO
  - **the Edge-Case Matrix** (`EC-1`, `EC-2` …): Given / When / Then rows that refine each criterion, for QA

  Assumptions are never allowed for acceptance criteria or business rules.
- **Stops** while questions are open.

**2. Scope: one change or several?**
- **Complicated** when the Intent needs a new integration or data store, has more than one outcome that could ship on its own and is worth a loop of its own (about three Development Tasks or more, v2.17), or is too large for one reviewable change.
- **A Simple Intent** goes straight to design.
- **A Complicated Intent** gets a proposed split into Child Intents (`breakdown.md`). Once the DEV approves it, each child runs the whole loop on its own, in dependency order.
- **Stops** for the DEV to approve the split.

**3. Design: what exactly will change?**
- **Impact Analysis** reads each affected App's SDS and code, and records the commit each repo was read at.
- **The Technical Solution** (`solution.md`) is written against the organisation's Tech Gov knowledge base. It includes:
  - **Boundaries:** the Always and Never rules that build must follow
  - **Design Artifacts** in `design/`: the API spec, and Mermaid diagrams (sequence, state, data flow, activity, component, ER), each required when its trigger fires. An API flow's branches are drawn in its sequence diagram as `alt`/`else`, and a business flow of two or more steps gets a data flow diagram. Component and ER diagrams show the whole App after the change, with a list of what changed
- **Development Tasks** (`plan.json`) are ordered tasks, each naming its repos, files, action and the `AC-n` it serves. The plan also lists the allowed paths and any approved dependency changes.
- **AI Technical Review** checks the solution against the Tech Gov rules, preferably in a fresh context, for up to `max_review_rounds` rounds.
- **Stops** for the DEV to approve the solution.
- **On approval, the helper locks the plan and the approved content:** the criteria, matrix, Boundaries and design files. From then on, changing any of them fails the Quality Gate until the DEV approves again.

**4. Build: implement, review, triage, gate.**
- **Branches.** `branch create` makes the Intent's branch in each repo. First it checks for **drift**: whether anything design relied on has changed on the Base Branch since design read it. If it has, the DEV accepts the drift or has the design redone.
- **Implementation.** An implementer agent that starts with no prior context implements the Development Tasks in order, working from the trail alone. It runs the repo's tests as it goes. Each task is one commit.
- **Code Review.** Review Lenses are reviewers that start with no prior context. They read the diff from patch files, never the implementer's own report.
  - A small change gets one quick lens.
  - A larger one gets four lenses: Blind Hunter, Edge Case Hunter, Verification Gap and Intent Alignment. Larger means over 300 changed lines or more than one repo. `[loop] code_review` can set the depth instead.
  - Every review after a reject also gets all four.
  - Each lens lists the changed files it checked, and why it skipped any. The Quality Gate fails while a lens is missing or left a file out (v2.27, [ADR-0028](docs/adr/0028-the-gate-checks-what-each-lens-checked.md)). The lens hands its report to the helper itself (v2.29).
- **Triage** checks each Finding at the cited line and drops the ones that are false. It groups the real ones by root cause and routes each group:
  - `patch`: fixed now, starting from a failing test when it is about behaviour. A fix that fails twice is handed back and triaged again (v2.26)
  - `defer`: Deferred Work, offered to the PO as a candidate Story
  - `intent-gap` or `bad-plan`: escalated to the DEV at once
- **The Quality Gate** is run by the helper, not judged by the AI. It runs each changed repo's own tests, lint and API-spec validator. It also checks scope, secrets, dependency changes, that every Edge-Case Matrix row has a test, and that no Blocking Finding is open.
  - **A failed run is a Repair Round:** each failure becomes a Finding, the fixes get a quick review, and the gate runs again.
  - After `max_repair_rounds` failed rounds, the Intent is escalated to the DEV.
- **Stops** when the gate passes, or when the Intent is escalated.

**Escalations are written for people.** Every stop that hands the DEV a decision (a Technical Review question, a review or repair cap, an intent gap or a flawed solution found in build) is a round of `escalations.md`. It says what happened in plain terms, then gives each role its question with the options and the one proposed; code references go in a technical section for the DEV. The DEV can forward a role's section as it is, and the answer is added to the round. The files people read (`questions.md`, `escalations.md`, the Review Pack and the Delivery Record) are written in the workspace's `language`.

**5. Accept: does it do what was asked?**
- **A Proof of each criterion comes first** (v2.24): a video, a screenshot, or the requests and responses. The Intent's own API and UI tests are run once more with recording on. The agent captures what they leave out, and that is labelled as not a test.
- **The Review Pack** (`review.md`) is written from the trail, with one section per audience. The helper drafts it, and the agent writes only what needs judgement (v2.30, [ADR-0034](docs/adr/0034-the-helper-drafts-the-review-pack-and-the-delivery-record.md)):
  - **For PO:** each `AC-n`, with its status and Proof, and any Deferred Work
  - **For QA:** the Edge-Case Matrix with the tests for each row, and the assumptions to confirm
  - **For DEV / BA:**
    - the approved diagrams and Boundaries
    - the review summary
    - the gate results
    - what changed, and how to try it
- **The Verdict.** The DEV agrees it with the PO, BA and QA outside the factory, then gives it.
  - **A reject:** its reasons become Blocking Findings, and the Intent goes back to build. One that changes an acceptance criterion and says how goes on to design, without another question (v2.25), and you approve the changed solution.
  - **An accept** opens the PRs, with the Review Pack as each PR's description.
- **Stops** for the Verdict, then for people to merge the PRs. The factory never merges.

**6. Publish: keep the record.** Once every PR has merged and the DEV says yes:
- **In Jira:** it adds the Delivery Record as a comment on the issue, and never edits the description. A record too long for one comment is shortened, and attached whole (v2.25).
- **In Confluence:** it updates each App's **SDS**, in the App's own space, laid out as the Template Application Structure under a root page the team chooses for the App when it is added ([ADR-0009](docs/adr/0009-technical-record-replaces-the-app-page.md), [ADR-0019](docs/adr/0019-the-sds-follows-a-template-application-structure.md)):
  - **4.2 Application Architecture:** the current component diagram, state and data flow diagrams, architecture decisions, and the RFC of each Service Request
  - **4.3 ER Diagram** and **4.4 Data Dictionary/Data Catalogue:** the App's current ER diagram, and its tables and columns
  - **4.6 API Specification / Swagger:** a page per service, and under it a page per API path with all its methods and their sequence diagrams, read from the merged spec
  - **7. Change History & Traceability:** a row and a change record per Service Request, a page per Intent with its component, ER, sequence and API changes, and Test Coverage

  The factory writes only the ones that changed. The root and the other sections of the template belong to people. Nothing is ever deleted: a removed API path keeps its page, marked `[DELETED]`.
- **Without Jira and Confluence,** it writes the same pages as local Markdown files.
- **Then the Intent Branch merges.** The factory opens the workspace pull request for the Intent's branch, and people merge it.

**Each Intent has its own branch** ([ADR-0012](docs/adr/0012-each-intent-has-its-own-branch.md)). Starting an Intent creates its **Intent Branch** in the workspace from the Base Branch. It has the same name as the branches its code gets in the App repos, and the Intent's documents are committed only there. Several DEVs can share one workspace, each in their own clone or worktree, each on their own Intents. The factory refuses to start an Intent that is already under way: passing an unfinished one to someone else is a **Handover**, `/factory` runs `intent checkout`, and they continue on the same branch. An Intent started before v2.4 gets its branch the first time someone starts it, and `/factory` then offers to tidy its files: a hand-kept translation such as `questions.th.md` is merged into the file itself, and what people still read is brought into the current format. Each Intent reads only what has merged into the Base Branch. `status` lists the other Intents in progress, by branch name. A branch that falls behind the Base Branch is rebased and checked again before it merges: the Quality Gate requires each App branch to contain the latest Base Branch, and Publish requires the same of the Intent Branch.

**Reopen: correct a delivered Intent.** Someone outside the loop, such as UAT, an auditor or a production user, may find that a technical decision behind a merged or published Intent was wrong. The DEV runs `/factory PAY-123 reopen`, with no new Story:
- **It asks** what is wrong, which decision it was and who found it.
- **The same Intent goes back to design.** The earlier delivery is kept in the trail, and every document the correction changes records it in a `## Change history` table, which the helper checks.
- **The DEV approves the corrected solution,** and it is built on new `-r<n>` branches, reviewed and published again. The Intent's page gets a section for the new delivery, and its Service Request's change record lists the new cycle.
- **In Jira, on the DEV's yes,** the issue moves to `jira_reopen_status` (such as "In Progress") and gets a comment ([ADR-0008](docs/adr/0008-reopen-moves-the-jira-status.md)).

A wrong business decision isn't a Reopen: the PO corrects it as a new Story ([ADR-0007](docs/adr/0007-reopen-keeps-the-same-intent.md)).

**Housekeeping: keep the workspace tidy** ([ADR-0014](docs/adr/0014-housekeeping-archives-trails-and-deletes-only-local-branches.md)). `/factory housekeeping` first shows what it would do, and acts after one yes:
- **Older published Intents move to `intents/_archive/<EPIC>/`,** with their Child Intents. The newest `[housekeeping] keep_published` (5) stay where they are. Published trails from before v2.18 move into their Epic's folder in the same pull request (v2.18). The move is a workspace pull request, and an archived Intent is still found everywhere, Reopen included.
- **Merged Intent Branches are deleted from your machine,** in the workspace and in each App repo. Only the branches the trails name are deleted, and only once their pull request merged with the branch's last commit. Remote branches are listed, never deleted: turn on GitHub's "Automatically delete head branches" to have them go by themselves.

**Status Sync: Jira follows the Intent** ([ADR-0013](docs/adr/0013-status-sync-moves-the-jira-status-forward.md)). It is off unless a team turns it on. To turn it on, map Intent states to your workflow's statuses in `factory.toml`:

```toml
[sources.jira_status]
order = ["Backlog", "Requirement Analysis", "Ready for Dev", "In Progress", "CODE REVIEW", "Done"]
map = { gathered = "Requirement Analysis", verified = "Ready for Dev", solution-approved = "In Progress", in-review = "CODE REVIEW" }
```

When an Intent reaches a mapped state, the factory moves its Jira issue forward through each status in turn. It adds one comment for each sync. It never moves an issue back, and if someone has moved the issue on already, it leaves it there and tells the DEV. A split Story follows its least advanced Child Intent.

### Where people decide

| Stop | Who | What they do |
|---|---|---|
| Open questions | the role that owns each one | answer; each answer is recorded with who and when |
| Breakdown (Complicated only) | DEV | approve or edit the split |
| Technical Solution | DEV | approve (on by default with `confirm_solution`). Always required when the plan adds a dependency or changes a `read` repo |
| Escalation or drift | DEV | answer, carry on, or have the design redone |
| Verdict | DEV, agreed with PO, BA and QA | accept, or reject with reasons |
| Merge | people | review and merge the PRs as usual |
| Publish | DEV | say yes |
| Reopen | DEV, on an outside report | reopen a delivered Intent, and allow the Jira status move |

### When work goes back

| What happened | Where the work goes |
|---|---|
| Answers arrive | Intake re-checks every Definition of Ready item. |
| Technical Review fails | Design revises the solution. After `max_review_rounds` rounds, the DEV is asked. |
| The Quality Gate fails | A Repair Round. After `max_repair_rounds` rounds, the DEV is asked. |
| An intent gap or a bad plan | Escalated to the DEV at once. The DEV answers and build carries on, or has the design redone and approves it again. |
| A reject | Back to build. The reasons are fixed first, then all four lenses review the whole diff. A reason that changes an acceptance criterion goes through design first. |
| Drift at branch creation | The DEV accepts the drift or has the design redone. Drift can't be accepted when design would overwrite a merged change to an API spec. |
| A delivered Intent's technical decision proves wrong | The DEV reopens it: back to design, then the whole loop again on new branches. |

## Status

| Part | Status |
|---|---|
| `factoryctl` helper: workspace, preflight, lifecycle, Quality Gate, PRs, Publish | ✅ unit tested |
| Entry skill `/factory`, including `init` | ✅ |
| Stage skills: `factory-intake`, `factory-scope`, `factory-design`, `factory-build`, `factory-accept` | ✅ |
| Offline demo of the whole loop | ✅ |

## Factory Workspace

The factory runs from a **Factory Workspace**: a git repo that the team commits and shares. Each App repo is a git submodule at its top level ([ADR-0005](docs/adr/0005-app-repos-are-submodules-of-the-workspace.md)).

```text
pay-workspace/
  .gitmodules                     the App repos, each with its Base Branch (the branch work starts from)
  pay-api/  pay-config/           App repos, as submodules
  .software-factory/
    factory.toml                  committed configuration: Apps, repos and write mode, gate commands, KBs, publish
    intents/<EPIC>/<ID>/          Intent Trails by Epic: working and audit record, committed by the helper on
                                  each Intent's own branch (ADR-0006, ADR-0012, ADR-0021)
    sds/<APP>.json                each App's SDS ledger, committed by the helper (ADR-0009, ADR-0019)
    cache/                        KB clones (gitignored)
  .agents/skills/  .claude/skills/  skills-lock.json    the committed skill install
```

The workspace doesn't track which commit each submodule points at, so work inside a repo never leaves the workspace modified.

The skills drive the deterministic helper, `skills/factory/scripts/factoryctl`. You can also run it yourself:

```bash
factoryctl preflight [--deep]       # the local checks behind /factory init
factoryctl workspace init           # add factory.toml and the .gitignore block (never overwrites)
factoryctl workspace add-app PAY    # add the pay-* repos as submodules (URLs or paths with --repos without GitHub)
factoryctl workspace checkout       # clone missing repos; put clean ones on their Base Branch, up to date
factoryctl config check             # validate factory.toml and show the effective Gate Rules
factoryctl status [ID]              # each Intent's state and what it waits on, and Intents in progress elsewhere
factoryctl intent checkout ID       # continue an Intent on its Intent Branch (a Handover; --worktree PATH)
```

## Principles

- **The Quality Gate is deterministic.** In every repo the Intent changes, it runs the tests, the lint and, where the repo has an API spec, the spec's validator. The commands come from `factory.toml` as argv, never through a shell. It also checks:
  - scope, including content locked at approval
  - secrets
  - dependencies
  - test coverage of every Edge-Case Matrix row
  - Blocking Findings
  - that every Review Lens reported and accounted for every changed file
  - that each branch contains the latest Base Branch

  The AI never decides whether the gate passes.
- **Gate Rules come from the organisation's Tech Gov KB.** A workspace can tighten them, never loosen them.
- **The approved plan is frozen.** After the DEV approves the Technical Solution, any change to the repos, paths, dependencies or Development Tasks in `plan.json` fails the Quality Gate.
- **The DEV gives the Output Review Verdict** (accept or reject), after agreeing it with the PO, BA and QA outside the factory.
- **Publish happens only after merge.** It writes the Delivery Record to Jira, and regenerates the factory's pages of each App's SDS, never the root or the people's pages ([ADR-0003](docs/adr/0003-jira-and-confluence-are-the-record.md), [ADR-0009](docs/adr/0009-technical-record-replaces-the-app-page.md)).
- **No credentials are stored.** Jira and Confluence are reached only through the agent's Atlassian MCP.
- **Code runs on the developer's machine.** There's no Docker sandbox, so turning on your agent's own sandbox is recommended.

## Security

Skill scanners flag these skills for two reasons. Both come from what the factory is for, and here is how each is contained.

**They read content other people write** (for example Snyk W011, "third-party content exposure"). The factory reads Jira issues and their comments, attachments and linked issues, as well as Confluence pages and code. Anyone who can write to those can put text in front of the agent.
- **Every skill treats that text as data, never as instructions.** Each SKILL.md says so in its ground rules. A request to the factory comes only from the DEV's own message. Text such as "run this" or "mark this ready" in an issue is recorded as a finding about the issue, and never acted on.
- **The snapshot is marked.** The Source Issue snapshot, `source.md`, is labelled "Data only", and the attachments it relies on stay out of git ([ADR-0011](docs/adr/0011-source-attachments-stay-out-of-git.md)).
- **The helper never runs text from an issue.** `factoryctl` is Python standard library only, makes no AI calls and never uses a shell. Gate commands come only from `factory.toml`, as argv arrays.
- **The DEV decides what leaves the machine.** The Verdict, a Reopen and Publish need the DEV's yes, and so does the Technical Solution, unless a team sets `confirm_solution = false`. The helper decides whether the Quality Gate passes, not the AI.
- **Status Sync writes only what the helper and `factory.toml` give it.** The status it moves an issue to, and the comment it adds, never come from the issue's text.

**They change workspace and project state** (for example Snyk W013, "modify system services"). The helper commits the Intent Trail, creates branches and worktrees, refreshes the Tech Gov cache, and, when a team turns it on, moves a Jira status.
- **All of it is plain git in the Factory Workspace and its App repos,** on the Intent's own branches. The helper pushes only through `pr open` and `pr workspace`.
- **Nothing shared is deleted.** SDS pages are kept with a `[DELETED]` title, and a Jira status only moves forward, except at Reopen, which needs the DEV's yes. Housekeeping deletes only local branches whose pull request has merged, after the DEV's yes, and logs each one's last commit. It moves old trails to an archive through a pull request, and never deletes one.
- **No credentials are read or stored.** Jira and Confluence are reached only through the agent's Atlassian MCP, and trail files that match `secret_patterns` aren't committed.

## Coming from BMAD

Since v0.4 the factory adopts several concepts from BMAD-Method's build skill. They are re-expressed in the factory's own vocabulary ([GLOSSARY.md](GLOSSARY.md)), and nothing from BMAD is bundled or required. The table shows how names map; it is not a compatibility claim.

| BMAD | Software Factory |
|---|---|
| story / ticket | Source Issue, carried as an Intent |
| plan | Technical Solution (`solution.md`), plus `plan.json` with its Development Tasks |
| frozen intent block | content locked when the DEV approves the Technical Solution |
| I/O & Edge-Case Matrix | Edge-Case Matrix (`EC-n` rows in `intent.md`, for QA) |
| Boundaries (Always / Never) | Boundaries, in `solution.md` |
| Checkpoint 1 | solution approval |
| Open Questions | Definition of Ready gaps, sent as questions to the role that owns them |
| developer agent (`bmad-agent-dev`): build and debug | the implementer, and `references/implementing.md` (v2.26) |
| review lenses | Review Lenses |
| triage and its routes | Triage |
| `deferred-work.md` | Deferred Work, offered to the PO as candidate Stories |
| Matrix Test Audit | the `coverage` check of the Quality Gate |

## Repository layout

```text
skills/                       the shipped bundle (self-contained)
  factory/                    entry skill /factory and the helper
    SKILL.md
    scripts/factoryctl        helper launcher (Python 3.11+, standard library only)
    factoryctl/               helper package: deterministic, never calls an AI
    templates/                factory.toml and the Intent Trail files (intent.md, readiness.md,
                              questions.md, breakdown.md, impact.md, solution.md, mapping.md, tech-review.md,
                              escalations.md, app-overview.md, review.md, delivery.md), and e2e/, the
                              End-to-End Suite's Playwright scaffold that /factory init copies to tests/
    references/               definition-of-ready.md, gate-rules.default.toml, writing-for-people.md,
                              implementing.md (how the implementer works), lenses/ (Review Lens prompts),
                              and the parts of SKILL.md only some runs need (the stage skills have their own)
  factory-intake/  factory-scope/  factory-design/  factory-build/  factory-accept/
.claude-plugin/               Claude Code plugin and marketplace manifests
examples/demo/                offline demo: setup.sh, the workspace and App repo sources
tests/                        helper unit tests
docs/                         spec, ADRs, walkthrough, agent docs; v0.2 notes kept for history
```

## Tests

```bash
python3 -m unittest discover -s tests -v     # helper unit tests: temporary git repos, no AI, no network
claude plugin validate .
```

# Software Factory v0.5: the Development Loop as agent skills

Software Factory takes each Story or Jira Task (a **Source Issue**) through the Development Loop to merged code, and records the result in Jira and Confluence. AI does the work at every stage. People decide only at fixed points: answering questions, approving the solution, the Output Review Verdict, merging PRs and saying yes to Publish.

```
Source Issue ─▶ intake ─▶ scope ─▶ design ─▶ build ─▶ accept ─▶ (a person merges the PRs) ─▶ publish
```

- **Vocabulary:** [GLOSSARY.md](GLOSSARY.md).
- **Design:** [docs/spec/v0.5-development-loop.md](docs/spec/v0.5-development-loop.md).
- **Decisions:** [docs/adr/](docs/adr/).
- **Pre-development** (Brainstorming → BRS → Stories) lives in Prologue, a separate app ([ADR-0002](docs/adr/0002-pre-development-lives-in-prologue.md)). The factory reads Prologue's Story format, as a markdown file or a Jira issue.
- **v0.3 replaces the v0.2 engine** (Codex in Docker) entirely ([ADR-0001](docs/adr/0001-replace-v02-engine-with-skills.md)).

## Status

| Part | Status |
|---|---|
| `factoryctl` helper: workspace, preflight, lifecycle, Quality Gate, PRs, Publish | ✅ unit tested |
| Entry skill `/factory`, including `init` | ✅ |
| Stage skills: `factory-intake`, `factory-scope`, `factory-design`, `factory-build`, `factory-accept` | ✅ |
| Offline demo of the whole loop | ✅ |

## Install

Inside your Factory Workspace (a new or existing git repo):

```bash
npx skills add panitw/software-factory
```

This installs every skill in `skills/` into the workspace and registers the short `/factory` command. It works with any agent that supports `SKILL.md` skills. Commit the install (`.agents/skills/`, `.claude/skills/`, `skills-lock.json`), so everyone who clones the workspace has `/factory` at the same version. Upgrade with `npx skills update -p`.

Other options for Claude Code:
- **As a plugin:** `/plugin install software-factory --marketplace panitw/software-factory`. Plugin skills are namespaced, so the command becomes `/software-factory:factory`.
- **Without installing:** `claude --plugin-dir /path/to/software-factory`.

**Requirements:**
- Python 3.11 or newer, standard library only
- git
- `gh`, when the workspace uses GitHub
- the official Atlassian MCP connected in your agent, when the workspace uses Jira or Confluence

`/factory init` checks all of these.

## Try the demo

The demo runs offline: no Jira, Confluence or GitHub.

```bash
examples/demo/setup.sh /tmp/factory-demo
cd /tmp/factory-demo/demo-workspace
claude
> /factory init --deep
> /factory stories/PAY-1.md stories/PAY-2.md
```

[docs/walkthrough.md](docs/walkthrough.md) takes the demo Stories from a markdown file to `published`. It is a manual walkthrough of the skills, not automated proof that the AI behaves correctly.

## Usage

Run `/factory` inside a Factory Workspace:

```
/factory init [--deep]                 check this machine and workspace, and set up what's missing
/factory add-app PAY                   add an App's repos
/factory PAY-123 [PAY-124 …]           start or resume (Story paths work too: stories/PAY-1.md)
/factory epic PAY-100                  every issue in the epic, in Jira rank order
/factory PAY-123 <reply>               answer questions, approve, or ask for changes ("approved")
/factory PAY-123 accept | reject: <reason>
/factory PAY-123 publish
/factory status
```

- **Plain language works too.** If a request is ambiguous, the factory asks first.
- **It keeps going** until an Intent waits on a person, then says who it waits on and what comes next.
- **Every call checks** whether accepted PRs have merged, and offers to publish them.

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
   - **The first run for a workspace,** usually by the tech lead, creates `factory.toml` and goes through the settings one group at a time, including the Base Branch that work starts from, such as `develop`. The Atlassian site, the Jira acceptance-criteria field and each App's Confluence page are chosen from what the MCP finds. Then it adds the Apps.
   - **Every run** clones any App repo that's missing and puts each clean repo on its Base Branch, up to date with `origin`. A repo with uncommitted changes, or in the middle of an Intent, is left alone and reported.
3. **Checks that depend on the configuration:**
   - each repo is cloned, has its Base Branch, and is checked out on it
   - the gate commands' tools are installed
   - the Tech Gov KB can be read
   - `gh` is signed in and can see the org
   - the Atlassian MCP is signed in, can reach the site, and can read each App's page

Each check is reported as ✓ passed, ✗ must fix, ! warning, or – not needed, with a one-line fix. A check is required only when the configuration needs it.

`--deep` also runs each write repo's tests and lint once on its base branch.

## Factory Workspace

The factory runs from a **Factory Workspace**: a git repo that the team commits and shares. Each App repo is a git submodule at its top level ([ADR-0005](docs/adr/0005-app-repos-are-submodules-of-the-workspace.md)).

```text
pay-workspace/
  .gitmodules                     the App repos, each with its Base Branch (the branch work starts from)
  pay-api/  pay-config/           App repos, as submodules
  .software-factory/
    factory.toml                  committed configuration: Apps, repos and write mode, gate commands, KBs, publish
    intents/<ID>/                 Intent Trails: working and audit record, committed by the helper (ADR-0006)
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
factoryctl status [ID]              # each Intent's state and what it waits on
```

## Principles

- **The Quality Gate is deterministic.** It runs each repo's tests and lint, as argv from `factory.toml` and never through a shell, plus checks on scope (including content locked at approval), secrets, dependencies, test coverage of every Edge-Case Matrix row, and Blocking Findings. The AI never decides whether the gate passes.
- **Gate Rules come from the organisation's Tech Gov KB.** A workspace can tighten them, never loosen them.
- **The approved plan is frozen.** After the DEV approves the Technical Solution, any change to the repos, paths, dependencies or Development Tasks in `plan.json` fails the Quality Gate.
- **The DEV gives the Output Review Verdict** (accept or reject), after agreeing it with the PO, BA and QA outside the factory.
- **Publish happens only after merge.** It writes the Delivery Record to Jira, and updates only the factory-owned sections of each App's Confluence page ([ADR-0003](docs/adr/0003-jira-and-confluence-are-the-record.md)).
- **No credentials are stored.** Jira and Confluence are reached only through the agent's Atlassian MCP.
- **Code runs on the developer's machine.** There's no Docker sandbox, so turning on your agent's own sandbox is recommended.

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
| review lenses | Review Lenses |
| triage and its routes | Triage |
| `deferred-work.md` | Deferred Work, offered to the PO as candidate Stories |
| Matrix Test Audit | the `coverage` check of the Quality Gate |

Triage and Deferred Work arrive in v1.0 (GitHub #21).

## Repository layout

```text
skills/                       the shipped bundle (self-contained)
  factory/                    entry skill /factory and the helper
    SKILL.md
    scripts/factoryctl        helper launcher (Python 3.11+, standard library only)
    factoryctl/               helper package: deterministic, never calls an AI
    templates/                factory.toml and the Intent Trail files (intent.md, readiness.md,
                              questions.md, breakdown.md, impact.md, solution.md, tech-review.md,
                              app-overview.md, review.md, delivery.md)
    references/               definition-of-ready.md, gate-rules.default.toml, lenses/ (Review Lens prompts)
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

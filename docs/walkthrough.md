# Demo walkthrough

This takes the demo Source Issues through the whole Development Loop with `/factory`, from a markdown Story to `published`: **intake → scope → design → build → accept → publish**. Everything runs offline. There's no Jira, Confluence or GitHub; the local publish target and `.md` Source Issues stand in for them.

This is a manual walkthrough of the skills. It is **not** automated proof that the AI behaves correctly. The deterministic part, the `factoryctl` helper, is covered by `tests/test_factoryctl.py`.

## 1. Set up

```bash
examples/demo/setup.sh /tmp/factory-demo
cd /tmp/factory-demo/demo-workspace
npx skills add panitw/software-factory    # or, without installing: claude --plugin-dir /path/to/software-factory
claude                                    # or open this folder in VS Code
```

You now have:

```text
/tmp/factory-demo/
  demo-workspace/        Factory Workspace: factory.toml, stories/PAY-{1,2,3,4}.md and BUG-1.md, tech-gov/, published/PAY/index.md
    pay-api/             App PAY, write repo (Python, stdlib unittest), a submodule
    pay-config/          App PAY, read repo, a submodule
  remotes/               bare repos standing in for the team's Git server (origin of each submodule)
```

The demo workspace is already configured. Check it with:

```
> /factory init --deep
```

`workspace init` finds nothing missing, and `workspace checkout` finds both repos already on `main`, so only the checks run. Every check is ✓ or –: there's no GitHub, Jira or Confluence, so those are "not needed", and `deep:pay-api` runs the demo's tests and lint once on `main`. Things to try:
- **A missing tool:** in `factory.toml`, change a `pay-api` gate command to `["no-such-tool"]`. Run `/factory init` again: `gates:pay-api` is ✗, with a fix. Change it back.
- **Off the Base Branch:** run `git -C pay-config switch -c experiment`, then `/factory init`. It puts `pay-config` back on `main` without asking. Try it again with an uncommitted change in `pay-config`: init leaves the repo alone and says why.
- **In Thai** (v2.10): in `factory.toml`, uncomment `language = "th"` under `[workspace]` before you start an Intent. `/factory` then speaks Thai to you from its first reply, and writes the text of `intent.md`, `readiness.md`, `questions.md`, `impact.md`, `solution.md`, `tech-review.md`, `escalations.md`, `review.md` and `delivery.md` in Thai. Headings, IDs such as `AC-1`, status words, technical terms, `design/` and the JSON files stay in English, and so do the helper's own messages, which the agent explains in Thai.
- **A teammate's first day:** in another folder, run `git -c protocol.file.allow=always clone --recurse-submodules /tmp/factory-demo/demo-workspace teammate`, then open `teammate` and run `/factory init`. Each repo is moved from the detached HEAD a submodule clone leaves onto `main`. The `-c` is needed only because the demo's remotes are local folders.

In a real team repo the first `/factory init` also asks for the settings and adds the Apps as submodules. After that, everyone clones the workspace and runs `/factory init`.

Each Intent's trail is in its Epic's folder, `.software-factory/intents/<EPIC>/<ID>/` (`intents/PAY-E1/PAY-1/` here: every demo Story is in Epic `PAY-E1`), on the Intent's own **Intent Branch** of the workspace (ADR-0012). `intent new` creates it from `main` and switches the workspace to it, with the same name the App branches get later, such as `feature/PAY-1-payment-reference`. The helper commits the trail there on every transition: `git log --oneline -- .software-factory/intents/PAY-1` shows one commit per step (`PAY-1: verified → analysed`, …). Nothing is pushed. To work on another Intent, `/factory` runs `factoryctl intent checkout <ID>`, which switches the workspace and the App repos to that Intent's branches. Try `factoryctl intent new PAY-1 …` from another branch: it's refused, because PAY-1 is already under way, and it points to `intent checkout`. You can check the helper's view at any point with `/path/to/software-factory/skills/factory/scripts/factoryctl status`. That's the same thing `/factory status` reports.

**Shortcut to build:** `examples/demo/setup.sh --seed-solution /tmp/factory-build` creates PAY-1 already at `solution-approved`, as if sections 2 and 3 had run. Start at section 4 with `/factory PAY-1`.

**With an End-to-End Suite:** `examples/demo/setup.sh --with-e2e /tmp/factory-e2e` also gives the workspace `tests/` and its `[e2e]` table, a stand-in for a Playwright suite in Python's standard library, so it needs no Node.js. `tests/stack.py` starts pay-api itself, as the workspace has it checked out (`pay-api/src/pay/server.py`, `GET /payments/{id}` with its test data), on `localhost:28765` (`DEMO_E2E_PORT` changes it; run by hand, `stack.py` reads the port from `factory.toml`), and the Quality Gate's `e2e` check runs `tests/api/` against it. `factoryctl e2e run <ID>` runs the same suite without recording a gate round. It can be combined with `--seed-solution`. Section 11 uses it.

## 2. Start a batch

```
> /factory stories/PAY-1.md stories/PAY-2.md
```

`/factory` runs **intake for both Stories first**, so each role gets one combined set of questions:

- **PAY-1** ("Payment reference") is precise. It should reach `verified` with no questions. Its `intent.md` has plain `AC-n` for the PO and an **Edge-Case Matrix** for QA: rows such as order 0, order 1000000 and the largest allowed order, each naming the `AC-n` it refines. A row whose outcome the Story doesn't settle may be `assumed` (for example what a non-integer order number does), and it appears under Assumptions for QA to confirm at Output Review. To see the matrix check, try it on PAY-2 while it waits in `needs-enrichment` (PAY-1 is verified at once): delete every row that refines one of its criteria and run `factoryctl intent advance PAY-2 verified`. Among the open gaps, the helper names that criterion. Put the rows back.
- **PAY-2** ("Refund a payment") is written to fail:
  - its acceptance criteria aren't testable ("should work properly")
  - "large refunds need approval" has no threshold
  - a comment from the Finance lead (partial refunds) contradicts one from the PO (full refunds only)

  It goes to `needs-enrichment`, and `questions.md` groups the questions by role, mostly for the PO, each with options. If QA has questions, its section also carries the draft Edge-Case Matrix. PAY-2 now waits on other people, so `/factory` moves on.

Then it **drives PAY-1** without stopping:

1. **Scope:** no Complexity rule fires (it adds a field to an existing endpoint, with one outcome), so PAY-1 is Simple. Nobody is asked.
2. **Impact Analysis:** reads `published/PAY/`, the local stand-in for the App's **Technical Record** in Confluence, and the `pay-api` code. In a fresh demo it holds only the root page, `index.md`: the team's own overview of the App, which the factory reads and never writes. The Architecture, ER diagram, API and Intent pages appear beside it at the first Publish. It writes `impact.md`, with citations such as `src/pay/payments.py:5`.
3. **Technical Solution:** writes `solution.md` against the four rules in `tech-gov/standards.md`, with its **Boundaries** (Always / Never), then the Design Artifacts:
   - `design/api/pay-api/openapi.json`, the whole updated spec
   - no diagram: the reference is computed inside one endpoint that answers on its own, so no diagram trigger fires, and `## Diagrams` in `solution.md` says so (PAY-2 and PAY-3 below have diagrams). Try adding an unlisted `design/state-payment.mmd` and running `factoryctl plan check PAY-1`: it's refused
   - no ER diagram and no **Field Mapping**: `pay-api` keeps no tables, so neither trigger fires, and `## Field Mappings` in `solution.md` says "None: no trigger fires". Nor does the change add an error a caller sees, so `## Errors` says so too. Try adding an unlisted `design/mapping-get.md` and running `factoryctl plan check PAY-1`: it's refused, and once you list it (`pay-api GET /payments/{id}` in the API column), each Column it names must be an attribute of PAY's ER diagram, which doesn't exist yet
   - `design/decisions.md`

   Last comes `plan.json`, limited to `pay-api` paths, with the **Development Tasks** (`DT-1`, `DT-2`, …), each naming its files, action and the `AC-n` it serves. Try emptying `tasks` and running `factoryctl intent advance PAY-1 solution-proposed`: it's refused.
4. **Technical Review:** a round is appended to `tech-review.md`. If it fails, the solution is revised and reviewed again, for up to 2 failed rounds.

It stops with **PAY-1 waiting for you to approve the solution**, and PAY-2 waiting on the PO.

## 3. Approve the solution

Things to try first:
- **Approve without review:** `factoryctl intent advance PAY-1 solution-approved --by dev` is refused while the last review isn't a pass.
- **Ask for a change:** `/factory PAY-1 add an example value to the reference in the OpenAPI spec`. The design is edited and reviewed again. The helper refuses to approve a design that changed after its last passing review.
- **No overview:** in a fresh demo, delete `published/PAY/index.md` before starting. Design writes `design/app-PAY.md`, an overview generated from the code, and Publish adds it to `architecture.md` as a draft. It also writes a placeholder `index.md` for the team to fill in, and never touches that file again.

Then approve:

```
> /factory PAY-1 approved
```

PAY-1 is `solution-approved`, and `plan.json` is fingerprinted, Development Tasks included, so build can't widen or re-plan it. `/factory` carries straight on.

## 4. Build

What to expect:

1. Build dispatches one implementer that starts with no prior context: it gets only the trail path and the files to read, and implements the approved Development Tasks as written. `factoryctl branch create` puts `pay-api` on the Intent branch, `feature/PAY-1-<slug of the title>`. `factoryctl status PAY-1 --json` shows it under `repos`.
2. Each task is one commit (`PAY-1: … [DT-n]`), with tests for AC-1 to AC-3 and their matrix rows, and only its `status` changes in `plan.json`. The updated OpenAPI spec is copied into `pay-api/api/openapi.json`.
3. Build runs `factoryctl review depth PAY-1`, which writes `review/diff-pay-api.patch` and picks the depth. PAY-1 is small, so it's `quick`: one lens reviews the patch file, not the implementer's report. The lenses' Findings are recorded, then **triaged**: each is checked at its cited line, marked `false` if it isn't real there, and the real ones are grouped by root cause and routed `patch`, `defer`, `intent-gap` or `bad-plan` (`factoryctl finding list PAY-1` shows the verdict and route). A Repair-Round fix is re-reviewed by the quick lens on `review/fix-pay-api.patch` only, written by `factoryctl diff PAY-1 --since-review`. After a reject in section 5, the first review is `thorough` whatever the size.
4. Build writes `coverage.json`, mapping each Edge-Case Matrix row to its test, then `factoryctl gate run PAY-1` repeats until the gate passes. Results go to `gates/round-NN.json`. Try deleting the entry for one row from `coverage.json` and running the gate: the `coverage` check fails and names that `EC-n`. That failed round counts as a Repair Round (`FAILED (Repair Rounds 1/3)`), so put the entry back and keep going. The round also runs `pay-api`'s `api-spec` gate, `python3 -m json.tool api/openapi.json`, on the spec build copied in from `design/api/`. The demo's spec is JSON so the standard library can check it; `plan check` already parsed it at design. A real workspace with a YAML spec points that gate at its own validator. If the gate fails, the approved spec is wrong, and `design/` is locked: Triage routes it `bad-plan`, and it goes back to design.
5. The Review Pack, `review.md`, is written in three sections: **For PO** (AC-1 to AC-3 with the matrix rows that evidence them, and the Deferred Work: any Finding Triage deferred, as a candidate Story), **For QA** (the Edge-Case Matrix with each row's test; check it matches `coverage.json` row for row, and that the assumed padding row is listed to confirm) and **For DEV / BA** (the Boundaries, the review depth and lenses, the gate result; PAY-1 has no diagrams to show). `/factory` stops and asks you to send each role its section. In the demo, you play all of them.

Things to check:
- `git -C pay-api log --oneline <base_sha>..` shows one commit per Development Task, plus one per fix (`base_sha` is under `repos` in `factoryctl status PAY-1 --json`).
- **The thorough depth, chosen by size** (in a separate `--seed-solution` demo, so it doesn't disturb the main run): once build has committed the Development Tasks, add a module of more than 300 lines outside `tests/` (for example a table of bank codes in `src/pay/bank_codes.py`), commit it, and run `factoryctl review depth PAY-1`. It prints `thorough review (… changed lines (more than 300))`, and four lenses run: Blind Hunter, Edge Case Hunter, Verification Gap and Intent Alignment. The module isn't in any Development Task, so a lens or Triage should flag it; that demo has done its job, and you can delete it.
- **Drift:** before build starts (with the `--seed-solution` shortcut, before `/factory PAY-1`), push a change to `src/pay/payments.py` from another clone of `remotes/pay-api.git`. `factoryctl branch create PAY-1` refuses and names that file, because `impact.md` cites it, and build stops for you. Build says whether the change matters to the approved solution. Continue with `factoryctl branch create PAY-1 --accept-drift --by dev --note "<why it's fine>"`, or have the design redone: `factoryctl intent advance PAY-1 solution-proposed --by dev --note "payments.py moved"` withdraws the approval, design revises the solution against the new code, and you approve it again.
- **An intent gap escalates at once.** Whether a lens finds a real gap depends on the code, so to see the mechanism on demand, raise one yourself right after `branch create`, while PAY-1 is `building` and before build dispatches the implementer (the line cited below is in the code as seeded): record it and triage it.

  ```bash
  factoryctl finding add PAY-1 --severity blocking --source code-review --text "pay-api/src/pay/payments.py:5 a payment whose stored order number is out of range: error, or no reference?"
  factoryctl finding triage PAY-1 <the id finding add printed> --verdict real --route intent-gap --group stored-range
  factoryctl finding escalate PAY-1 --group stored-range --ask "stored order number out of range: no reference, or 500?"
  ```

  The escalation is refused: `write round 1 of escalations.md first`. Write it in `.software-factory/intents/PAY-E1/PAY-1/escalations.md`, from `skills/factory/templates/escalations.md`. Head it `## Round 1 · <today> · build · intent-gap`. Under `### What happened`, say in plain terms that some stored payments have an order number outside the range the Story allows, and the Story doesn't say what to show for them. Under `### For PO`, ask: (a) show the payment without a reference, or (b) return an error. Under `### Technical detail (for DEV)`, cite the Finding. Run `finding escalate` again.

  PAY-1 is `escalated` at once, and `factoryctl status PAY-1` waits on `DEV: stored order number out of range: no reference, or 500? (escalations.md, round 1)`. `factoryctl status PAY-1 --json` shows `repair_rounds: 0`: no Repair Round was spent. Answer with `/factory PAY-1 (a)`. An answer that adds behaviour (here, a new matrix row for a stored out-of-range order) changes approved content, so build resumes to design (`escalated → solution-proposed`): design adds the row and its task, and you approve again. The helper resolves the group's Findings with your answer and the question as it resumes, and appends `**Answer** (<your git name>, <date>): (a)` to round 1 of `escalations.md`.
- **A deferred Finding:** if a lens reports something worth doing outside PAY-1 (say, logging the order number), Triage routes its group `defer` with one candidate Story, carried by the group's first Finding. It appears under For PO in the Review Pack, and after Publish in the Deferred Work section of `stories/PAY-1.delivery.md`, which the helper writes, one Story per group.
- `pay-config` is untouched, because it's a `read` repo and isn't in the plan.
- **Try the scope check:** ask the agent to also edit `pay-config/env/production.env`. The gate fails `scope`, because the change is outside the approved plan.
- **Two Intents changing one API spec** (in a separate `--seed-solution` demo): design PAY-2 to approval as in section 7. Its design also changes `api/openapi.json`. PAY-1 is on its own Intent Branch, not merged, so PAY-2's design can't read it; `factoryctl status` lists it as in progress, and `impact.md` may name it under Risks. Build, accept, merge and publish PAY-1 first. Then `factoryctl branch create PAY-2` refuses on drift on `api/openapi.json`. `--accept-drift` is refused too: copying PAY-2's whole spec would drop PAY-1's `reference`. Have the design redone (`factoryctl intent advance PAY-2 solution-proposed --by dev --note "rebase on PAY-1's spec"`): design rebases the spec on the merged one, and after the new approval the merged `api/openapi.json` keeps both changes.
- **`confirm_solution = false`** (in a fresh demo, set it under `[loop]` in `factory.toml` before starting): once the Technical Review passes, design approves PAY-1 itself, and `factoryctl status PAY-1` says `design, which approves it (confirm_solution = false)` instead of waiting on you. The DEV still approves any plan with a dependency change or a read-repo change, like PAY-3.2's.

## 5. Output Review

- **Reject once to see the loop:**

  ```
  > /factory PAY-1 reject: nothing tests the smallest order number, 1; add that boundary test
  ```

  The reason becomes a Blocking Finding, and the Intent goes back to `building`. Build triages it first (a reject reason is never `false`; if it looks met already, build asks you what you meant), has it fixed, then runs the full set of lenses on the whole diff, passes the gate again and writes a new Review Pack, with a "Changes since the last review" section.
- **A reject that changes an acceptance criterion:** `/factory PAY-1 reject: AC-1 must also cover refunds` asks for more than a fix. AC-1 was locked when you approved the solution, so build can't edit it: the gate's `scope` check fails with "intent.md Acceptance criteria changed after the DEV approved it" if it tries, and `factoryctl status PAY-1` lists the part under `locked_changes`. Instead, Triage routes the reason `bad-plan` and escalates it at once, asking you to have the design redone. Move it back to design with `factoryctl intent advance PAY-1 solution-proposed --by dev --note "AC-1 covers refunds"`: design changes AC-1, its matrix rows and tasks, the review runs again, and your new approval locks the new content.
- **Then accept:**

  ```
  > /factory PAY-1 accept
  ```

  There's no remote, so `pr open` lists the branch to merge instead of opening a PR. PAY-1 is `accepted`, waiting for the merge.

## 6. Merge and publish

Merge the way a person would, using the branch name from `factoryctl status PAY-1 --json`:

```bash
git -C pay-api switch main && git -C pay-api merge --no-ff feature/PAY-1-… && git -C pay-api push origin main
```

Pushing matters: the next Intent's branch starts from `origin/main`, and the helper refuses to start one while the local `main` has commits that aren't on `origin`.

Now run any `/factory` command, for example:

```
> /factory status
```

Every invocation checks `pr status` for accepted Intents first. PAY-1 has merged, so `/factory` offers to publish it. Say `yes`. Publish then:
- writes `delivery.md`
- writes `stories/PAY-1.delivery.md` beside the Source Issue, and commits it on PAY-1's Intent Branch (v2.15)
- records the delivery in the App's ledger, `.software-factory/technical-record/PAY.json`, and commits it on PAY-1's Intent Branch (`git log -1 -- .software-factory/technical-record`)
- writes PAY's Technical Record beside the root page, which stays unchanged:

  ```text
  published/PAY/
    index.md                    the root page: yours, never written
    architecture.md             architecture decisions and the change log (PAY-1 has no diagram)
    er-diagram.md               no ER diagram yet
    apis/index.md               the services
    apis/pay-api/index.md       pay-api's paths, read from its merged api/openapi.json
    apis/pay-api/payments-id.md GET /payments/{id}: the spec slice (no sequence diagram or Field Mapping yet)
    intents/index.md
    intents/PAY-1.md            summary, the API change ("GET /payments/{id} (pay-api, changed)"), decisions
  ```

The pages it wrote are committed with the ledger (v2.15), so `git status` is clean and the workspace pull request carries them. Every page but `index.md` opens with a banner saying the factory regenerates it. With `publish.target = "confluence"` the same pages are created under the App's root page instead, titled `PAY · Architecture`, `PAY · pay-api /payments/{id}` and so on.

Things to try:
- **Your page is yours.** Add a line to `published/PAY/index.md`. Later Publishes leave it as you wrote it.
- **Only changed pages are written.** When PAY-2 publishes (section 7), it writes its own Intent page, the new refund path's page, and the pages that list them or show its state diagram. `apis/pay-api/payments-id.md` is rewritten only if PAY-2's spec changed that path: the ledger records each page's digest, and a page that matches it is skipped.
- **The spec is read from the merge.** The path pages come from `pay-api`'s `api/openapi.json` at `origin/main`, not from PAY-1's copy in `design/`. A path someone adds outside the factory appears at the next Publish; one they remove keeps its page, titled `[DELETED] …`, with a banner naming the Intent that published the removal.

`/factory status` now shows PAY-1 as `published`. Last, its Intent Branch merges: accept runs `factoryctl pr workspace PAY-1`, which names the branch, since there's no remote. Merge it into the workspace's `main` (`git switch main && git merge --no-ff feature/PAY-1-…`), so the next Intent reads PAY-1's trail and the ledger. **That is the full loop, from a markdown Story to a published record.**

## 7. Answers for PAY-2

Answer as the DEV, quoting the PO:

```
> /factory PAY-2 PO: full refunds only; over 50,000 THB needs a supervisor approval id, otherwise reject.
  AC: POST /payments/{id}/refund on a settled payment returns 200 and REFUNDED; a second refund returns 409.
```

The answers are recorded verbatim in `intent.md` (`## Answers`, with who and when). `readiness.md` is re-checked, with the previous version kept as `readiness.prev.md`. PAY-2 then either reaches `verified` and carries on to design, or gets a shorter list of questions. Expect DEV-owned questions too, such as the endpoint contract or where the refund status is stored. You're the DEV, so answer those the same way.

Try `factoryctl intent advance PAY-2 verified` while a gap is still open: the helper refuses.

**Diagrams for a status change.** Once PAY-2 is verified and designed, a payment gains the status `REFUNDED`. That fires the state-diagram trigger, so design writes `design/state-payment.mmd` (settled → refunded, with the 409 on a second refund). The approval rule (over 50,000 THB needs a supervisor approval id, otherwise reject) has three or more branches, which fires the activity-diagram trigger too. A sequence diagram appears only if the refund calls another component or a provider; with "record only", it doesn't. Design lists each diagram under `## Diagrams` in `solution.md`. Things to try before approving:
- **A missing diagram:** delete `design/state-payment.mmd` and its row, then ask for a review (`/factory PAY-2 review it again`). The Technical Review round fails on check 10 and names the state-diagram trigger. The helper can't see triggers; this is the AI review's job.
- **An unlisted diagram:** put the file back but leave its row out. `factoryctl plan check PAY-2` refuses it. This check is the helper's.

## 8. A Complicated Intent: PAY-3

```
> /factory stories/PAY-3.md
```

PAY-3 ("Payment receipts") is complete enough to reach `verified`. If intake asks a DEV-owned question, such as where payments are looked up, answer it with `/factory PAY-3 <answer>`.

Scope finds it **Complicated**, because two rules fire:
- `new-integration`: pay-api doesn't call the Notification service today. Search `pay-api` to confirm.
- `multiple-outcomes`: a receipt you can fetch is useful without the email.

It writes `breakdown.md` and stops with a proposal like this:

```
PAY-3.1  Receipt endpoint     AC-1, AC-2, AC-3                 4 tasks  ~250  pay-api              ok           depends on –
PAY-3.2  Email the receipt    AC-4, AC-5, AC-6, AC-7, AC-8     5 tasks  ~300  pay-api, pay-config  integration  depends on PAY-3.1
```

The numbers are the factory's rough estimates, so yours will differ. Each child is worth its own loop (v2.17): about 3 Development Tasks or more, or, for PAY-3.2, the child that builds the new integration.

Things to try before approving:
- **Ask for a change:** `/factory PAY-3 put AC-3 in its own child`. `breakdown.md` is edited, with the previous version kept as `breakdown.prev.md`, and shown again. AC-3 alone is likely below the minimum size, so the factory says so and asks your reason, which goes into its Min size as `DEV: <your reason>`. Nothing is created yet: `/factory status` still lists only PAY-3. Ask for the earlier proposal back before approving.
- **Try a child too small for its own loop:** set PAY-3.1's Tasks to `2` and run `factoryctl intent advance PAY-3 broken-down --by dev --note test`. The helper refuses: PAY-3.1 is below the minimum of 3 and marked `ok`. Marking it `data-store` is refused too, because PAY-3 didn't fire `new-data-store`. Put it back.
- **Try to skip approval:** `factoryctl intent advance PAY-3 broken-down` without `--by dev` is refused.
- **Try a bad split:** remove `AC-6` from the table and run `factoryctl intent advance PAY-3 broken-down --by dev --note test`. The helper refuses, because AC-6 isn't assigned to any child. Put it back.

Then approve:

```
> /factory PAY-3 approved
```

The helper creates PAY-3.1 and PAY-3.2 in `gathered`, each with a copy of the parent's `source.md`, and each child gets its own `intent.md`. `/factory` then runs intake on both children and drives **PAY-3.1** to its solution approval.

Things to watch:
- **PAY-3.2 waits for PAY-3.1.** Once PAY-3.2 is `solution-approved`, `factoryctl branch create PAY-3.2` is refused until PAY-3.1 has merged. `/factory status` shows PAY-3.2 as waiting for PAY-3.1.
- **A read-repo change:** PAY-3.2 needs `NOTIFY_URL` in `pay-config`, a `read` repo. Design stops before proposing and asks you to allow that change. `pay-config` has no test or lint gates, so `plan check` refuses the change until it has them, and `factoryctl preflight` names it (`gates-needed:pay-config`): run `/factory init`, which offers to set up test and lint for `pay-config`. The demo has no tooling there, so init adds a minimal setup on a local `factory/gates` branch for you to merge into `main` and push (`git -C pay-config switch main && git -C pay-config merge factory/gates && git -C pay-config push origin main`), then adds the gates. The helper also requires your approval of the solution even if `confirm_solution` were `false`.

**The parent's branch merges first.** The children were created on PAY-3's Intent Branch, and each one gets its own branch from `main`, as in `pay-api`. So once the children's `intent.md` files are written, scope runs `factoryctl pr workspace PAY-3`, which names the branch to merge (there's no remote). Merge it: `git switch main && git merge --no-ff feature/PAY-3-…`. Before that, `factoryctl intent checkout PAY-3.1` is refused and says why. After it, `/factory PAY-3.1` gives PAY-3.1 its own Intent Branch and runs intake on it.

Each child goes through Output Review and Publish on its own, as in sections 5 and 6. Its Delivery Record is written as `stories/PAY-3.PAY-3.1.delivery.md`, with a `## Size: estimated and actual` table (v2.17): the Tasks and ~Lines from the breakdown against the tasks in its plan and the lines its branches changed. The helper marks PAY-3 `published` after the last child.

**Two Intents in one Technical Record.** PAY-3.2 calls the Notification service, which `pay-api` has never called, so design writes a component diagram, `design/component-PAY.mmd`, as well as the sequence diagram of the email call. The component diagram is the **whole App after the change**: design starts from the current one in `published/PAY/architecture.md`, if an earlier Intent left one, and adds the new dependency, without highlighting it. What it added goes in `design/changes.md`, under `## component-PAY.mmd`. Try deleting that section and running `factoryctl plan check PAY-3.2`: it's refused. If the email is sent while handling one API call, the Diagrams table names it in the API column (`pay-api POST /payments/{id}/receipt/email`, say); `plan check` refuses a method the spec doesn't have.

After PAY-3.1 and PAY-3.2 have both published, `published/PAY/` shows:
- `architecture.md`: **one** component diagram, the current one, and state diagrams one per entity, replaced by the latest Intent that changed it; the change log has a line per delivery
- `apis/pay-api/`: a page per path of the merged spec, including PAY-3.1's receipt path. A sequence diagram named in the API column appears on its path's page as that method's current sequence diagram
- `intents/PAY-3.md`, `intents/PAY-3.1.md` and `intents/PAY-3.2.md`: PAY-3.2's page shows its component diagram with its What changed list, its API changes and its sequence diagram. In Confluence the children's pages sit under PAY-3's

Each Intent's own diagrams also stay in its committed trail (`git log -- .software-factory/intents/PAY-E1/PAY-3.2/design`).

**What the demo doesn't show on its own.** Two cases need a teammate, and the demo has one DEV:
- **A diagram conflict.** If another Intent publishes a new component or ER diagram after PAY-3.2's design read it, `publish plan` stops and names it. Accept then writes one diagram holding both changes to `reconciled/component-PAY.mmd`, shows it to you, and only on your yes runs `factoryctl publish reconcile PAY-3.2 PAY component --by dev`.
- **A branch behind `main`.** If another Intent's branch merged into the workspace's `main` after PAY-3.2's branch started, `publish plan` refuses until PAY-3.2's branch is rebased on it, since the App-wide pages are built on the merged ledger. It also refuses while another Intent Branch has a ledger change that hasn't merged: Publish runs one Intent at a time.

Unit tests cover the helper's side of both; how accept merges two diagrams is skill behaviour, which no unit test proves.

## 9. Reopen PAY-1

Weeks after PAY-1 was published, an auditor finds a problem. PAY-1's design chose to derive the reference on read, for every payment, "so existing payments gain a reference without a migration" (`design/decisions.md`). But the old numbering left legacy payments with order numbers above 999999. For those, `payment_reference` raises, so `GET /payments/{id}` now fails for a payment it used to return. The acceptance criteria are still right: AC-2 already says such an order gets no reference. The **technical** decision, to compute the reference inside `get_payment` for every payment, was wrong. So this is a Reopen, not a new Story (ADR-0007).

PAY-1 must be `published` (section 6). Then:

```
> /factory PAY-1 reopen
```

`/factory` asks three things. Answer in one message:

```
> GET /payments/{id} fails for legacy payments with order numbers above 999999.
  Decision: design/decisions.md, derive the reference on read for every payment. Found by: Audit, Somchai
```

It confirms once: "I'll reopen PAY-1. OK?" A markdown Source Issue gets no status change, and `stories/PAY-1.md` is never edited. Say `yes`. Then:
- **The helper reopens it.** `factoryctl intent reopen PAY-1 --by … --reason … --decision …` moves PAY-1 from `published` to `analysed`, and commits the trail (`PAY-1: reopen 1 (published → analysed)`). `factoryctl status PAY-1 --json` shows the earlier delivery under `deliveries` (branch, Verdict, publish date) and the report under `reopens`.
- **The Reopen is recorded.** `intent.md` gets a `## Reopen 1` section with the auditor's words, verbatim, and a row in its `## Change history` table.
- **Design corrects the decision.** It re-reads `pay-api` at `origin/main`, which now holds PAY-1's code, and writes a new `## Read at`. It changes `design/decisions.md`: `get_payment` adds `reference` only when the order number can have one, and otherwise returns the payment without it, as AC-2 says. It revises `solution.md` there, and adds an Edge-Case Matrix row with Origin `design` for a legacy order number. If the API spec changes (marking `reference` as optional, say), design starts from the repo's merged `api/openapi.json`, not its old copy. It adds a new `todo` Development Task for the change; the earlier tasks stay `done`, and the helper refuses a reopened solution with no `todo` task. It adds a change-history row to every markdown file it changes except `tech-review.md`, whose next round starts with `Reopen 1 (…): …`. Check 12 asks whether the correction resolves the auditor's report.
- **You approve it,** always: a reopened Intent's solution needs the DEV even with `confirm_solution = false`.
- **Build runs on a new branch,** `feature/PAY-1-…-r1`, from `origin/main`. Only the new tasks are implemented. The lenses read `## Reopen 1` and check that the diff resolves it.
- **The Review Pack** has a **Reopen** part under For DEV / BA: the report, the decision and what it is now, what changed, and the earlier delivery. It is the page to show the auditor.
- **Accept, merge the `-r1` branch and push** as in sections 5 and 6, and say yes to Publish. `published/PAY/intents/PAY-1.md` is regenerated with a section per delivery cycle, carrying what this cycle changed (its decision; its API change only if design changed the spec), and the change log in `architecture.md` keeps **two** PAY-1 lines: the first delivery, and `PAY-1 · <date> · … (reopen 1: GET /payments/{id} fails …) · …`. `stories/PAY-1.delivery.md` is rewritten with a Reopen row. Change history stays in the trail: it appears on neither.

Things to try:
- **A missing change-history row.** Before design proposes the corrected solution, remove the row it added to `solution.md`, and run `factoryctl intent advance PAY-1 solution-proposed`. The helper refuses and names `solution.md`. This check is the helper's, not the AI's.
- **No correction planned.** Right after the Reopen, run `factoryctl intent advance PAY-1 solution-proposed` before design has done anything: the helper refuses, because `plan.json` has no `todo` task for the correction.
- **A business correction is not a Reopen.** Try `/factory PAY-1 reopen` with "the reference should use the order date, not the payment date". That changes what the PO asked for, so `/factory` says the PO raises a new Story, and reopens nothing.
- **Too early.** Start PAY-2 if it isn't yet (`/factory stories/PAY-2.md`). While it waits for answers or approval, `factoryctl intent reopen PAY-2 --by x --reason y --decision z` is refused: only a merged or published Intent is reopened.
- **A second Reopen** of the same Intent works the same way, on `-r2` branches, with rows for Reopen 2.
- **A Child Intent.** Once PAY-3 is `published` (section 8), reopen PAY-3.1. PAY-3 goes back to `broken-down`, and is `published` again when PAY-3.1 is. `factoryctl intent reopen PAY-3 …` is refused: a parent has no code of its own. PAY-3.2 merged after PAY-3.1 and added an endpoint to the spec: PAY-3.1's old copy in `design/api/` doesn't have it. The API pages are read from the merged spec, so they keep PAY-3.2's endpoint either way. If the correction changes the spec, design starts from the merged one, so PAY-3.1's own Intent page shows only its correction.

**What the offline demo can't show.** With a Jira Source Issue, the confirmation also says "move <KEY> to `<jira_reopen_status>` and comment: '…'", and on yes the factory makes that one status change and the comment through the Atlassian MCP (ADR-0008). The demo has no Jira, so that part isn't exercised here. Unit tests cover the helper's side (`[sources] jira_reopen_status` in `config check`); the MCP calls themselves are skill behaviour, which no unit test proves.

## 10. Status

```
> /factory status
```

Every Intent is listed with its state and what it waits on, grouped as waiting on you, waiting on others, ready for the factory, and done. Child Intents appear under their parent. `status` only reads; it changes nothing.

## 11. A Test Backfill: PAY-4 and BUG-1

A **Test Backfill** (v2.13, ADR-0017) adds End-to-End Suite tests for behaviour the Apps already have, and changes no App repo. Set up with both flags, and take PAY-1 to `published` first (sections 4 to 6), so there is an earlier Intent whose rows have only unit tests:

```bash
examples/demo/setup.sh --seed-solution --with-e2e /tmp/factory-backfill
```

Then:

```
> /factory coverage
```

PAY's Tests page (`published/PAY/tests.md`) lists PAY-1's five rows, each with unit tests only. `.software-factory/technical-record/test-coverage.md` holds the same view for the workspace.

```
> /factory tests stories/PAY-4.md
```

`stories/PAY-4.md` asks for what pay-api already does: `GET /payments/{id}` returns the payment, so try it as a Test Backfill once PAY-1 is published. (Start it with `/factory stories/PAY-4.md` instead, and intake should find that pay-api already does it, stop before creating anything, and ask you to answer `/factory tests stories/PAY-4.md` or `/factory stories/PAY-4.md`.) What to expect:

1. **Intake** runs `intent new PAY-4 … --backfill --by dev`. `factoryctl status` marks it "(Test Backfill)". Without `--by dev` the helper refuses: only the DEV decides an Intent is a backfill. In a workspace without `[e2e]` it refuses too, and the agent offers `/factory init`.
2. **The Edge-Case Matrix describes pay-api as it is.** Rows the Story doesn't settle are read from the code, with Origin `code pay-api/src/pay/payments.py:<line>`, such as the zero-padding for payment 3 (order 7). A last `Covers` column names the PAY-1 rows a row tests, such as `PAY-1/EC-1, PAY-1/EC-5`. Try `PAY-1/EC-9`: `verified` is refused, since PAY-1 has no such row.
3. **Design** writes `plan.json` with `"repos": []`, `"workspace": {"paths": ["tests/api/…"]}` and `"apps": ["PAY"]`, and `## Test levels` with at least one API row. A Unit row names a unit test pay-api already has, such as `tests/test_payments.py test_reference_format`. An acceptance criterion whose rows are all Unit needs no Development Task. Check 14 of the Technical Review covers the rest.
4. **Build** writes the API tests in `tests/api/`, runs them with `factoryctl e2e run PAY-4` before the gate, and commits them on the workspace's Intent Branch: `branch create` says "in the workspace only". `coverage.json` names each workspace test, and for the Unit row pay-api's test, which the gate finds on pay-api's `main` without running it. The gate's `e2e` check starts the demo App, runs `tests/api/`, and stops it. **Try a wrong row:** change a test to expect `PAY-20261128-7` for payment 3. The suite fails, and build doesn't change the test to pass. It records a Finding, triages it `intent-gap` and escalates: you decide whether the row is wrong (design corrects it) or pay-api is (a Bug, as Deferred Work, and the row is dropped).
5. **Accept.** `pr open` names the workspace's Intent Branch to merge, the first of two. Merge it (`git switch main && git merge --no-ff feature/PAY-4-…`, then switch back). The next `/factory` command records `merged` and brings the branch up to `main`.
6. **Publish** writes PAY-4's Intent page, marked a Test Backfill, with the workspace pull request. The Tests page now lists PAY-4's tests under PAY-1/EC-1 and EC-5 too, marked "(from PAY-4)", and the summary counts those rows as tested from outside. `pr workspace` names the branch again, for the ledgers: the second merge.

**A Bug's backfill:** `stories/BUG-1.md` is the padding Bug that PAY-1's code already fixes. `/factory tests stories/BUG-1.md` checks it like any Bug (B1 to B4), and its first row still follows the reproduce steps, for payment 3. Design writes `## Earlier fix` instead of `## Root cause`: PAY-1 and why the Bug happened. No task has `reproduces`, because the test passes on the current code. Publish refuses a Delivery Record with a `## Root cause` instead of `## Earlier fix`.

## 12. A later Story changes an earlier one: PAY-5

`stories/PAY-5.md` raises PAY-1's limit: order numbers now go up to 9,999,999, and a seven-digit one is written in full. PAY-1's row EC-4 (order 1000000 gives a `ValueError`) no longer holds. Start from a workspace where PAY-1 is published, then:

```
> /factory stories/PAY-5.md
```

1. **Intake** reads `.software-factory/technical-record/test-coverage.md` and finds PAY-1's rows. The row for order 1000000 has Origin `source` and `PAY-1/EC-4` in its last `Supersedes` column, with the whole new outcome, `PAY-20261128-1000000`, in its Then. Item 13 of `readiness.md` cites PAY-1/EC-4 and the Story's words that change it. Try `PAY-1/EC-9`, or the column on a row with Origin `assumed`: `verified` is refused. PAY-1/EC-1 (order 42) and EC-3 (order 0) still hold, and PAY-5 doesn't name them.
2. **Design** plans a task that changes PAY-1's unit test for EC-4, naming its file. Check 15 of the Technical Review asks that nothing else of PAY-1 is made untrue. If design finds an earlier row the Story doesn't mention, it asks you rather than superseding it.
3. **Build.** `factoryctl coverage report PAY-5` lists the PAY-1 tests whose own lines PAY-5 changed, each `changed` or `gone`, and whether its row is superseded. A PAY-1 test in the same file that PAY-5 didn't touch isn't listed (v2.15). **Try removing another PAY-1 test,** such as the one for EC-3: the gate's `coverage` check fails, naming PAY-1/EC-3, because that row still holds. A PAY-1 test that fails for a row PAY-5 doesn't supersede is triaged `intent-gap`, never changed to pass.
4. **Accept.** The Review Pack's **Behaviour this changes** (for the PO) and **Rows this replaces** (for QA) show PAY-1/EC-4's old outcome next to the new one.
5. **Publish.** PAY's Tests page shows PAY-1/EC-4 as "Superseded by PAY-5/EC-n", without its tests, and the summary counts one row superseded. PAY-1's own Intent page stays as it was delivered. A later Story that changes the limit again names PAY-5's row, not PAY-1/EC-4: the helper refuses a row that is already superseded.


# Demo walkthrough

This takes the demo Source Issues through every stage: **intake → scope → design → build → accept → publish**. Everything runs offline. There's no Jira, Confluence or GitHub; the local publish target and an `.md` Source Issue stand in for them.

This is a manual walkthrough of the skills. It is **not** automated proof that the AI behaves correctly. The deterministic part, the `factoryctl` helper, is covered by `tests/test_factoryctl.py`.

> The `/factory` entry skill ([#11](https://github.com/panitw/software-factory/issues/11)) isn't built yet, so each section calls a stage skill by name. This document will switch to `/factory` in #11.

## 1. Set up

```bash
examples/demo/setup.sh /tmp/factory-demo
cd /tmp/factory-demo/demo-workspace
claude --plugin-dir /path/to/software-factory     # or install the plugin
```

You now have:

```text
/tmp/factory-demo/
  demo-workspace/        Factory Workspace: factory.toml, repos.txt, stories/PAY-{1,2,3}.md, tech-gov/, published/PAY.md
  pay-api/               App PAY, write repo (Python, stdlib unittest)
  pay-config/            App PAY, read repo
```

To see where things stand at any point, run `/path/to/software-factory/skills/factory/scripts/factoryctl status`. Each Intent's trail is in `.software-factory/intents/<ID>/`.

**Shortcut to build:** `examples/demo/setup.sh --seed-solution /tmp/factory-build` creates PAY-1 already at `solution-approved`, as if sections 2–4 had run. Start at section 5.

## 2. Intake

Start with two Stories:

```
> /factory-intake stories/PAY-1.md stories/PAY-2.md
```

- **PAY-1** ("Payment reference") is precise. It should reach `verified` with no questions. At most it will have an Assumption, such as what "payment date" means, which then appears in `intent.md` for confirmation at Output Review.
- **PAY-2** ("Refund a payment") is written to fail:
  - its acceptance criteria aren't testable ("should work properly")
  - "large refunds need approval" has no threshold
  - a comment from the Finance lead (partial refunds) contradicts one from the PO (full refunds only)

  It goes to `needs-enrichment`, and `questions.md` groups the questions by role, mostly for the PO, each with options.

Answer as the DEV, quoting the PO:

```
> /factory-intake PAY-2  PO: full refunds only; over 50,000 THB needs a supervisor approval id, otherwise reject.
  AC: POST /payments/{id}/refund on a settled payment returns 200 and REFUNDED; a second refund returns 409.
```

The answers are recorded verbatim in `intent.md` (`## Answers`, with who and when). `readiness.md` is re-checked, with the previous version kept as `readiness.prev.md`, and PAY-2 reaches `verified`, or gets a shorter list of questions. Try `factoryctl intent advance PAY-2 verified` while a gap is still open: the helper refuses. Expect DEV-owned questions as well, such as the endpoint contract or where the refund status is stored. You're the DEV, so answer those yourself the same way.

## 3. Scope

Take a third Story through intake, then run scope on PAY-1 and PAY-3:

```
> /factory-intake stories/PAY-3.md
> /factory-scope PAY-1
> /factory-scope PAY-3
```

PAY-3 ("Payment receipts") is complete enough to reach `verified`. If intake asks a DEV-owned question, such as where payments are looked up, answer it yourself as in section 2.

- **PAY-1 is Simple.** No rule fires: it adds a field to an existing endpoint, with one outcome. The skill records `--complexity simple` with a one-line reason and says it continues to design, asking nothing.
- **PAY-3 is Complicated.** Two rules fire:
  - `new-integration`: pay-api doesn't call the Notification service today. Search `pay-api` to confirm.
  - `multiple-outcomes`: a receipt you can fetch is useful without the email.

  The skill writes `breakdown.md` and stops with a proposal like this:

  ```
  PAY-3.1  Receipt endpoint     AC-1, AC-2, AC-3   depends on –
  PAY-3.2  Email the receipt    AC-4, AC-5, AC-6, AC-7, AC-8   depends on PAY-3.1
  ```

Things to try before approving:
- **Ask for a change**, for example "put AC-3 in its own child". The skill edits `breakdown.md` and shows it again. Nothing is created yet: `factoryctl status` still lists only PAY-3.
- **Try to skip approval:** `factoryctl intent advance PAY-3 broken-down` without `--by dev` is refused.
- **Try a bad split:** remove `AC-6` from the table and run `factoryctl intent advance PAY-3 broken-down --by dev`. The helper refuses, because AC-6 isn't assigned to any child. Put it back.

Then approve: `approved`. The helper creates PAY-3.1 and PAY-3.2 in `gathered`, each with a copy of the parent's `source.md`. The skill writes each child's `intent.md`. Now `factoryctl status` shows:
- PAY-3 is `broken-down`, waiting on its Child Intents.
- The two children are in `gathered`, waiting on intake.

Run `/factory-intake PAY-3.1 PAY-3.2` to verify the children. Once PAY-3.2 reaches `solution-approved`, `factoryctl branch create PAY-3.2` is refused until PAY-3.1 has merged, and `factoryctl status` says PAY-3.2 is waiting for PAY-3.1. Each child is published on its own, and the helper marks PAY-3 `published` after the last one.

## 4. Design

```
> /factory-design PAY-1
```

What to expect:

1. **Impact Analysis.** The skill reads `published/PAY.md`, the stand-in for the App's Confluence page, and the code in `pay-api`. It writes `impact.md`, which names `pay-api` with citations such as `src/pay/payments.py:5`, and `pay-config` as unaffected. PAY-1 moves to `analysed`.
2. **Technical Solution.** It writes `solution.md` against the four rules in `tech-gov/standards.md`. It also writes the Design Artifacts:
   - `design/api/pay-api/openapi.yaml`, the whole updated spec
   - a `design/sequence-*.mmd` diagram
   - `design/decisions.md`, for example "derive the reference on read, don't store it"

   Then it writes `plan.json`, limited to `pay-api` paths, and runs `factoryctl plan check`. PAY-1 moves to `solution-proposed`.
3. **Technical Review.** A round is appended to `tech-review.md` and recorded with `factoryctl tech-review`. If it fails, the skill revises the solution and reviews again, for up to 2 rounds.
4. **Approval.** `confirm_solution = true`, so it stops and asks you to approve.

Things to try:
- **Approve without review:** `factoryctl intent advance PAY-1 solution-approved --by dev` before any review round is refused.
- **Re-review without changes:** after a `fail`, `factoryctl tech-review PAY-1 pass` is refused until `solution.md`, `plan.json` or `design/` changes.
- **Change after review:** ask for a change, such as "add an example to the OpenAPI spec". The skill edits the design and reviews it again before asking for approval. The helper refuses to approve a design that changed after its last passing review.
- **No App page:** in a fresh demo, delete `published/PAY.md` before running design. The skill writes `design/app-PAY.md`, an overview generated from the code, and Publish later adds it to the page as a draft.

Then approve: `approved`. PAY-1 is `solution-approved`, and `plan.json` is fingerprinted, so build can't widen it.

**A read-repo change:** run `/factory-design PAY-3.2` once PAY-3.2 is verified. It needs `NOTIFY_URL` in `pay-config`, a `read` repo, so the skill stops before proposing and asks you to allow that change. The helper then requires your approval of the solution even if `confirm_solution` were `false`.

## 5. Build

```
> /factory-build PAY-1
```

What to expect:

1. The skill fills the Development Tasks in `plan.json` and runs `factoryctl branch create`. `pay-api` is now on the Intent branch, `feature/PAY-1-<slug of the title>`, for example `feature/PAY-1-payment-reference` in the seeded demo. `factoryctl status PAY-1 --json` shows it under `repos`.
2. It implements each task with one commit (`PAY-1: … [DT-n]`), adds tests for AC-1 to AC-3, and copies the updated OpenAPI spec into `pay-api/api/openapi.yaml`.
3. It reviews the whole diff and records Findings (`factoryctl finding list PAY-1`).
4. It runs `factoryctl gate run PAY-1` until the gate passes. Results go to `gates/round-NN.json`.

Things to check:
- `git -C ../pay-api log --oneline main..` shows one commit per Development Task.
- `pay-config` is untouched, because it's a `read` repo and isn't in the plan.
- **Try the scope check:** ask the agent to also edit `pay-config/env/production.env`. The gate fails `scope`, because the change is outside the approved plan.

## 6. Output Review

```
> /factory-accept PAY-1
```

The skill writes `review.md`, the Review Pack, and stops, asking you to share it with the PO, BA and QA. In the demo, you play all of them.

- **Reject once to see the loop:** `reject: the reference must be upper case`. That reason becomes a Blocking Finding, and the Intent goes back to `building`. Run `/factory-build PAY-1` to fix it, then `/factory-accept PAY-1` again.
- **Then accept:** `accept`. There's no remote, so `pr open` lists the branch to merge instead of opening a PR.

## 7. Merge and publish

Merge the way a person would:

```bash
git -C ../pay-api switch main && git -C ../pay-api merge --no-ff feature/PAY-1-payment-reference   # your branch name, from factoryctl status
```

```
> /factory-accept PAY-1
```

The skill runs `factoryctl pr status` and sees the merge. It asks whether to publish. Say yes. It then:
- writes `delivery.md`
- writes `stories/PAY-1.delivery.md` beside the Source Issue
- updates `published/PAY.md`, the stand-in for the App's Confluence page. The factory-owned sections (API spec, Sequence diagrams, Architecture decisions, Change log) are added below the human-written text, which stays unchanged.

`factoryctl status` now shows PAY-1 as `published`.

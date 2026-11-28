# Demo walkthrough

This takes the demo Intent **PAY-1** ("Payment reference") through the stages built so far: **build → accept → publish**. Everything runs offline. There's no Jira, Confluence or GitHub; the local publish target and an `.md` Source Issue stand in for them.

This is a manual walkthrough of the skills. It is **not** automated proof that the AI behaves correctly. The deterministic part, the `factoryctl` helper, is covered by `tests/test_factoryctl.py`.

> Intake, scope and design ([#8](https://github.com/panitw/software-factory/issues/8)–[#10](https://github.com/panitw/software-factory/issues/10)) and the `/factory` entry skill ([#11](https://github.com/panitw/software-factory/issues/11)) aren't built yet. Until they are, `--seed-solution` creates PAY-1 already at `solution-approved`, as if those stages had run. This document will be extended to the full loop in #11.

## 1. Set up

```bash
examples/demo/setup.sh --seed-solution /tmp/factory-demo
cd /tmp/factory-demo/demo-workspace
claude --plugin-dir /path/to/software-factory     # or install the plugin
```

You now have:

```text
/tmp/factory-demo/
  demo-workspace/        Factory Workspace: factory.toml, repos.txt, stories/PAY-1.md, tech-gov/, published/PAY.md
  pay-api/               App PAY, write repo (Python, stdlib unittest)
  pay-config/            App PAY, read repo
```

To see where things stand, run `../../path/to/skills/factory/scripts/factoryctl status`. It reports PAY-1 as `solution-approved`, waiting on build. Its trail is in `.software-factory/intents/PAY-1/`; read `intent.md`, `solution.md` and `plan.json`.

## 2. Build

```
> /factory-build PAY-1
```

What to expect:

1. The skill fills the Development Tasks in `plan.json` and runs `factoryctl branch create`. `pay-api` is now on `feature/PAY-1-payment-reference`.
2. It implements each task with one commit (`PAY-1: … [DT-n]`), adds tests for AC-1 to AC-3, and copies the updated OpenAPI spec into `pay-api/api/openapi.yaml`.
3. It reviews the whole diff and records Findings (`factoryctl finding list PAY-1`).
4. It runs `factoryctl gate run PAY-1` until the gate passes. Results go to `gates/round-NN.json`.

Things to check:
- `git -C ../pay-api log --oneline main..` shows one commit per Development Task.
- `pay-config` is untouched, because it's a `read` repo and isn't in the plan.
- **Try the scope check:** ask the agent to also edit `pay-config/env/production.env`. The gate fails `scope`, because the change is outside the approved plan.

## 3. Output Review

```
> /factory-accept PAY-1
```

The skill writes `review.md`, the Review Pack, and stops, asking you to share it with the PO, BA and QA. In the demo, you play all of them.

- **Reject once to see the loop:** `reject: the reference must be upper case`. That reason becomes a Blocking Finding, and the Intent goes back to `building`. Run `/factory-build PAY-1` to fix it, then `/factory-accept PAY-1` again.
- **Then accept:** `accept`. There's no remote, so `pr open` lists the branch to merge instead of opening a PR.

## 4. Merge and publish

Merge the way a person would:

```bash
git -C ../pay-api switch main && git -C ../pay-api merge --no-ff feature/PAY-1-payment-reference
```

```
> /factory-accept PAY-1
```

The skill runs `factoryctl pr status` and sees the merge. It asks whether to publish. Say yes. It then:
- writes `delivery.md`
- writes `stories/PAY-1.delivery.md` beside the Source Issue
- updates `published/PAY.md`, the stand-in for the App's Confluence page. The factory-owned sections (API spec, Sequence diagrams, Architecture decisions, Change log) are added below the human-written text, which stays unchanged.

`factoryctl status` now shows PAY-1 as `published`.

> Part of `factory-build`, read only when its `SKILL.md` says so (v2.30). Its ground rules apply here too. Paths are relative to the folder of that `SKILL.md`, and a step or section not found here is there.

## Test Backfill (v2.13, ADR-0017)

When `factoryctl status <ID> --json` shows `backfill`, the Intent changes no App repo: its Development Tasks write End-to-End Suite tests in the workspace's `tests/`. The steps above apply, with these differences:

- **`branch create`** creates no App branch. The tests are committed on the workspace's Intent Branch. It still refuses on drift: the code the matrix rows cite has moved since design read it.
- **A backfill test describes the App as it is.** Write each test from its Edge-Case Matrix row, and run it against the Apps as they are. A test that fails means the App or the row is wrong, never that the test should change to pass. Record it as a blocking Finding with what the test showed, triage it `intent-gap`, and escalate it (step 4). The DEV decides:
  - **The row is wrong:** the answer corrects it, through design: `factoryctl intent advance <ID> solution-proposed --by dev --note "<answer>"`. When the row covered an earlier published row the App no longer meets, the answer may supersede it, naming the Intent or commit that changed the App (intake's "Test Backfill").
  - **The App is wrong:** the DEV raises a Bug for it, which the factory fixes as an Intent of its own. Record it as Deferred Work (a `defer` Finding with `--title`, `--app`, `--why`, `--ac` and `--evidence`), and design drops the row.

  A failure caused by the test itself, such as a wrong selector or wrong test data, is a `patch` like any other.
- **`coverage.json`**: each API or UI row names its workspace test. A Unit row names the existing unit test that design named in `## Test levels`, in its App repo (`{"repo": "pay-api", "file": "tests/test_app.py", "test": "test_retry"}`), although that repo isn't in the plan. The gate checks that the test is in that file on the repo's Base Branch, but doesn't run it.
- **Review depth** counts the suite's changed lines as code, against the same 300-line rule.
- **The gate's `up-to-date` check** also requires the workspace's Intent Branch to contain its Base Branch. When it fails, merge the Base Branch into the Intent Branch (`git merge <Base Branch>` in the workspace, or `origin/<Base Branch>`), and run the gate again.

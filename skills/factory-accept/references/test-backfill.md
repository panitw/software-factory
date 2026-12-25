> Part of `factory-accept`, read only when its `SKILL.md` says so (v2.30). Its ground rules apply here too. Paths are relative to the folder of that `SKILL.md`, and a step or section not found here is there.

### Test Backfill (v2.13, ADR-0017)

When `factoryctl status <ID> --json` shows `backfill`, there are no App pull requests. The workspace's own Intent Branch carries the tests, and two workspace pull requests are opened:

- **Review Pack.** The helper's draft allows for a backfill (v2.30): the `code` rows, with the code they cite, are under **Assumed rows to confirm**, for QA to confirm that each describes what the App should do, and What changed is one `workspace` row. Its Proof is made in the same way (v2.24): the tests it adds are the ones recorded.
- **Accept.** `factoryctl pr open <ID>` commits the trail, then opens the **first** workspace pull request from the Intent Branch into the Base Branch. On GitHub it pushes the branch and opens the pull request with the Review Pack as its description. Otherwise it names the branch to merge. This pull request holds the tests and the trail so far. The Intent moves to `accepted`. Say that this is the delivery, and that people merge it.
- **`accepted`.** `factoryctl pr status <ID>` reports `merged` once that pull request has merged. It also brings the Intent Branch up to the Base Branch when that can be done by fast-forward, so Publish follows the merge. After a squash merge it can't: Publish then asks for a rebase, as Publish step 4 says.
- **Publish** goes as above. The Delivery Record's PRs row is the workspace pull request. **A Bug's backfill** has `## Earlier fix` instead of `## Root cause`: what fixed it, from `solution.md`, in plain terms. `publish plan` refuses its record without the section. The SDS writes the Intent to the Apps in `plan.json` `"apps"`.
- **`published`.** `factoryctl pr workspace <ID>` opens the **second** pull request, with the ledgers and the trail that Publish committed, as for every Intent.

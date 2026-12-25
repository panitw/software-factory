# Impact Analysis: {{ID}}

## Read at

The commit each repo was read at: after `git -C <repo> fetch origin <Base Branch>`, `git -C <repo> rev-parse origin/<Base Branch>` (or `HEAD` for a repo with no `origin`). After `branch create`, `factoryctl drift` lists the files cited here or in `solution.md` that changed between this commit and the build's base.

| Repo | Commit |
|---|---|
| {{repo}} | {{full SHA}} |

## Impact

| App | Repo | Mode | Impact (cite `repo/path:line`) |
|---|---|---|---|
| {{APP}} | {{repo}} | {{write / read}} | {{what changes, or "none"}} |

## SDS read

- {{APP}}: {{root page id and the pages read (the root and the pages under 1. Overview; 4.2, 4.3, 4.4 and the paths touched under 4.6), or publish.local_dir/APP/ and its files read}}; {{the latest row of page 7, or "no Intent published to it yet: no 4.2–4.6 or 7 pages"}}; {{"overview read on the root", or "no overview on the root: draft written to design/app-APP.md"}}

## Existing behaviour this builds on

- {{the current code path, endpoint, table or integration, with citations}}

## Risks

- {{compatibility, data migration, performance, security; or "none found"}}

## Change history

<!-- One row for each Reopen that changed this file (ADR-0007), added by the stage that changes it.
     The helper refuses to move on while a file changed since a Reopen has no row for it. -->

| Reopen | Date | Reported by | Reason | What changed in this file |
|---|---|---|---|---|

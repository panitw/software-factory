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

## App pages read

- {{APP}}: {{Confluence page id, or publish.local_dir/APP.md}}, {{last change-log entry, or "no page: draft written to design/app-APP.md"}}

## Existing behaviour this builds on

- {{the current code path, endpoint, table or integration, with citations}}

## Risks

- {{compatibility, data migration, performance, security; or "none found"}}

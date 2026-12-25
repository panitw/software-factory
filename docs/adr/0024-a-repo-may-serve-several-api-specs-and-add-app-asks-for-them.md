---
status: accepted
amends: 0009
---

# A repo may serve several API specs, and add-app asks for them

ADR-0009 gives each App's SDS a page per API path, built at Publish from the repo's `api_spec` as merged on its Base Branch. Until v2.21 nothing asked for that setting: `add-app` asked for the repos, the space and the root, and the DEV added test and lint commands by hand. In one workspace no repo had an `api_spec`, so page 4.6 said only "No repo of this App has an `api_spec` in factory.toml", though Intents had added and changed pay-api's methods. Design had seen the missing setting and taken the path for a repo without a spec: errors listed in `solution.md`, no copy in `design/api/`, and the repo's YAML changed directly. pay-api also serves two specs, `api/inbound/inbound-v1.yaml` (the code is generated from it) and `api/inbound/test-v1.yaml` (its test routes), and `api_spec` could name only one.

- **`api_spec` is one path or a list of paths.** Each needs a file name of its own within the repo, because design keeps its copy as `design/api/<repo>/<file name>` and Build copies it back to the path with that name. The repo's pages stay one service page and one page per path. The service page lists each file's paths under its own heading, and a path that two files have gets the first file's page, with the duplicate noted.
- **`add-app` lists each write repo's OpenAPI files and the DEV chooses.** The helper finds the files git tracks whose start has a top-level `openapi` or `swagger` key, which is deterministic, and returns the ones not in `api_spec`. The DEV says which describe the APIs the repo serves. `--api-spec REPO=PATH`, once per file, records the choice, on a new repo or on one configured before. `--list` gives the files again for an App already configured, which is how a workspace from before v2.21 is asked.
- **Drift is per file.** Only a file this design replaces whole is always relied on. Another spec file of the repo counts only when design cites it, like any other file.

## Considered Options

- **Take every OpenAPI file in the repo.** Rejected because a repo also keeps specs of the APIs it calls (pay-api's `api/outbound/`) and copies kept as documentation (its `docs/`). Their paths would appear under 4.6 as the App's own, and design would be asked to keep them up to date.
- **One `api_spec` per repo, with a test spec merged in or left out.** Rejected because the files are the team's, and how they are split is decided by their build (pay-api generates its server from each file separately). Leaving one out drops methods Intents change.
- **A page under 4.6 per file.** Rejected because the template has one page per service, and readers look for a path, not for the file it is in. The file is named on each path page.
- **Have the agent guess the files from the repo's layout.** Rejected because which files a repo serves is the DEV's decision, and the helper can list the candidates deterministically.
- **A `preflight` warning for OpenAPI files outside `api_spec`.** Not done: a repo may rightly have specs it doesn't serve, so the warning would never go away. `/factory init` asks about them once for a workspace from before v2.21.

## Consequences

- A repo's `api-spec` gate validates every one of its files: one gate per file, or one command that checks them all.
- The SDS ledger records a repo's `files` instead of its `file`, at the next Publish to the App. An `api_spec` of one path gives the same pages as before.
- A repo's paths are recorded only when every one of its files can be read, as they were for one file: a file missing at the Base Branch, or one the helper can't slice, leaves the recorded paths as they were.
- Which files a repo serves, and the commands that validate them, are SKILL.md behaviour, checked only by a walkthrough.

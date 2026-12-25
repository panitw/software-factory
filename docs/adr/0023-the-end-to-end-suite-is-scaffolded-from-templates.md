---
status: accepted
amends: 0016
---

# The End-to-End Suite is scaffolded from templates

ADR-0016 puts the End-to-End Suite under the workspace's `tests/`, and `/factory init` offered to scaffold Playwright there. Until v2.20 the skill described the files and the agent wrote them: `playwright.config.ts` "reading `process.env.BASE_URL`", following `references/testing/playwright-config.md`. That reference shows an environment map that exits when its environment is unknown. In one workspace the agent followed it and threw when `BASE_URL` was unset. The Quality Gate always sets it from `[e2e] env`, so the gate passed. But VS Code's Playwright extension loads the config with no environment, so it showed the config as an error and listed no tests. Each team's agent had also written a different config.

`/factory init` now copies the scaffold from `skills/factory/templates/e2e/`: `package.json`, `playwright.config.ts`, `.gitignore`, `api/smoke.spec.ts` and `ui/smoke.spec.ts`. The config must load with no environment:

- **Both URLs default to localhost and nothing throws.** `API_BASE_URL` is the `api` project's base URL and `BASE_URL` the `ui` project's. The gate sets them from `[e2e] env`. Without them, the editor and a plain `npx playwright test` still list the tests, and a run fails on the connection, where the cause is plain.
- **The `ui` project exists only when `tests/ui/` does,** so the same file serves a workspace whose Apps have only APIs. The agent copies the files as they are. It may change only the default ports and each smoke test's path.
- **The agent checks the copy:** with no URL set, `npx --prefix tests playwright test --config tests/playwright.config.ts --list` must list the smoke tests.

## Considered Options

- **Keep describing the files, and fix the wording** to say "default, don't throw". Rejected because the files would still differ per team, and a description is easy to follow loosely: the next reference fragment the agent reads could pull it another way.
- **Fail fast when a URL is unset,** as the reference does. Rejected because the gate always sets the URLs, so the check would only ever fire where no one asked for a run, in the editor. A wrong default fails on the first request, with the URL in the error.
- **One `BASE_URL` for both projects,** as before. Rejected because an API and a web UI usually listen on different ports, as in one team's stack (`:8080` and `:3000`), and a team would have to edit the config to tell them apart.
- **A helper command that writes the scaffold.** Not needed yet: copying five files needs no logic, and the agent already asks whether the Apps have a UI. A helper command would be worth it if the scaffold took parameters.

## Consequences

- Every workspace set up from v2.20 has the same suite config. A change to it is a change to the template, released with the factory.
- `[e2e] env` names `API_BASE_URL` and, with a UI, `BASE_URL`. A suite scaffolded before v2.20 is kept as it is. Its team can copy the template's config to load it in the editor, and add `API_BASE_URL` to `[e2e] env`.
- `references/testing/playwright-config.md` stays as adapted from the Test Architect knowledge base (`references/testing/NOTICE.md`). `references/test-design.md` says its fail-fast environment map doesn't apply to the suite's config.
- The helper's unit tests read the template files. They don't run Playwright, which needs Node.js. Listing the tests is the agent's check at init, and was checked by hand for this release.

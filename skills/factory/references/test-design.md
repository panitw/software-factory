# Test design: what to test, at which level, how hard

Design reads this when it writes `## Test levels` in `solution.md`. Build reads it when it writes the tests.
The level and priority rules are adapted from the Test Architect knowledge base (MIT, see `testing/NOTICE.md`).

## Where each test lives

| Level | What it proves | Where it lives | Run by |
|---|---|---|---|
| **Unit** | Logic inside one deployable, with no boundary crossed: a rule, a calculation, a validation, a state change, error handling inside a component | The App repo, next to the code (`tests` globs in `factory.toml`) | the repo's `test` gate |
| **API** | One service's HTTP behaviour as a caller sees it: status codes, response bodies, errors, auth, persistence through the API | The workspace, `tests/api/` | `[e2e] api` |
| **UI** | A user journey through the running Apps in a browser, or a flow that crosses two or more deployables | The workspace, `tests/ui/` | `[e2e] ui` |

The workspace's `tests/` is the **End-to-End Suite**. It runs against the Apps as built, once every repo gate passes.

## Picking the level of each Edge-Case Matrix row

Take the lowest level that proves the row. Answer these in order and stop at the first yes:

1. **Is the outcome decided inside one deployable, without crossing a boundary?** Then pick **Unit**.
2. **Does the outcome show at one service's HTTP interface?** Then pick **API**. This covers a status, a body, an error, or data saved and read back through the API.
3. **Does it need a browser, or two or more deployables working together?** Then pick **UI**.

**Duplicate coverage guard.** Before you pick a higher level, check whether a lower level already proves the row. A UI
test that only checks what an API test already checks costs minutes per run and fails for reasons unrelated to the
row. Test each thing once, at the lowest level that proves it. Use a higher level only for what that level adds:
the journey, the wiring, the rendering.

Anti-patterns:

- Checking an API rule through the UI: fill a form, then look for a toast.
- Skipping API tests because the UI tests "cover it": a UI test follows one happy path, while API tests cover the edge cases.
- Unit-testing framework or library behaviour.

## Priority

| Priority | When | What it needs |
|---|---|---|
| **P0** | A failure has critical business, security, data-integrity or compliance impact, and there is no safe workaround. Examples: money moves, authentication or authorisation, data created or deleted, a regulatory rule, a Bug that already reached users | Happy and unhappy paths. Also proven from outside, at **API or UI** level, even when a unit test covers the logic. The factory refuses a P0 row with only a Unit level |
| **P1** | A core journey, a frequently used feature, complex logic, or an integration between systems | The main paths and the key error cases |
| **P2** | A secondary feature: admin, reports, configuration | The happy path and basic errors |
| **P3** | Rarely used, cosmetic, or experimental | A smoke test, or manual checking |

Decide in this order:

1. **Business impact:** what happens if it fails?
2. **Probability:** how likely is a failure?
3. **Detectability:** would anyone notice?
4. **Recoverability:** can it be fixed quickly?

Raise the priority for a security risk, a compliance rule, a customer-reported issue, or many system dependencies.
Lower it for a change behind a feature flag, a gradual rollout, strong monitoring, an easy rollback, or a
well-isolated component.

## The `## Test levels` table

One row per Edge-Case Matrix row:

```markdown
## Test levels

| EC | Level | Priority | Why |
|---|---|---|---|
| EC-1 | Unit | P1 | the retry count is decided in RetryPolicy, no boundary crossed |
| EC-2 | API | P0 | money moves: the 409 on a second charge shows at POST /payments |
| EC-3 | UI | P1 | the journey from the basket to the receipt crosses web and pay-api |
```

The helper checks the table when `factory.toml` has `[e2e]`:

- Every row's Level is Unit, API or UI, and its Priority is P0–P3.
- Every API or UI row has a configured `[e2e]` command and a Development Task on `workspace` that changes files under
  `tests/api/` or `tests/ui/`.
- `coverage.json` names a workspace test under `tests/api/` for each API row, and under `tests/ui/` for each UI row.

## Frameworks

- **API and UI tests:** Playwright (`@playwright/test`), in TypeScript. The project is in `tests/`:
  `tests/package.json`, `tests/playwright.config.ts`, `tests/api/`, `tests/ui/`. API tests use Playwright's `request`
  fixture. UI tests use `page`.
- **Unit tests:** the App's own language framework and the repo's existing conventions (Go `testing`, JUnit, pytest,
  Vitest or Jest).
- An existing suite keeps its framework. Follow what `tests/` already uses.

## Writing the tests

Read the fragments in `testing/` for the patterns:

- `testing/test-quality.md`: the definition of done. Deterministic, isolated, explicit assertions, no hard waits,
  self-cleaning. The factory runs the tests an Intent changed twice on the same running Apps (v2.28, ADR-0029), so a
  test must pass again with the data its first run left.
- `testing/data-factories.md`: set up data through the API with factories, never through shared fixtures.
- `testing/fixture-architecture.md`: Playwright fixtures for setup and teardown.
- `testing/selector-resilience.md`: pick UI elements by role and test id, never by CSS paths.
- `testing/network-first.md`: wait on the network response, never on time.
- `testing/api-testing-patterns.md`: API tests without a browser. Its examples use one helper library, but the factory's
  default is plain `@playwright/test`.
- `testing/playwright-config.md`: timeouts, reporters and artifacts. The suite's own config is
  `templates/e2e/playwright.config.ts`, which `/factory init` copies: keep it loading with no environment, and don't
  add the fragment's fail-fast environment map. The editor's Playwright extension loads the config without `[e2e] env`.

A test finds the running Apps through its project's `baseURL`: `API_BASE_URL` for `api`, `BASE_URL` for `ui`, set in
`[e2e] env`. Use relative paths, such as `request.get("/payments/1")`. Never hard-code hosts, and never write a
credential in a test or in `[e2e] env`: the gate refuses an env value that matches a secret pattern.

A suite with a config of its own, or one copied before v2.28, still runs twice: the whole level, not only the changed
files. To narrow the second run, have it read `FACTORY_SUITE_FILES` (a JSON list of paths such as
`tests/api/retry.spec.ts`), and turn retries off when `FACTORY_NO_RETRIES` is set, as `templates/e2e/playwright.config.ts`
does.

## Recording for the Proof (v2.24)

After the Quality Gate, `factoryctl proof run` runs the Intent's API and UI tests once more with recording on, so that
the PO and QA can see each acceptance criterion hold. A test written like this records by itself:

- **Import `test` and `expect` from `tests/support/proof.ts`,** not from `@playwright/test`. An API test then records
  each request and response it makes with `request`, without headers.
- **In a UI test, call `await proofShot(page, "<what shows>")`** where the row's Then shows on the page, after the
  assertion that waits for it. The video and a last screenshot are recorded without it, but the last page is often not
  the one that matters. When both are the same picture, only `proofShot`'s is kept.
- **Give the test the title `coverage.json` names.** That is how a recording finds its `EC-n`.
- **Use test data only.** A picture can't be checked for secrets or personal data.

Outside a Proof run all of this does nothing.

A suite with no `tests/support/proof.ts` (another framework, such as Bruno, or one set up before v2.24) is kept as it
is, and the agent captures its Proof. It can record too, by doing what the scaffold's reporter does when
`FACTORY_PROOF_DIR` is set: run the tests `FACTORY_PROOF_TESTS` lists (a JSON file of `ec`, `file`, `test`, `level`),
and write each one's files to `$FACTORY_PROOF_DIR/<EC-n>/` (`EC-1_EC-2` for a test of two rows), with an empty file
`FAILED` there when it fails. `[e2e]` commands have no shell, so a tool such as `bru run` needs a small script under
`tests/` for this.

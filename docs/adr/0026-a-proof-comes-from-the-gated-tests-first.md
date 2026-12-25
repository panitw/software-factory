---
status: accepted
amends: 0011
---

# A Proof comes from the gated tests first, and its files stay out of git

The Review Pack told the PO that an acceptance criterion was met by naming Edge-Case Matrix rows, tests and a gate round. That is true, but the PO, BA and QA can't see it. From v2.24, once the Quality Gate has passed, accept makes a **Proof** for each `AC-n`: a video, a screenshot, the requests and responses.

- **The gated tests are recorded first.** `factoryctl proof run` runs the Intent's own API and UI tests once more, with the commands in `factory.toml` `[e2e]`, and tells the suite through two environment variables to record. What people see is then what the gate checked.
- **The agent captures what no test recorded, and it says so.** An `AC-n` with only unit tests, or one in a suite that doesn't record, is captured by the agent with whatever browser or HTTP tool it has, on Apps the helper starts. Such a Proof is labelled as captured by the agent and not a test, everywhere it is shown.
- **The helper decides what is missing, not the agent.** Every `AC-n` ends with one of four results: `test`, `agent`, `failed`, or `none` with a reason. The Intent can't enter Output Review before that. Whether a picture really shows the criterion is for the people at Output Review.
- **No new lifecycle state.** Proof Generation happens in `gate-passed`. A Proof that fails goes to the DEV, who rejects, as for any other problem found at Output Review.
- **The files stay out of git.** They go in the trail's `proofs/` folder, which `.gitignore` leaves out, as ADR-0011 does for attachments. `proofs.json` is committed, with each file's SHA-256 and a fingerprint of the code it shows.
- **Attaching to Jira needs the DEV's yes,** each time, because it happens before the DEV has accepted.

## Considered Options

- **The agent drives the App for every criterion.** It works for any App, with no change to a suite. Rejected as the first choice because what the agent shows and what the gate tested could differ, and it can't be repeated. It is the fallback.
- **New scripts written for the Proof, such as a Bruno collection beside the Playwright tests.** Rejected because two scripts for one row drift apart. A team whose API suite is Bruno already keeps it as its `[e2e] api`.
- **Record in the Quality Gate itself.** One run fewer, but every Repair Round would pay for video, of the whole suite.
- **A `proof-ready` state, or `gate-passed → building` when a Proof fails.** Both change the lifecycle, a major version, and neither gives a person a decision they don't have now.
- **Commit the files.** Rejected for ADR-0011's reasons: each version of a video would stay in the history for good.
- **Record on SIT.** Not done in v2.24. Before the merge the code isn't on SIT. Afterwards it needs credentials, tests that are safe on shared data, and someone to say when the deployment is done.

## Consequences

- The Intent's API and UI tests run once more after the gate, and a second time when one fails. A test that failed first and then passed is named in the Review Pack.
- Tests need a place to record from. The Playwright scaffold brings it (`tests/support/`), and build calls `proofShot` where a UI row's Then shows. A suite set up before v2.24 is kept as it is, and the agent captures for it.
- Images and videos can't be checked for secrets. Text is cleaned of credential headers and secret patterns, and a Playwright trace, which can't be, never leaves the DEV's machine. The agent captures with test data only.
- Another DEV who continues the Intent has `proofs.json` but not the files. Before Output Review the guard then says which are gone.
- An upload runs a command the Atlassian MCP returns, which works once and expires within minutes, so it needs an agent with a shell and goes one file at a time. Without one, the DEV attaches the files.

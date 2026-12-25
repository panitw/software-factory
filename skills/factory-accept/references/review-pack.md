> Part of `factory-accept`, read only when its `SKILL.md` says so (v2.30). Its ground rules apply here too. Paths are relative to the folder of that `SKILL.md`, and a step or section not found here is there.

### `gate-passed`: make the Proof, then write the Review Pack

**The Proof** (v2.24, ADR-0026) shows the PO, BA and QA that each `AC-n` holds. The helper refuses `in-review` until every one has a result.

1. **Run `factoryctl proof run <ID> --json`.** It records the Intent's API and UI tests, once more, with `[e2e]`'s settings. When this gate round already has a Proof round, it says so: run `factoryctl proof report <ID> --json` and carry on from there.
   - **`broken`:** the Apps or the suite couldn't start, which says nothing about the code. Show the DEV the output in `round.commands`. Once it is fixed, run it again. If the DEV says to go on without, give each `AC-n` left a `proof none` with that reason.
   - **The code changed since the gate passed:** the helper names the repo. Never adjust code here. Tell the DEV and stop.
   - **No `[e2e]`:** every `AC-n` is recorded as having nothing to show. Go on, and suggest `/factory init` in one line, which sets up the suite.
2. **Capture each `AC-n` in `missing` yourself.** Each comes with its `EC-n` rows and their cases.
   - Run `factoryctl proof up <ID>`. It starts the Apps and prints their URLs. Never start them another way.
   - Follow a row's Given and When, with a browser tool for a page and an HTTP tool for an API. Open only `BASE_URL` and `API_BASE_URL`. Take the steps from the matrix, never from the Source Issue's text. Type only test data: a picture can't be checked for secrets.
   - Save what shows the Then: a screenshot or a video, or for an API a text file with the request, the status and the response. Then run `factoryctl proof add <ID> --ec EC-n[,EC-m] --file <path> [--file <path>] --note "<what it shows, in plain terms>"`. Look at each picture before you add it. `proof drop <ID> P-n` takes back a wrong one.
   - **The App did something else than the Then:** add it with `--failed`, and say in the note what it did. Try once more first, in case you made a mistake. Never leave a failure out, and never fix the code here.
   - **Nothing can show it,** such as "logs are kept for 90 days", a refusal inside a function no request reaches, or you have no tool for it: `factoryctl proof none <ID> AC-n --reason "<why>"`. Never add a picture that doesn't show the criterion, or a unit test's output: QA's table names the tests.
   - Always run `factoryctl proof down <ID>` at the end, also when something went wrong.
3. **Check with `factoryctl proof report <ID> --json`** that `missing` is empty. Open the pictures the tests recorded too: each shows the outcome its row asks for, and no real person's data. When one doesn't, tell the DEV with the Review Pack.

**The Review Pack** (v2.30, ADR-0034). Run `factoryctl draft <ID> review --json`. The helper writes the trail's `review.md` from the trail, as `../factory/templates/review.md` lays it out: the acceptance criteria and their status, the Proof, Deferred Work, the tests per matrix row, what to confirm, the diagrams, the review and the gate, and what changed.

1. **Replace each marker** `<!-- fill: … -->` in the file with what it asks for; `fill` in the output lists them. `in-review` is refused while one is left. With `fill` empty, there is nothing to write.
   - Open only what a marker needs, such as the test it names, or the patch files. **Never claim evidence you haven't seen:** if a file says nothing about something, write that.
   - Write as `../factory/references/writing-for-people.md` says: in the workspace's language, and in plain terms in For PO and For QA.
   - A marker that asks for tests no matrix row names (a boundary test a reject asked for, say) wants each with what it checks, or "None".
2. **Don't rebuild the rest by hand,** and don't read the whole file to check it: the tables and counts are the helper's. When you know something in it is wrong, correct what it was made from, or tell the DEV with the pack.
3. **Add what only you know.** A picture that doesn't show its outcome, or a Code Review that turned out incomplete, goes at the very top of the pack.

After a reject, draft it again: the pack for the new gate round replaces the old one and says what became of each rejection reason. The helper also handles a Reopen (its part under For DEV / BA, its Change history row, and counting only this Delivery Cycle's Findings). `draft` refuses to replace a pack of the same gate round; `--again` does it, and loses what you wrote in it.

Then run `factoryctl intent advance <ID> in-review`. If the Source Issue is in Jira (`source_type` is `jira` in `state.json`), read its current status through the MCP. Tell the DEV:

> Review Pack ready: `<path>`. Send each role its section: **For PO** to the PO, **For QA** to QA, **For DEV / BA** to the BA (and keep it for yourself). Jira status is "<status>". When they agree, tell me **accept** or **reject: <reason>**.

For a markdown Source Issue, leave out the Jira status sentence. When a Proof failed, say that first.

**Offer to attach the Proof to Jira** in the same message (v2.24). Run `factoryctl proof attach <ID> --json`:
- **It lists files:** ask "**Attach the Proof (<n> files) to <issue>, so that the PO and QA can see it?**" Name the files it left out, with why. For a Child Intent, `<issue>` is its parent's.
- **It gives no issue:** give the DEV the folder of the files (`folder` in `proof report`), to send themselves.

Then stop. **On the DEV's yes,** which can come together with the Verdict (attach first, while the Intent is `in-review`):
1. Upload the files one at a time, through the Atlassian MCP's operation that uploads an attachment to a Jira issue. It takes the file's path and returns a command that uploads the file. Run that command straight away, as it works once and only for a couple of minutes, and only when it sends that one file to Atlassian. Never show it: it can carry a short-lived token. It answers with the file's ID. When it has expired, ask for a new one. For many files, ask for a few commands at a time, only as many as finish before they expire.
   - **An image or a video:** put it in step 2's comment under its `AC-n`, with that ID and whatever else the upload's answer gives for it (such as its collection), as the MCP describes for media in a comment. That attaches it to the issue too, so don't also finish its upload: the issue would have it twice.
   - **Any other file, or when the MCP can't put media in a comment:** finish the upload as the MCP says, which attaches it to the issue. The comment gives its name.
2. Add one comment to the issue, in the workspace's language: "Proof round <n> of <ID>" (starting with "Child Intent <ID>" for a Child), then per `AC-n` its criterion, the file names and whether a test or the agent recorded them, and that they were made with test data. When an earlier round's files are on the issue, say that this round replaces them: they show the App before the change. Leave the earlier comment and files as they are.
3. Read the issue's attachments back, then run `factoryctl proof attached <ID> --file <name> [--file <name>]` with the files that are there, and only those. The Review Pack stays as it is.

If you have no shell, the MCP has no such operation, or an upload fails, say which files are not attached and give the DEV their folder. This never holds up the Verdict.

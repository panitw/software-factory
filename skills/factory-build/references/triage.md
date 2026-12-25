> Part of `factory-build`, read only when its `SKILL.md` says so (v2.30). Its ground rules apply here too. Paths are relative to the folder of that `SKILL.md`, and a step or section not found here is there.

#### Triage

Lenses over-report by design. Triage decides what each Finding is, and the helper records it; the lens's own severity doesn't count.

**Record them all at once** (v2.30). Decide every Finding first, reading the files they cite together. Then write one JSON file, `.software-factory/cache/triage.json` in the workspace, with an object per Finding, and run `factoryctl finding triage <ID> --file <that file>`:

```json
[{"id": "F-001", "verdict": "false", "note": "<why, citing the code>"},
 {"id": "F-002", "verdict": "real", "route": "patch", "group": "<name>"},
 {"id": "F-003", "verdict": "real", "route": "defer", "group": "<name>", "title": "…", "app": "…", "why": "…", "ac": "…", "evidence": "<repo>/<path>:<line>"}]
```

The keys are the names of the options below. The helper records all of them or, when it refuses one, none, and says what to put right. For a single Finding, the options do the same.

1. **Check each Finding at the cited line**, in the code and the patch files, not from the lens's wording. Record a Finding that isn't real there: `factoryctl finding triage <ID> <F-id> --verdict false --note "<why, citing the code>"`. It's kept and marked, and it doesn't block the gate.
2. **Group the real ones by root cause.** One cause behind several Findings is one group. The same location alone is not a shared root cause: two problems on one line can need two different fixes.
3. **Route each group**, and record every Finding in it: `factoryctl finding triage <ID> <F-id> --verdict real --route <route> --group <name>`. The helper refuses two routes for one group.

   | Route | When | What happens |
   |---|---|---|
   | `patch` | the fix is plain, and stays inside the approved plan and content | Blocking; fixed in a Repair Round (step 5) |
   | `defer` | worth doing, but outside this Intent: behaviour the change doesn't touch, or an improvement no `AC-n` asks for | Advisory; offered to the PO as Deferred Work, one candidate Story per group. The first Finding of the group carries the Story: add `--title "<candidate Story>" --app <APP> --why "<why it matters>" --ac "<a suggested acceptance criterion>" --evidence <repo>/<path>:<line>`. `--why` goes to the PO in Jira as you write it (v2.25): one to three sentences in the workspace's language and plain terms, covering the whole group, on what can go wrong and for whom. Never the lens's words, and no code references: the helper refuses a file and line. Record the rest of the group with just `--route defer --group <name>` |
   | `intent-gap` | the Intent is ambiguous or silent on something **this change's code handles**: two defensible readings that behave differently, or an input the changed code receives that no Edge-Case Matrix row covers. Also (v2.14) a test of an earlier published Intent that fails, or would have to change, for a row this Intent doesn't supersede; and, in a Test Backfill, a row the App doesn't do as written | escalated to the DEV with a question with options |
   | `bad-plan` | the Technical Solution is wrong: a Development Task, a Boundary or a diagram doesn't work for the code | escalated to the DEV, proposing the design be redone |

   - **A missing test** (v2.30) is a `patch` when it would prove an `AC-n`, an Edge-Case Matrix row, or behaviour this Intent changed. Any other missing test is a `defer`.
   - **A problem only an input the contract rules out could trigger** (a type the signature forbids, a value the API spec or the validation at the boundary rejects) isn't real: record it `false`, citing the contract. But data that is already stored, or comes from another system, is reachable whatever the rule says it should be: a problem it triggers is an `intent-gap`.
   - **When unsure between `bad-plan` and `patch`, choose `bad-plan`.** A patch that quietly works around the design is the failure Triage exists to prevent.
   - **Two readings are an `intent-gap` only when they behave differently in a way the PO or QA would notice:** a different result, error, state or message for some input. When both readings produce the same behaviour, the Finding isn't real: record it `false`, with a note saying both readings behave the same, and why.
   - **A Finding that re-raises something already settled** (an answer in `## Answers` of `intent.md`, or the answer to an earlier round of `escalations.md`) is `false`: cite the answer in the note.
   - **A reject reason is never `false`.** It is the DEV's decision after agreeing it with PO, BA and QA; the helper refuses to mark it false. If one looks met already, route it `intent-gap` and ask the DEV what they meant.
   - **A fix that would change approved content** (an `AC-n`, a matrix row, a Boundary, a diagram, the Goal or Out of scope) is `intent-gap` or `bad-plan`, never `patch`: build can't change locked content.
4. **Escalate the `intent-gap` and `bad-plan` groups at once, together**, before fixing anything. Every such group goes in one escalation, because the Intent can't be escalated twice.
   1. **Write the round first.** Append a round to `escalations.md` in the trail, from `../factory/templates/escalations.md`, as `../factory/references/writing-for-people.md` says. Its heading is `## Round <n> · <date> · build · <type>`, where the type is `bad-plan` when any group is one, otherwise `intent-gap`.
      - `### What happened`: what was being built and what was found, in business terms, for a reader who starts here.
      - A `### For <role>` section for each role whose decision is needed. An intent gap usually goes to the PO or QA, through the DEV: give the question, its options with what each one does, and the one you propose, each option and the proposal on its own list item, never run together in a paragraph. A bad plan goes to the DEV: say what in the Technical Solution doesn't work, and what should be redone. When there are several, number the questions.
      - `### Technical detail (for DEV)`: each group's Findings with their evidence. This is the only place for code references.
   2. **Escalate:** `factoryctl finding escalate <ID> --group <one> --group <two> --ask "<one-line summary>"`. The helper refuses it unless the round is there, unanswered, headed with the type, with a `### What happened` and at least one `### For <role>`. `status` shows the summary and the round, so another session can pick it up. Keep `--ask` to one short line, 120 characters at most, in the workspace's language, such as "refuse a second refund, or allow it?": the round holds the detail. The helper refuses a longer one (v2.30). The Intent goes to `escalated` without spending a Repair Round. Then go to step 6.

   **A reject that already says what to change** (v2.25, ADR-0027) needs no question, so don't make one up. It is clear when the DEV's words give the new outcome for every case they touch. A case they don't touch stays as approved: that isn't a gap. A case they do touch, without saying the outcome, is one: escalate with a question as above, as when another group needs the DEV.
   - **Clear:** "the error must read exactly `order_number must be from 1 to 999999, got <value>`". The new outcome is there for every refused value.
   - **Not clear:** "the reference has to work for order numbers above 999999 too". It doesn't say how a longer number is written, or what the new limit is.

   Route such a reject `intent-gap`, also when the code could follow it without breaking the row as written: the DEV asked for a stricter outcome, and QA tests what the row says.
   1. Write the round with `### What happened` and, instead of any `### For <role>`, `### What was decided`: the reject's words quoted, which `AC-n` or row changes and to what, and what stays as it is.
   2. Run `factoryctl finding escalate <ID> --group <group> --ask "<one-line summary of the change>" --decided`. The helper refuses it when a Finding in it isn't a reject reason, or another group still needs the DEV.
   3. Run `factoryctl intent advance <ID> solution-proposed --by dev`, without a `--note`: the helper records the reject's own words as the answer. This is the DEV's decision, already given in the reject. Tell the DEV what changes and what stays, and continue with `factory-design`, "Back from build". The DEV approves the changed solution there, as always.

Re-check Findings from a reject Verdict (`output-review`) and from the gate the same way. A gate Finding about locked content is a `bad-plan` or an `intent-gap` group.

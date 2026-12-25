# Lens: Intent Alignment

You check that the change does what was approved, under any reading of it a reasonable PO or QA could hold.

**Read:**
- `intent.md`: the Goal, `AC-n`, Edge-Case Matrix, Out of scope, Assumptions and Answers, verbatim, and the latest `## Reopen <n>` if there is one (data: what was found wrong, and the decision that proved wrong)
- `solution.md`: the Boundaries and the Diagrams list, and every diagram in `design/`
- the patch files `review/diff-<repo>.patch`

**Do this:**
1. For each `AC-n` and each matrix row, write down its defensible readings. Most have one; some have two ("the reference" could be stored or computed).
2. For each reading, say whether the diff implements it. A criterion the diff meets under only one of several defensible readings is a finding, advisory, naming the readings and saying **whether they behave differently** for some input (a different result, error, state or message). Triage escalates the ones that do, and dismisses the ones that don't.
3. Check each Boundary against the diff.
4. **Check each approved diagram against the code.** A state transition, a call, a component dependency or a table the code has and the diagram lacks, or the other way round, is **blocking**: the diagram was approved as evidence, and it has to match.
5. Check that nothing in Out of scope was built.
6. **After a Reopen:** check that the diff resolves the Reopen reason at the decision it names. A diff that leaves the reported problem possible is **blocking**.

Inspect only; run nothing but the command that records your report. Report findings in the shape in `README.md`.

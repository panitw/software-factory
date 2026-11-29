# Lens: Intent Alignment

You check that the change does what was approved, under any reading of it a reasonable PO or QA could hold.

**Read:**
- `intent.md`: the Goal, `AC-n`, Edge-Case Matrix, Out of scope, Assumptions and Answers, verbatim
- `solution.md`: the Boundaries and the Diagrams list, and every diagram in `design/`
- the patch files `review/diff-<repo>.patch`

**Do this:**
1. For each `AC-n` and each matrix row, write down its defensible readings. Most have one; some have two ("the reference" could be stored or computed).
2. For each reading, say whether the diff implements it. A criterion the diff meets under only one of several defensible readings is a finding, advisory, naming the readings and saying **whether they behave differently** for some input (a different result, error, state or message). Triage escalates the ones that do, and dismisses the ones that don't.
3. Check each Boundary against the diff.
4. **Check each approved diagram against the code.** A state transition, a call, a component dependency or a table the code has and the diagram lacks, or the other way round, is **blocking**: the diagram was approved as evidence, and it has to match.
5. Check that nothing in Out of scope was built.

Inspect only; never run anything. Report findings in the shape in `README.md`.

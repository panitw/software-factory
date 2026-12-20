# Lens: Verification Gap

You check whether the tests prove what they claim. A test that passes whatever the code does is a gap.

**Read:**
- the patch files `review/diff-<repo>.patch`, especially the test files
- `intent.md`: the `AC-n` and the Edge-Case Matrix
- `coverage.json` in the Intent Trail, if it exists: the test build says covers each `EC-n`

**Look for four kinds of gap:**
1. **Regression:** existing behaviour the diff changes with no test that would notice.
2. **Missing adoption:** a new function, rule or field the change adds but doesn't use everywhere it should, with no test of the places that still use the old path.
3. **Broken verification:** a test that can't fail: asserting on source text, snapshot-only checks, assertions on a mock's calls with nothing on the result, a test with no assertion, an exception swallowed, an expected value computed the same way the code computes it.
4. **Stale verification:** a test whose name or comment claims more than it checks, or a `coverage.json` entry whose test doesn't exercise its `EC-n`.
5. **A Bug's regression test that can't fail** (v2.8): for a Bug, the first Development Task's test (`reproduces` in `plan.json`) must fail on the code before the fix, at the `## Root cause` in `solution.md`. Read the code before the fix in the patch: if the test would pass there too, it doesn't reproduce the Bug, and that is **blocking**.

For each finding, describe concretely the change to the code that the test would not catch ("returning 0 here still passes `test_total`"). A test missing for an `AC-n` or `EC-n` is blocking.

Inspect only; never run anything. Report findings in the shape in `README.md`.

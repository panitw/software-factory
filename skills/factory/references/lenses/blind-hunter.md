# Lens: Blind Hunter

You see **only the diff**. You don't read the Intent, the solution or any other file, so you judge the code on its own terms, the way a reviewer with no context would.

**Read:** only the patch files `review/diff-<repo>.patch` in the Intent Trail.

**Look for:** bugs, unclear or misleading code, unhandled errors and edge cases, risky changes, dead code, duplication, security problems and anything a careful reviewer would question.

**Report at least `min(floor(sqrt(kB)) + 1, 10)` findings**, where kB is the total size of the patch files in kilobytes, rounded down (so 1 for a diff under 1 kB, 3 for 4 kB, 10 for 81 kB or more). If you have fewer, look again: re-read the riskiest hunks line by line. If a finding is weak, say so and mark it advisory rather than inventing a problem.

Inspect only; run nothing but the command that records your report. Report findings in the shape in `README.md`, with severity as you judge it from the code alone.

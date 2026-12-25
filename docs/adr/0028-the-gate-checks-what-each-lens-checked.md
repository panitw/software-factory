---
status: accepted
---

# The gate checks what each Review Lens says it checked

`review depth` decided which Review Lenses run, but nothing recorded that they ran, or whether a lens read the whole diff. A lens that was never started, or that stopped halfway through a large diff, looked the same as one that found nothing.

From v2.27 every lens ends its report with the changed files it checked and those it skipped, each skip with a reason. `review checked` compares that with the diff's own file list, and the Quality Gate's `review` check fails while a lens of the depth has no recorded report or left a changed file out. The same holds for the quick lens on each fix diff.

- **It applies in every workspace.** The helper adds `review` to `required_checks` itself, as it does `e2e`, so no enterprise Gate Rules file has to change first.
- **It isn't retroactive.** A review whose depth was decided before v2.27 passes as it is; the next `review depth` starts the check.
- **The review has to be of this build pass.** One from before a reject, or before the solution was approved again, doesn't count.

## Considered Options

- **Trust the agent that runs build to notice.** That was the state before: completeness was left to AI judgement.
- **New lens prompts from BMAD 7.3 as well.** Measured on one past Intent, three runs a side, against criteria agreed beforehand. The share of false Findings fell from 31% to 19%, but the new prompts found fewer real problems per run (6.0 against 8.3, or 7.0 when a bug and its missing test count as one) and used 44% more tokens. It met none of the three criteria on that Intent, so the lens prompts stay as they were. One Intent, judged by an AI, doesn't show how they would do on others.
- **Have the helper detect code changed after the last review.** A rebase changes code nobody needs to review again, so this would fail builds that are fine.

## Consequences

- The list is the lens's own word. It shows that no file was forgotten, not that a file was read well.
- A gate run before the reports are recorded fails and costs a Repair Round.
- Code changed after the last recorded review, without a fix diff, still passes this check; build's instructions ask for that diff.

---
status: accepted
---

# A Child Intent must be worth its own loop

Every **Child Intent** runs the whole loop: intake, design with its Technical Review, build with Code Review and the Quality Gate, accept with a Review Pack and a PR per repo, and Publish. The cost is about the same whatever the child's size. In one team's workspace, 15 children each left 15 to 19 trail files, and one wrote about 45,000 characters of documents to change 84 lines of YAML. That happened because `multiple-outcomes` split off every outcome that could ship on its own, however small.

So a child must now be big enough to be worth its own loop: about 3 estimated Development Tasks or more, the pair of `too-large`'s about ten. Two cases pass below it: the child that builds the parent's new integration or data store, and a child that has to release apart for a reason the DEV gives. `multiple-outcomes` fires only when at least two outcomes reach the minimum. A smaller outcome is never split out: scope puts it into a child from the start, so a child may hold several outcomes. The helper checks each child's estimated Tasks and Min size when the breakdown is approved, and each child's Delivery Record compares the estimate with what was delivered.

## Considered Options

- **Show each child's size in the breakdown, and let the DEV merge.** Rejected because the DEV would still judge every child one at a time, with nothing to judge against. The feedback asked for a rule.
- **Make the loop lighter for small children** (fewer trail files, or a shared Publish, as the same feedback proposes for Confluence). That lowers the cost of each child but not the number of children, PRs and reviews. It can still come later, alongside this decision.
- **Count changed lines as well, passing at about 150.** Rejected as a deciding measure: a line count is noise before design, and it would wrongly let through a large generated change, or hold back a short change that still needs careful review. Lines are shown, and recorded at Publish.
- **A minimum size in `factory.toml`.** Rejected for now: the estimate is rough, and a setting suggests a precision it doesn't have. The minimum is the helper's constant, tuned in a factory release from the sizes the Delivery Records show.

## Consequences

- The glossary's Child Intent is no longer "one shippable outcome". It ships on its own and is worth its own loop. Scope says under "Why this split" which small outcomes a child also carries.
- The helper relies on the AI's estimate. It checks that the estimate and its reason are there and agree with the rules that fired, not that the estimate is right. A child that design finds smaller stays as approved, because a breakdown can't change after approval.
- A breakdown proposed before v2.17 and not yet approved is refused until it gains `Tasks` and `Min size`. Children already created are unchanged, and their records show no estimate.

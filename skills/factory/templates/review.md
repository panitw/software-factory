# Review Pack: {{ID}} {{title}}

Source Issue: {{source}} · Branch: `{{branch}}` · Prepared: {{date}}

## Acceptance criteria

| AC | Criterion | Evidence (tests, gate checks) | Delivered in |
|---|---|---|---|
| AC-1 | … | `test_…` passes (gates/round-NN.json) | `<repo>@<sha>` DT-1 |

## Quality Gate

Gate round {{n}} passed · failed gate rounds since the last Review Pack (or since the start): {{repair_rounds}} · Output Review rejections so far: {{rejections}}.
Checks: repo-gates, scope, secrets, dependencies, findings.

## Changes since the last review

(only after a reject) F-00n "<reason>" → <what changed, commit>

## Assumptions to confirm

- … (from intent.md; reviewers confirm or reject)

## Advisory Findings

- F-00n … (not blocking)

## What changed

| Repo | Files | Summary |
|---|---|---|
| `<repo>` | n | … |

## Try it locally

```
git -C ../<repo> switch {{branch}}
<commands>
```

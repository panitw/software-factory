---
status: accepted
---

# The helper records a lens's report and its Findings from a file

In v2.29 a lens gave its report to `review checked` on standard input, so the report's text was part of a shell command, and build then typed every finding again into `finding add --text`. Some agent products match rules against a command's text. A report that quoted `git push` ended a run driven by another program, though nothing would have been pushed. Copying each finding by hand also cost a model call apiece and could change its words.

From v2.30, `review depth` and `diff --since-review` give each lens a file of its own under `.software-factory/cache/reports/`. The lens writes its report there and runs `review checked <ID> --lens <lens>`, which keeps the report, compares its lists with the diff, and records every finding in it as a Finding. Triage of several Findings goes in one JSON file (`finding triage --file`), all of them or none.

- **The file is removed once it is recorded,** and before a new review starts, so a lens that is stopped can't hand over an earlier lens's report.
- **`--report -` stays,** for an agent that can't write files.
- **A separate import command was left out:** a step someone can forget would need a check of its own.

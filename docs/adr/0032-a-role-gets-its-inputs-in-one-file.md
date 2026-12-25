---
status: accepted
---

# A role with no prior context gets its inputs in one file

The implementer, the fixer, the Technical Reviewer and each Review Lens start with no prior context and open the same handful of files, often one per model call. Every call sends the whole context again, so the number of calls is a large part of what an Intent costs.

From v2.30, `factoryctl inputs <ID> <role>` copies what the role reads into one file under `.software-factory/cache/inputs/`, and `review depth` makes one per lens. The role opens that file once.

- **The trail stays the source.** The copy is outside git and is made again each time. A file over 60 KB is named, not copied, and a Tech Gov skill is named for the role to invoke.
- **What a lens must not see is not in its file.** The Blind Hunter gets no Intent, and the Edge Case Hunter's matrix comes after the diff, marked to be read once the code is traced.
- **Printing the inputs was left out:** agent products cut long command output, each at its own length.

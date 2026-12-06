---
status: accepted
amends: 0006
---

# Source attachments stay out of the workspace's git

ADR-0006 commits each Intent Trail to the Factory Workspace. The files a Source Issue relies on, such as a BRS, a master sheet or a to-be design, are the exception. They go in the trail's `attachments/` folder, which the workspace's `.gitignore` leaves out. Intake records each file's name, size and SHA-256 in `source.md`, and quotes there every fact it takes from them, citing the file and sheet or page. Later stages and other DEVs work from `source.md`, so they never need the files themselves.

## Considered Options

- **Commit the attachments with the trail.** Every DEV would have the same files. But they are often binary (`.xlsx`, `.docx`, `.pdf`), so each version stays in the workspace's history for good. They may also be confidential, and the workspace is shared more widely than the documents' own home (Jira, a document store). Once committed, a file can't be taken back out of the history without rewriting it.

## Consequences

- A DEV who continues another DEV's Intent has `source.md`, but not the files it came from. If they need a file, they get it from where it lives, and the hash in `source.md` shows whether it is the same version.
- `workspace init` adds `.software-factory/intents/*/attachments/` to `.gitignore`, and `preflight` warns until the line is there.

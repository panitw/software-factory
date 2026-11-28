---
status: accepted
---

# Pre-development lives in Prologue; this repo covers only the Development Loop

The factory workflow begins with Pre-development (Brainstorming → BRS → Solution & Architecture → UX/UI → Stories → Publish). Prologue, a separate desktop app for BU and BA users, already implements Brainstorming, the BRS and Epic & Story creation and publishing. This repo therefore implements only the Development Loop. The missing Pre-development stages are built as Prologue Activities in the Prologue repo: Solution & Architecture Design, UX/UI Design, and QA review during Story creation. The contract between the two is Prologue's Story format: front matter plus the Background, Expected outcome, Business logic and Acceptance criteria sections. It arrives either as the .md file or as a Jira issue. BRS sign-off stays offline, and the factory does not enforce it.

## Considered Options

- **Build Pre-development as Claude Code Stage Skills here.** This was rejected because BU and BA users don't work in a terminal. Prologue already serves them, and its workspace is local to each user.

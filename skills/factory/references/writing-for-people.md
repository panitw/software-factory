# Writing for people

Some trail files are read by people outside the code: the PO, a BA, QA, or a DEV who wasn't there. They are:

- `questions.md` (intake)
- `escalations.md` (design and build)
- `review.md` and `delivery.md` (Output Review and delivery)

Each reader starts from the file in front of them, often forwarded on its own. Write so that it is all they need.

**Filling a template** (v2.16.1). Text in `{{…}}` is for you: replace it with what it asks for, or delete it with its part when it says to leave the part out. Everything else is kept as written. HTML comments (`<!-- … -->`) stay. Don't leave a `{{…}}` in a file.

The Language rules below cover more than these files: the conversation with the DEV and most of the trail (v2.10). The Plain terms rules are for these files.

## Language

The workspace's language is in `factoryctl status --brief --json`, `factoryctl status <ID> --json` and `config check` as `language` (`[workspace] language` in `factory.toml`, English by default). Use it for (v2.10):

- **Everything you say to the DEV:** questions, choices, reports, stop messages and summaries of what the helper printed. The helper's own output stays in English: when you show it, say what it means in the workspace's language, and quote a command, a path or an error as it is. A DEV may ask, in the conversation, for another language; use it for that conversation only.
- **The text of these trail files:** `intent.md`, `readiness.md` (the Evidence), `questions.md`, `impact.md`, `solution.md`, `tech-review.md`, `escalations.md`, `review.md` and `delivery.md`, and the Jira comments the factory adds.

These stay in English:
- `design/` (diagrams, Field Mappings, `changes.md`, `decisions.md` and the App overview) and every JSON file (`plan.json`, `findings.json`).
- What the helper and the other stages read: headings and table headers exactly as the template has them, front matter, status words (`OK`, `GAP`, `ASSUMED`, `N/A`), the matrix's Origin values, and the labels the helper writes on SDS pages.
- Commits, branch names and pull requests, and the code, its comments and its tests: those follow the repo's own conventions.

Mostly is enough: readers know their field's English terms, so don't translate a term, a name or a quote.
- Keep names as they are: Intent IDs, `AC-n`, `EC-n`, field and table names, codes and error codes.
- Keep English terms the team uses, such as Task, contract, retry or Boundary, when a translation would be less clear.
- Quote an acceptance criterion or a Source Issue sentence as it was written, in its own language; don't translate the quote.
- Files written before v2.10 stay as they are. Write what you add or rewrite in the workspace's language, without translating the rest of the file.

## Plain terms

- **Say what happened before you ask.** Say what was being built, what was found, and why it needs a person. Use two to four sentences, in business terms.
- **Make it self-contained.** Don't rely on the reader having seen the Source Issue, an earlier round, a chat or the code. When you mention an earlier answer or decision, say what it was.
- **Quote what you cite.** When you mention an acceptance criterion, quote it: `AC-3 ("A refund can't exceed the original payment")`, not `AC-3` alone. The same goes for a matrix row or a business rule.
- **Use the business's words, not the code's.** Write "the refund screen", not `RefundController`. Write "a second refund of the same payment", not "a duplicate `refund_id` insert".
- **Keep code references in the DEV's section.** File paths, line numbers, class and method names, stack traces and gate output go only where a DEV reads: under `### Technical detail (for DEV)` in `escalations.md` (leave it out when there is none), and in the `For DEV` sections of the other files. A Deferred Work candidate keeps its one `Evidence:` line, and its why has none (v2.25).
- **Make each question answerable on its own.** Give the options, with what happens under each, then the one you propose and why, if you have one. Keep one decision to a question.
- **Lay choices out as a list, never in a paragraph.** Put the background first, in a few sentences. Then give each option its own list item, `(a) <option>: <what happens>`, and the proposal its own item, `Proposed: (a), because <why>`. A reader should see the choices at a glance. The helper warns (`!`) about a line that runs two options together.

  ```
  1. The order of the QA test requests. The approved design sends request 5 before request 6, but then request 6 gets OPS-008 instead of OPS-007.
     - (a) Change the design: send request 6 first. Design fixes DT-4, and it is reviewed and approved again.
     - (b) Keep the design, and tell QA to send request 6 first.
     - Proposed: (a), because only the order changes, and it can go with the other design change in one round.
  ```
- **Explain a term once.** The first time you use a word the reader may not know, explain it in a few words.

## Check before you hand it over

Read the file as its reader, knowing only what is in it. If a sentence makes you look something up elsewhere, rewrite it.

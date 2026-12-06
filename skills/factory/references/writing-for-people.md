# Writing for people

Some trail files are read by people outside the code: the PO, a BA, QA, or a DEV who wasn't there. They are:

- `questions.md` (intake)
- `escalations.md` (design and build)
- `review.md` and `delivery.md` (Output Review and delivery)

Each reader starts from the file in front of them, often forwarded on its own. Write so that it is all they need.

## Language

Write them in the workspace's language: `factoryctl config check` reports it as "Language of what people read" (`[workspace] language` in `factory.toml`, English by default). Mostly is enough: readers know their field's English terms, so don't translate a term, a name or a quote.

- Keep the headings in English, exactly as the template has them: the helper and the other stages read them.
- Keep names as they are: Intent IDs, `AC-n`, `EC-n`, field and table names, codes and error codes.
- Keep English terms the team uses, such as Task, contract or retry, when a translation would be less clear.
- Quote an acceptance criterion or a Source Issue sentence as it was written, in its own language; don't translate the quote.
- Every other trail file stays in English.

## Plain terms

- **Say what happened before you ask.** Say what was being built, what was found, and why it needs a person. Use two to four sentences, in business terms.
- **Make it self-contained.** Don't rely on the reader having seen the Source Issue, an earlier round, a chat or the code. When you mention an earlier answer or decision, say what it was.
- **Quote what you cite.** When you mention an acceptance criterion, quote it: `AC-3 ("A refund can't exceed the original payment")`, not `AC-3` alone. The same goes for a matrix row or a business rule.
- **Use the business's words, not the code's.** Write "the refund screen", not `RefundController`. Write "a second refund of the same payment", not "a duplicate `refund_id` insert".
- **Keep code references in the DEV's section.** File paths, line numbers, class and method names, stack traces and gate output go only where a DEV reads: under `### Technical detail (for DEV)` in `escalations.md` (leave it out when there is none), and in the `For DEV` sections of the other files. A Deferred Work candidate keeps its one `Evidence:` line.
- **Make each question answerable on its own.** Give the options, with what happens under each, then the one you propose and why, if you have one. Keep one decision to a question.
- **Lay choices out as a list, never in a paragraph.** Put the background first, in a few sentences. Then give each option its own list item, `(a) <option>: <what happens>`, and the proposal its own item, `Proposed: (a), because <why>`. A reader should see the choices at a glance. The helper warns (`!`) about a line that runs two options together.

  ```
  1. The order of the QA test requests. The approved design sends request 5 before request 6, but then request 6 gets VR-008 instead of VR-007.
     - (a) Change the design: send request 6 first. Design fixes DT-4, and it is reviewed and approved again.
     - (b) Keep the design, and tell QA to send request 6 first.
     - Proposed: (a), because only the order changes, and it can go with the other design change in one round.
  ```
- **Explain a term once.** The first time you use a word the reader may not know, explain it in a few words.

## Check before you hand it over

Read the file as its reader, knowing only what is in it. If a sentence makes you look something up elsewhere, rewrite it.

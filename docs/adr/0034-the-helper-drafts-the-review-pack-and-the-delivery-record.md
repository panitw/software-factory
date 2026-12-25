---
status: accepted
---

# The helper drafts the Review Pack and the Delivery Record

The agent filled both files from the trail: tables, counts, links and commit ids, copied from files it had to open one by one. In a measured Publish in a new session, it even wrote scripts of its own to build the Delivery Record. That is work with one right answer, done by the costliest part of the factory.

From v2.30, `factoryctl draft <ID> review` and `factoryctl draft <ID> delivery` write both files from the trail.

- **What needs judgement is marked,** with `<!-- fill: … -->` saying what to write: what a new test outside the matrix checks, what changed because of a reject, a Bug's root cause in plain terms. A simple Intent can have none.
- **A marker can't be delivered.** `in-review` and `publish plan` are refused while one is left. A file written without the command passes as before.
- **Not `{{ }}`,** the templates' placeholder: Mermaid uses the same braces for a decision, and the pack holds the diagrams.
- **An acceptance criterion's status is computed:** met when every matrix row that refines it has a test, the gate passed and its Proof didn't fail.
- **New tests outside the matrix are found by how a test's first line looks** in Python, JavaScript, TypeScript, Go, Java, Kotlin and C#. A test file in another language gets a marker instead, so the pack never says "None" for what the helper can't read.
- **The helper's sentences are in English and Thai,** the languages the teams use. For another `language` they stay in English.
- **What a file already drafted holds is kept:** a second draft for the same gate round needs `--again`. A new gate round's pack replaces the last one's and keeps the Change history.

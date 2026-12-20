# Software Factory

The Software Factory takes a business need from first brainstorm with the BU through to reviewed, working software, as a sequence of AI-assisted stages with named human owners.

## Phases

**Pre-development**:
The stages before any Story reaches developers: Brainstorming, BRS, Solution & Architecture Design, UX/UI Design, Story creation and publishing.
_Avoid_: Upstream, discovery phase

**Development Loop**:
The stages that take one **Source Issue** to accepted software: from Input Gathering through Output Review.
_Avoid_: Dev pipeline, delivery phase

**Hand-off**:
The point where control passes to a different human owner or where a sign-off happens; each **Stage Skill** ends at one.

**Stage Skill**:
One skill covering the stages between two **Hand-offs**; loops that need no human stay inside a single Stage Skill.

## Work items

**Initiative**:
One feature or project requested by the BU, from first brainstorm until its **Stories** are published.
_Avoid_: Project (ambiguous with code project), request

**Initiative Workspace**:
The place holding all **Pre-development** artifacts of one **Initiative**, kept separate from any code repository.

**BRS**:
The Business Requirements Specification of an **Initiative**, signed off by the BU before solution design starts.

**Epic**:
A business-facing grouping of **Stories** within an **Initiative**.

**Story**:
A business-facing unit of requested behaviour, published to Jira or as a markdown file; the usual input to the **Development Loop**.
_Avoid_: Ticket, requirement

**Jira Task**:
A Jira issue of type Task, usually under a large **Story**, scoped to a smaller piece of work.

**Bug**:
A **Source Issue** raised by testing a **Story** already deployed for testing, that reports behaviour differing from what was expected; in Jira, usually an issue of type Bug. It is fixed as an **Intent** of its own against the latest merged code, independent of whichever Intent delivered the behaviour, never as a **Reopen** or a **Finding** of it.
_Avoid_: Defect, incident, issue (alone)

**Source Issue**:
The **Story**, **Jira Task** or **Bug**, from Jira or a markdown file, that one **Intent** is gathered from. A Jira issue type the workspace hasn't named as one of these is not a Source Issue.
_Avoid_: Ticket, input

**Status Sync**:
Moving a Jira **Source Issue**'s workflow status forward to the status the team mapped to its **Intent**'s state, so Jira shows where the Intent is. Teams turn it on; it never moves a status back.
_Avoid_: Jira automation, status update

**Intent**:
The development-side contract derived from exactly one **Source Issue** (or from a **Complicated** parent Intent); it may span several **Apps**.
_Avoid_: Spec, requirement

**Child Intent**:
An **Intent** produced by breaking down a **Complicated** Intent, once the DEV approves the split. Each one is a separately shippable outcome. It may depend on earlier Child Intents of the same parent, and is then built only after they have merged.

**Development Task**:
One broken-down action that implements part of an **Intent**; the smallest unit of implementation.
_Avoid_: Task (alone, which reads as **Jira Task**), subtask, work order

**Factory Workspace**:
A shared, long-lived team repository that holds the repositories of the **Apps** it works on, as submodules, and the factory's configuration; the **Development Loop** is run from it.
_Avoid_: Workspace (alone, which collides with the **Initiative Workspace**)

**Definition of Ready**:
The checklist an **Intent** must satisfy to pass Intent Verification; each unmet item becomes an Enrichment question for the role that owns it (PO, BA, DEV or QA).
_Avoid_: DoR checklist, readiness criteria

**Assumption**:
A **Definition of Ready** gap the AI filled with a stated guess instead of a question; it lets Verification pass but must be confirmed by the reviewers in **Output Review**. Never allowed for acceptance criteria or business rules.

**Edge-Case Matrix**:
The table of concrete inputs and states for an **Intent**, each with its expected outcome and the acceptance criterion it refines. QA reviews the matrix, while the PO reviews the acceptance criteria.
_Avoid_: Test matrix, I/O matrix, test cases

## Decisions in the loop

**Complexity**:
The classification of a verified **Intent** as **Simple** (proceeds straight to impact analysis) or **Complicated** (must be broken down into **Child Intents** first).

**Technical Solution**:
How an **Intent** will be implemented: what changes in which repos, its **Development Tasks**, **Boundaries** and **Design Artifacts**, written against the **Tech Gov KB** and approved by the DEV before any code is written.
_Avoid_: Design (alone), plan

**Boundaries**:
The Always and Never rules of a **Technical Solution** that the implementation must follow inside the repos and paths it may change.
_Avoid_: Constraints, guardrails

**Drift**:
A change on a **Base Branch**, made after Impact Analysis read the code, to a file the **Technical Solution** relies on; build doesn't start on drift unless the DEV accepts it.
_Avoid_: Staleness, conflict

**Technical Review**:
The AI's review of a **Technical Solution** against the **Intent**, the code and the **Tech Gov KB**, in a limited number of rounds before the DEV is pulled in. It is separate from the Code Review of the written code.

**Quality Gate**:
The deterministic pass/fail check of an **Intent**'s code, in every repo it changes, against its **Gate Rules**; no AI judgement decides it.

**Review Lens**:
One independent reviewer of an **Intent**'s code that looks from a single angle, such as the bare diff, edge cases, gaps in the tests or fit with the **Intent**, without knowing how the code was written.
_Avoid_: Reviewer persona, agent

**Finding**:
An issue raised by a **Review Lens**, the **Quality Gate** or a rejecting **Verdict**, either **Blocking** (starts a **Repair Round**) or **Advisory** (carried into the **Review Pack**).
_Avoid_: Comment, defect

**Triage**:
The confirming, grouping and routing of the **Findings** raised by the **Review Lenses**: each confirmed group is fixed in a **Repair Round**, becomes **Deferred Work**, or goes to the DEV as a gap in the **Intent** or a flaw in the **Technical Solution**.
_Avoid_: Classification, filtering

**Deferred Work**:
An **Advisory Finding** worth doing but outside its **Intent**, offered to the PO as a candidate **Story**; it enters the factory only if the PO creates and prioritises that **Story**.
_Avoid_: Tech debt, backlog item, follow-up

**Repair Round**:
One pass of code review, issue fixing and **Quality Gate** without a human; after a configured number of failed rounds the **Intent** is handed to a developer.

**Escalation**:
A stop during design or build at which the factory hands the DEV a decision it may not make itself: a **Technical Review** question, a review or repair cap reached, or an intent gap or flawed **Technical Solution** found in build. Each one is a round of the **Intent**'s escalation record, with the DEV's answer.
_Avoid_: Question (alone), blocker

**Output Review**:
The human acceptance of an **Intent**, given by the developer running the factory after they have agreed the outcome with PO, BA and QA outside the factory.

**Review Pack**:
What the developer shares for **Output Review**, in a section per audience: for the PO, each acceptance criterion and the evidence for it; for QA, the **Edge-Case Matrix** with the test behind each row and the **Assumptions** to confirm; for the DEV and BA, the approved diagrams and **Boundaries**, how the code was reviewed, the **Advisory Findings**, the **Quality Gate** results and a summary of what changed.

**Verdict**:
The accept or reject that ends **Output Review**; a reject carries the reasons, which become **Blocking Findings**.
_Avoid_: Sign-off, approval (per role)

**Reopen**:
Sending a merged or published **Intent** back to its **Technical Solution**, without a new **Source Issue**, because a technical decision behind it proved wrong after delivery. The Intent keeps its identity, and each of its documents records what changed and why.
_Avoid_: Revision, rework

**Delivery Cycle**:
One pass of an **Intent** from its approved **Technical Solution** to merged code; the first is cycle 0, and each **Reopen** starts the next.
_Avoid_: Iteration, round

## Records

**Intent Trail**:
The working and audit record of one **Intent**'s journey through the **Development Loop**: its analysis, solution, **Development Tasks**, **Findings** and **Verdicts**. It is kept in the **Factory Workspace** after **Publish**. Once it is older than the newest published Intents, **Housekeeping** moves it to the archive, where it is still found and read.

**Housekeeping**:
Tidying a **Factory Workspace** after **Publish**: the **Intent Trails** of older published Intents move to the archive, each with its parent and **Child Intents**, and **Intent Branches** whose pull requests have merged are deleted from the DEV's machine. It never changes what a trail says, and never deletes a branch from the shared remote.
_Avoid_: Cleanup, archiving (as a separate term)

**Design Artifact**:
A lasting design output of an **Intent**, such as an API spec, a diagram, a **Field Mapping** or an architecture decision; its permanent home is the affected **App**'s **Technical Record**.
_Avoid_: Design doc

**Field Mapping**:
The table that shows, for one API method, which table column each request and response field is read from or written to; a **Design Artifact** that describes the whole method as built, not only the fields an **Intent** changed.
_Avoid_: API field mapping, data mapping, dev reference

**Delivery Record**:
The permanent summary of an accepted **Intent**, written to its **Source Issue**.

**Technical Record**:
The tree of pages under one **App**'s chosen root page that shows the App as built: its current architecture, its current ER diagram, a page per API path, and a page per **Intent** that changed it. The factory regenerates every page below the root; the root page and its text belong to people.
_Avoid_: Tech spec, App page, design docs

**Publish**:
The final step of the **Development Loop**: writing the **Delivery Record** to the **Source Issue** and the **Design Artifacts** to each affected **App**'s **Technical Record**, after the code has merged.
_Avoid_: Sync, export

## Knowledge

**Tech Gov KB**:
Enterprise-wide technology governance: architecture standards, security rules and approved technology, shared by all projects.
_Avoid_: Standards doc, guidelines

**App**:
A business application owned by the factory's teams, made up of one or more repositories that share the App's name as a prefix (App VRM → `vrm-*`); each App has its own **Technical Record**.
_Avoid_: Component, application, service, system

**Base Branch**:
The branch of an **App** repository, or of the **Factory Workspace**, that an **Intent**'s work starts from and its pull request merges into, recorded for each repository in the Factory Workspace.
_Avoid_: Default branch (the hosting service's setting, which may differ), main branch, target branch

**Intent Branch**:
The branch an **Intent**'s work lives on, named the same in the **Factory Workspace** (its **Intent Trail**) and in each **App** repository its plan changes (its code). It starts from the **Base Branch** and merges back into it when the work is done; one person works on it at a time.
_Avoid_: Feature branch (alone), work branch

**Handover**:
Passing an unfinished **Intent** to another DEV, who checks out its **Intent Branch** and continues it; the Intent is never started again under a new branch.
_Avoid_: Reassignment, takeover

**Existing Apps KB**:
The description of each **App**'s purpose, structure and integrations, used for impact analysis; it is read from the App's **Technical Record**.
_Avoid_: System docs, app catalogue

**Gate Rules**:
The checks an **Intent** must pass at the **Quality Gate**: enterprise defaults that a project may tighten but never loosen.
_Avoid_: Policy (alone), checks

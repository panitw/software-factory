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
A business-facing grouping of **Source Issues** (**Stories**, **Jira Tasks**, Bugs) within an **Initiative**. Every Source Issue the **Development Loop** takes has one. An **Intent** belongs to the Epic of its Source Issue, and a **Child Intent** to its parent's.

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
An **Intent** produced by breaking down a **Complicated** Intent, once the DEV approves the split. Each one ships on its own and is big enough to be worth a loop of its own; it may hold several small outcomes that would not be. It may depend on earlier Child Intents of the same parent, and is then built only after they have merged.
_Avoid_: Bundle child, merged child

**Development Task**:
One broken-down action that implements part of an **Intent**; the smallest unit of implementation.
_Avoid_: Task (alone, which reads as **Jira Task**), subtask, work order

**Implementer**:
The agent that writes the code of an **Intent**'s **Development Tasks**, or fixes its **Findings**, starting with no prior context and working from the **Intent Trail** alone.
_Avoid_: Developer agent, coder, worker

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

**Superseded Row**:
A row of a published **Intent**'s **Edge-Case Matrix** whose outcome a later Intent's row replaces, or whose behaviour it takes away, because the **Source Issue** or an answer changed what should happen. The later row names it, and holds from then on; the earlier Intent's record stays as it was delivered. A row that was wrong from the start is corrected by **Reopen** instead.
_Avoid_: Obsolete row, invalid row, deprecated case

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
One independent reviewer of an **Intent**'s code that looks from a single angle, such as the bare diff, edge cases, gaps in the tests or fit with the **Intent**, without knowing how the code was written. It accounts for every changed file, checked or skipped with a reason, and hands its report over itself, from which its **Findings** are recorded; one that ends without a report has reviewed nothing.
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
A stop during design or build at which the factory hands the DEV a decision it may not make itself: a **Technical Review** question, a review or repair cap reached, or an intent gap or flawed **Technical Solution** found in build. Each one is a round of the **Intent**'s escalation record, with the DEV's answer. When the DEV's rejecting **Verdict** already says what to change, that is the answer, and nobody is asked again.
_Avoid_: Question (alone), blocker

**Proof**:
What shows people that one or more of an **Intent**'s acceptance criteria hold in the running **Apps**: a video, a screenshot, or requests with their responses. It is recorded from tests the **Quality Gate** passed, or else captured by the agent and labelled so.
_Avoid_: Evidence (alone), demo

**Proof Generation**:
Making the **Proof** of each acceptance criterion, after the **Quality Gate** has passed and before **Output Review**.

**Output Review**:
The human acceptance of an **Intent**, given by the developer running the factory after they have agreed the outcome with PO, BA and QA outside the factory, from the **Review Pack** and its **Proofs**.
_Avoid_: Proof Review

**Review Pack**:
What the developer shares for **Output Review**, in a section per audience: for the PO, each acceptance criterion with its **Proof** and the tests behind it; for QA, the **Edge-Case Matrix** with the test behind each row and the **Assumptions** to confirm; for the DEV and BA, the approved diagrams and **Boundaries**, how the code was reviewed, the **Advisory Findings**, the **Quality Gate** results and a summary of what changed.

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
Tidying a **Factory Workspace** after **Publish**: the **Intent Trails** of older published Intents move to the archive, each with its parent and **Child Intents**, every published trail is filed under its **Epic**, and **Intent Branches** whose pull requests have merged are deleted from the DEV's machine. It never changes what a trail says, except to record the Epic of a trail that lacks one, and never deletes a branch from the shared remote.
_Avoid_: Cleanup, archiving (as a separate term)

**End-to-End Suite**:
The API and UI tests that exercise the **Apps** from outside, as a caller or a user would, kept at the top of the **Factory Workspace** rather than in any App repository. An App's own unit tests stay in its repository.
_Avoid_: Integration tests, system tests, acceptance tests

**Test Backfill**:
An **Intent** that adds **End-to-End Suite** tests for behaviour an **App** already has, and changes no App repository. Its **Source Issue** is a **Story**, **Jira Task** or **Bug** (one already fixed that still lacks an end-to-end test), and the DEV, not the issue's text, decides that the Intent is one. Its **Edge-Case Matrix** describes the behaviour as it is, so a test that fails shows the App or the row is wrong, never a test to change.
_Avoid_: Retro test, regression test (a Bug's failing test before its fix)

**Test Level**:
Where an **Edge-Case Matrix** row is proven: Unit (inside one App, in its repository), API (one service's interface as a caller sees it) or UI (a user journey, or several Apps together), both in the **End-to-End Suite**. Design picks the lowest level that proves the row, together with a priority from P0 (critical, no safe workaround) to P3.
_Avoid_: Test type, test layer

**Upgrade**:
Bringing a **Factory Workspace**'s factory skills, and the **Tech Gov KB** it reads from elsewhere, to their latest versions, as one change the team commits and pulls.
_Avoid_: Update

**Design Artifact**:
A lasting design output of an **Intent**, such as an API spec, a diagram, a **Field Mapping** or an architecture decision; its permanent home is the affected **App**'s **SDS**.
_Avoid_: Design doc

**Field Mapping**:
The table that shows, for one API method, which table column each request and response field is read from or written to; a **Design Artifact** that describes the whole method as built, not only the fields an **Intent** changed.
_Avoid_: API field mapping, data mapping, dev reference

**Delivery Record**:
The permanent summary of an accepted **Intent**, written to its **Source Issue**.

**SDS**:
The System Design Spec of one **App**: the tree of pages under its root page, in the App's own Confluence space, laid out as the Template Application Structure, that shows the App as built. It holds the App's current architecture, ER diagram and data dictionary, an index of its API methods with a page per method (its fields, its sequence diagrams and its Field Mapping), an RFC and a change record per **Service Request** that changed it with a page per **Intent** under the change record, and the tests that cover every Intent's Edge-Case Matrix rows. The factory regenerates the sections it owns at each **Publish**, and the pages under 4.6 also when the DEV ties a sequence diagram to a method; the root page and the template's other sections belong to people.
_Avoid_: Technical Record (the factory's name for it before v2.16), tech spec, App page, design docs

**Service Request**:
The business's request in the service desk, numbered `SR-…`, that one or more **Source Issues** deliver, usually through their Epic. In an **SDS** it groups the change record and the RFC of every **Intent** that delivers it; an Intent with no Service Request stands in for one under its own ID.
_Avoid_: SR ticket, CR, RFC (the template's name for the same change's design record)

**Change Number**:
The service desk's record, such as `CHG-3001`, of a release to production; a **Service Request**'s change record names the Change Numbers that released it.
_Avoid_: Change ticket, release ticket

**Publish**:
The final step of the **Development Loop**: writing the **Delivery Record** to the **Source Issue** and the **Design Artifacts** to each affected **App**'s **SDS**, after the code has merged. A **Child Intent**'s SDS pages are written once, with the last of its siblings to be delivered; its Delivery Record is still written on its own.
_Avoid_: Sync, export

**Controller**:
A program outside the factory that drives it for people: it starts work in the coding agent, passes on their decisions and reads the helper's output. The factory works without one and doesn't know whether one is there.
_Avoid_: Orchestrator

## Knowledge

**Tech Gov KB**:
Enterprise-wide technology governance: architecture standards, security rules and approved technology, shared by all projects. Much of it can come as skills from a **Skill Marketplace**.
_Avoid_: Standards doc, guidelines

**Skill Marketplace**:
An organisation's shared repository of agent skills, where the **Tech Gov KB**'s skills can come from. The factory bundles none; the DEV names it at `/factory init`. Only some of its skills are Tech Gov; the rest are tools a DEV may use for other work.
_Avoid_: Skill repo, plugin marketplace

**App**:
A business application owned by the factory's teams, made up of one or more repositories that share the App's name as a prefix (App PAY → `pay-*`); each App has its own **SDS**.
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
The description of each **App**'s purpose, structure and integrations, used for impact analysis; it is read from the App's **SDS**.
_Avoid_: System docs, app catalogue

**Gate Rules**:
The checks an **Intent** must pass at the **Quality Gate**: enterprise defaults that a project may tighten but never loosen.
_Avoid_: Policy (alone), checks

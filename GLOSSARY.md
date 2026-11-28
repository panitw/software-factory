# Software Factory

The Software Factory takes a business need from first brainstorm with the BU through to reviewed, working software, as a sequence of AI-assisted stages with named human owners.

## Phases

**Pre-development**:
The stages before any Story reaches developers: Brainstorming, BRS, Solution & Architecture Design, UX/UI Design, Story creation and publishing.
_Avoid_: Upstream, discovery phase

**Development Loop**:
The stages that take one published **Story** to accepted software: from Input Gathering through Output Review.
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
A business-facing unit of requested behaviour, published to Jira or as a markdown file; the input to the **Development Loop**.
_Avoid_: Ticket, requirement

**Jira Task**:
A Jira issue of type Task, usually under a large **Story**, scoped to a smaller piece of work.

**Source Issue**:
The **Story** or **Jira Task**, from Jira or a markdown file, that one **Intent** is gathered from.
_Avoid_: Ticket, input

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

## Decisions in the loop

**Complexity**:
The classification of a verified **Intent** as **Simple** (proceeds straight to impact analysis) or **Complicated** (must be broken down into **Child Intents** first).

**Technical Solution**:
How an **Intent** will be implemented: what changes in which repos, with its **Design Artifacts**, written against the **Tech Gov KB** and approved by the DEV before any code is written.
_Avoid_: Design (alone), plan

**Technical Review**:
The AI's review of a **Technical Solution** against the **Intent**, the code and the **Tech Gov KB**, in a limited number of rounds before the DEV is pulled in. It is separate from the Code Review of the written code.

**Quality Gate**:
The deterministic pass/fail check of an **Intent**'s code against its **Gate Rules**; no AI judgement decides it.

**Finding**:
An issue raised by code review, either **Blocking** (starts a **Repair Round**) or **Advisory** (carried into the **Output Review** pack).
_Avoid_: Comment, defect

**Repair Round**:
One pass of code review, issue fixing and **Quality Gate** without a human; after a configured number of failed rounds the **Intent** is handed to a developer.

**Output Review**:
The human acceptance of an **Intent**, given by the developer running the factory after they have agreed the outcome with PO, BA and QA outside the factory.

**Review Pack**:
What the developer shares with PO, BA and QA for **Output Review**: how each acceptance criterion is evidenced, the **Quality Gate** results, **Advisory Findings**, **Assumptions**, and a summary of what changed.

**Verdict**:
The accept or reject that ends **Output Review**; a reject carries the reasons, which become **Blocking Findings**.
_Avoid_: Sign-off, approval (per role)

## Records

**Intent Trail**:
The working record of one **Intent**'s journey through the **Development Loop**: its analysis, solution, **Development Tasks**, **Findings** and **Verdicts**. It is temporary until **Publish**.

**Design Artifact**:
A lasting design output of an **Intent**, such as an API spec, a sequence diagram or an architecture decision; its permanent home is the affected **App**'s page.
_Avoid_: Design doc

**Delivery Record**:
The permanent summary of an accepted **Intent**, written to its **Story**.

**Publish**:
The final step of the **Development Loop**: writing the **Delivery Record** to the **Story** and the **Design Artifacts** to each affected **App**'s page, after the code has merged.
_Avoid_: Sync, export

## Knowledge

**Tech Gov KB**:
Enterprise-wide technology governance: architecture standards, security rules and approved technology, shared by all projects.
_Avoid_: Standards doc, guidelines

**App**:
A business application owned by the factory's teams, made up of one or more repositories that share the App's name as a prefix (App VRM → `vrm-*`); each App has its own Confluence page.
_Avoid_: Component, application, service, system

**Base Branch**:
The branch of an **App** repository that an **Intent**'s work starts from and its pull request merges into, recorded for each repository in the **Factory Workspace**.
_Avoid_: Default branch (the hosting service's setting, which may differ), main branch, target branch

**Existing Apps KB**:
The description of each **App**'s purpose, structure and integrations, used for impact analysis.
_Avoid_: System docs, app catalogue

**Gate Rules**:
The checks an **Intent** must pass at the **Quality Gate**: enterprise defaults that a project may tighten but never loosen.
_Avoid_: Policy (alone), checks

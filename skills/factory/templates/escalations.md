# Escalations: {{ID}} {{title}}

<!-- One round per Escalation, appended; earlier rounds stay as they are. No Change history table.
     Write it for a reader who starts here: ../references/writing-for-people.md (the workspace's language,
     plain terms, English headings). The helper appends the DEV's answer to the open round. -->

## Round {{n}} · {{date}} · {{design | build}} · {{question | review-cap | intent-gap | bad-plan | repair-cap}}

### What happened

{{Two to four sentences in business terms: what was being built, what was found, and why it needs a person.}}

### For {{PO | BA | QA | DEV}}

1. {{The decision needed, with any AC-n it touches quoted: the background in a few sentences}}
   - (a) {{option}}: {{what happens}}
   - (b) {{option}}: {{what happens}}
   - Proposed: {{option}}, because {{why}}

### What was decided

{{Only when the DEV's reject already says what to change (`finding escalate --decided`, v2.25), instead of every `### For <role>`; delete it otherwise. The reject quoted, each AC-n or row that changes with its new wording, and what stays as approved.}}

### Technical detail (for DEV)

{{Only what a DEV needs: the Findings with their evidence (`repo/path:line`), the review checks, gate output. The only place for code references. Leave the section out when there is none.}}

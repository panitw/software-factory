---
status: accepted
---

# Replace the v0.2 engine with Stage Skills and a thin deterministic helper

v0.2 was a Python Factory Core that ran Codex CLI inside Docker for a single Task (plan → run → verify → apply). The factory now covers the whole workflow, from Pre-development to Output Review, as a set of Stage Skills. The host agent does the conversation, the analysis and the code writing on a git branch. A small deterministic helper runs the Quality Gate checks and records each Intent's state, so no AI decides pass/fail. The v0.2 engine, its Docker images and the v0.1 `plan --intent` / `verify --intent` entry points will be removed once the build Stage Skill can replace them. AGENTS.md will be rewritten to match.

## Considered Options

- **Keep v0.2 as Factory Core under the new skills.** This was rejected. The Docker and Codex machinery only covered one box in the workflow and was heavy to operate.
- **Pure prompt skills with no helper.** This was rejected because the agent would grade its own work. The Quality Gate must stay deterministic.

## Consequences

Code is no longer written inside a custom no-network container. The host agent writes code, and the helper runs the Quality Gate on the developer's machine. The skills recommend enabling the host agent's sandbox but do not enforce it. This is a deliberate step back from v0.2's guarantees: read-only source, an egress allowlist, no credentials in verification, and refusing to run without Docker. The AGENTS.md rule "never use a host-execution fallback" is retired with it. Gate commands still come only from trusted Gate Rules configuration, never from Intent or Story text.

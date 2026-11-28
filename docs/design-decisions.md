> **Historical (v0.2).** The v0.2 engine was replaced in v0.3; see ADR-0001.

# v0.2 implementation decisions

Source design: the “ออกแบบ Factory v02” chat, plus the original v0.1 kit in Downloads.
The working directory was empty at implementation start; the original kit was not modified.

1. **JSON policies remain:** v0.1 already used JSON, so v0.2 keeps that format rather than adding a YAML dependency. All input contracts have JSON Schemas.
2. **File proposals instead of direct Agent writes:** Codex sees source read-only and emits complete file contents through structured output. Factory validates the entire batch before writing it. This lets the Factory enforce path restrictions before changes occur.
3. **Docker for execution:** verification and model execution have separate containers. Verification has no network or credentials; model traffic uses a separate allowlisted CONNECT proxy on an internal network. There is no unsandboxed fallback.
4. **Snapshots instead of Git worktrees:** this supports the original non-Git demo folder, preserves pending local changes and provides a complete baseline. Applying results requires the current source to equal that baseline.
5. **Trusted sample acceptance tests:** replaced v0.1 test-name heuristics with executable reference-validation cases outside the Agent workspace. These are domain-specific, not a general semantic acceptance engine.
6. **Separate Agent and verification outcomes:** Agent success can coexist with FAILED/BLOCKED verification. The state machine alone owns completion.
7. **Local trust model:** policy authors and the local operator are trusted. Hashes detect stale/mismatched content, not an attacker who controls the Factory repository. No signed evidence or remote policy service is claimed.
8. **No automatic source publication:** `apply` is an explicit local operation, guarded by verification and source-conflict checks. It does not commit, push or deploy.
9. **Packaged as a plugin/skill:** the engine ships inside `skills/software-factory/` and runs
   against whichever project holds a `.software-factory/` folder. Policies, intents and acceptance gates are
   project configuration; the engine, schemas and Dockerfile are not. The folder is not named `.factory`
   so it cannot collide with other tools' `~/.factory` or project `.factory/` folders.
   The policy `workspace` field is now any safe relative folder rather than the constant `sample-app`.

Known limits: single task, stdlib Python sample, POSIX file locking, no deletion in apply,
regex-only secret detection, local file-based Codex authentication, no automatic repair.

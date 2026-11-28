"""Deterministic plan.json is authoritative; Markdown is only a derived view."""
from pathlib import Path

from factory.common import CONFIG_DIR, FactoryError, config_dir, digest, now, outputs_dir, read_json, safe_path, validate, write_json
from factory.policy import resolve_policy


def build_plan(root, source_intent):
    """source_intent is relative to the project's .software-factory/ folder (or absolute inside it)."""
    path = Path(source_intent)
    if path.is_absolute():
        try:
            source_intent = path.resolve().relative_to(config_dir(root).resolve()).as_posix()
        except ValueError as exc:
            raise FactoryError(f"Intent must be inside the project's {CONFIG_DIR}/ folder") from exc
    path = safe_path(config_dir(root), str(source_intent))
    intent = read_json(path)
    validate(intent, "intent")
    policy = resolve_policy(root, intent["tribe"])
    plan = {
        "schema_version": "0.2", "task_id": intent["issue_key"], "tribe": intent["tribe"],
        "objective": intent["summary"], "intent": intent["intent"],
        "source_intent": str(source_intent), "intent_sha256": digest(intent),
        "workspace": policy["workspace"], "allowed_paths": policy["allowed_paths"],
        "acceptance_criteria": intent["acceptance_criteria"],
        "verification": {"commands": [["python", "/gates/run_tests.py", "unit"],
                                      ["python", "/gates/run_tests.py", "acceptance"]]},
        "policy": policy, "policy_sha256": digest(policy),
    }
    plan["plan_sha256"] = digest(plan)
    validate(plan, "plan")
    return plan


def load_plan(root, path):
    plan = read_json(path)
    validate(plan, "plan")
    expected = build_plan(root, plan["source_intent"])
    if plan != expected:
        raise FactoryError("Plan is stale or modified. Re-plan using the current intent and policies.")
    return plan


def markdown(plan):
    criteria = "\n".join(f"- {criterion}" for criterion in plan["acceptance_criteria"])
    return f"""# Agent Work Order: {plan['task_id']}

Generated at (UTC): {now()}
Source intent: `{plan['source_intent']}`
Plan SHA-256: `{plan['plan_sha256']}`

## Objective
{plan['objective']}

{plan['intent']}

## Acceptance criteria
{criteria}

## Constraints
- Allowed paths: {', '.join(plan['allowed_paths'])}
- Policies: {', '.join(plan['policy']['policy_chain'])}
- Use the Python standard library. Preserve existing behavior and add tests.
- Return file proposals. Factory owns execution, quality gates, and evidence.
- A successful agent exit is not task completion.

## Commands
`factory` is the Software Factory skill launcher (`scripts/factory`). Paths are relative to `{CONFIG_DIR}/`.

`factory run --plan outputs/{plan['task_id']}/plan.json`

`factory verify --intent {plan['source_intent']}`
"""


def write_plan(root, source_intent):
    plan = build_plan(root, source_intent)
    task_dir = outputs_dir(root) / plan["task_id"]
    task_dir.mkdir(parents=True, exist_ok=True)
    text = markdown(plan)
    for folder in (task_dir, outputs_dir(root)):
        write_json(folder / "plan.json", plan)
        (folder / "AGENT_TASK.md").write_text(text, encoding="utf-8")
    return task_dir / "plan.json"

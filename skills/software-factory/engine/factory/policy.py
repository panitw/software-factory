"""Enterprise rules are authoritative; tribe overlays may only tighten them."""
import copy
import re

from factory.common import ENTERPRISE_POLICY, FactoryError, config_dir, read_json, relative_path, validate

UNION = {"required_checks", "required_paths", "forbidden_patterns"}
MINIMUM = {"max_file_bytes", "execution_timeout_seconds", "verification_timeout_seconds"}
INTERSECTION = {"allowed_adapters"}
CHECKS = {"unit_tests", "no_secrets", "repository_structure", "intent_test_coverage", "scope"}


def resolve_policy(root, tribe):
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,39}", tribe):
        raise FactoryError("Invalid tribe identifier")
    base = read_json(config_dir(root) / ENTERPRISE_POLICY)
    validate(base, "policy")
    overlay_path = config_dir(root) / "policies" / f"tribe-{tribe}.json"
    overlay = read_json(overlay_path) if overlay_path.exists() else {}
    editable = UNION | MINIMUM | INTERSECTION | {"policy_id", "version", "require_tests", "allow_dependency_changes"}
    if set(overlay) - editable:
        raise FactoryError(f"Unsupported tribe override: {sorted(set(overlay) - editable)}")
    # Validate each optional override using the corresponding enterprise field type.
    validate({**base, **overlay}, "policy")
    result = copy.deepcopy(base)
    for key in UNION:
        result[key] = sorted(set(base[key]) | set(overlay.get(key, [])))
    for key in MINIMUM:
        if key in overlay and overlay[key] > base[key]:
            raise FactoryError(f"Tribe cannot weaken {key}")
        result[key] = min(base[key], overlay.get(key, base[key]))
    for key in INTERSECTION:
        if not set(overlay.get(key, base[key])) <= set(base[key]):
            raise FactoryError(f"Tribe cannot expand {key}")
        result[key] = sorted(set(base[key]) & set(overlay.get(key, base[key])))
    if base["require_tests"] and overlay.get("require_tests") is False:
        raise FactoryError("Tribe cannot disable required tests")
    if not base["allow_dependency_changes"] and overlay.get("allow_dependency_changes") is True:
        raise FactoryError("Tribe cannot allow dependency changes")
    result["require_tests"] = base["require_tests"] or overlay.get("require_tests", False)
    result["allow_dependency_changes"] = base["allow_dependency_changes"] and overlay.get("allow_dependency_changes", True)
    if set(result["required_checks"]) - CHECKS:
        raise FactoryError("Policy requests an unimplemented quality gate")
    if result["require_tests"]:
        result["required_checks"] = sorted(set(result["required_checks"]) | {"unit_tests"})
    relative_path(result["workspace"])
    for value in result["required_paths"]:
        relative_path(value)
    for pattern in result["allowed_paths"]:
        relative_path(pattern[:-3] if pattern.endswith("/**") else pattern)
        if not pattern.startswith(result["workspace"] + "/"):
            raise FactoryError("Allowed paths must stay inside the workspace")
    for pattern in result["forbidden_patterns"]:
        try:
            re.compile(pattern)
        except re.error as exc:
            raise FactoryError("Policy contains an invalid forbidden-pattern regex") from exc
    result["policy_chain"] = [f"{base['policy_id']}@{base['version']}"]
    if overlay:
        result["policy_chain"].append(f"{overlay['policy_id']}@{overlay['version']}")
    return result

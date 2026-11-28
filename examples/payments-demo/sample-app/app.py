"""Demonstration service logic (no network server in v0.1)."""


def health() -> dict[str, str]:
    return {"status": "ok"}


def validate_payment_reference(value: object) -> bool:
    """Intentional TODO: implement according to JIRA-DEMO-1."""
    raise NotImplementedError("Implement the intent using your AI coding agent")

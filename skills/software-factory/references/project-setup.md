# Setting up a project for the Factory

A project opts in by adding a `.software-factory/` folder at its root. Its policies and
verification gates are trusted operator configuration. Intents are untrusted input
that is validated against a schema. The engine schemas are in `../engine/schemas/`.

```text
<project>/
  .software-factory/
    policies/
      enterprise.json          # required; validated by policy.schema.json
      tribe-<tribe>.json       # optional overlay: may only tighten enterprise rules
    intents/
      <ISSUE-KEY>.json         # validated by intent.schema.json
    verification/
      run_tests.py             # trusted gate, mounted read-only at /gates
    outputs/                   # created by the Factory; contains its own .gitignore
  <workspace>/                 # the code the policy's "workspace" names
```

## Enterprise policy

Start from `examples/payments-demo/.software-factory/policies/enterprise.json` in the
plugin repository. The fields that tie it to the project are:

- `workspace`: the folder the agent works on, for example `sample-app`.
- `allowed_paths`: the files an agent may change, each inside the workspace. A
  `dir/**` entry allows a whole subtree.
- `required_paths`: the files that must exist after a change.
- `required_checks`: the checks to run, from `scope`, `no_secrets`, `repository_structure`,
  `unit_tests` and `intent_test_coverage`.

Tribe overlays may add checks, paths and secret patterns, lower limits and narrow
`allowed_adapters`. The Factory rejects any overlay that tries to weaken the enterprise policy.

## Verification gate

The Factory runs `python /gates/run_tests.py unit` for `unit_tests` and
`python /gates/run_tests.py acceptance` for `intent_test_coverage`. Each runs in a
container with no network access and no credentials, with the run workspace mounted
read-only at `/workspace`. Exit `0` means the check passed. A gate must fail when it
discovers zero tests. Acceptance tests are specific to the domain: write them for the
project rather than deriving them from the intent text.

## Intent

```json
{
  "issue_key": "JIRA-123",
  "tribe": "payments",
  "summary": "One-line objective",
  "intent": "What should change and why.",
  "acceptance_criteria": ["Observable behaviour 1", "Observable behaviour 2"],
  "risk": "low"
}
```

An intent cannot specify commands, a workspace, paths or policy exceptions.

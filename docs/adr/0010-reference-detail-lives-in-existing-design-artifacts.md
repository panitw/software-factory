---
status: accepted
amends: 0009
---

# Reference detail lives in existing Design Artifacts

A team using the factory asked design to write five reference documents for DEV and QA: an ER diagram of the tables an Intent uses, a table and field dictionary, an API field mapping, an error catalog and test data. We add no new document type. Each detail goes into an artifact that already has a home, split by what it describes: what describes the App as built goes into the Technical Record as the current version, and what describes only this change stays in the trail and on the Intent's page.

- **Table and field dictionary:** the attributes of the App's ER diagram. Every entity has its attributes, with type, key and a comment giving its meaning. Design draws the App's ER diagram the first time an Intent reads or writes its tables, even when the schema doesn't change.
- **Error catalog:** the `responses` of the API spec, with the HTTP status, the business code and when the error is returned. The API path pages already show them.
- **API field mapping:** a new **Field Mapping** per API method, describing the whole method as built. It is the method's current mapping on its path page, like its sequence diagram. The Intent's page keeps its own copy, with the acceptance criterion each field serves.
- **Test data:** the Given column of the Edge-Case Matrix, with concrete values, and a Development Task for any seed or fixture the tests need.

How a team writes business codes, or any other house style, belongs in its Tech Gov KB, not in the factory.

## Considered Options

- **One reference document per Intent with five sections**, each marked "not relevant: <reason>" when it doesn't apply. It fits one team's practice, but the factory ships to every team. A per-Intent dictionary or error catalog also scatters the App's current state across Intent pages, the problem ADR-0009 solved for diagrams.
- **No change to the factory; teams add the rule to their Tech Gov KB.** That would leave the factory's own gaps open: an App whose schema no Intent has changed never gets an ER diagram, and Technical Review's check of data and errors has nothing to check against.
- **Field Mapping as a section of `solution.md`.** It needs no helper change, but it would stay in the trail and describe only the fields that changed.

## Consequences

- `plan check` refuses an ER entity without attributes, and a Field Mapping column that isn't an attribute in the App's current ER diagram. The first Intent after upgrading that changes an ER diagram without attributes fills them in for the whole App.
- Field Mappings follow the rules for whole-App diagrams: Publish stops when another Intent has published one for the same method since this design read it, and a Reopen starts from the published one.

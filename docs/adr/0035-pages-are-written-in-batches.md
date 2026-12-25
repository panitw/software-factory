---
status: accepted
---

# Pages are written in batches where no script can write them

ADR-0033 lets one script carry the SDS's pages to Confluence, but only for an agent whose code can call its MCP tools. Others still wrote one page at a time, two model calls a page, and each call sends the whole context again. Claude Code is one of them: on the demo, v2.30 made its Publish 23% cheaper, against 88% on Grok Build.

From v2.31, `factoryctl publish pages` gives every page that can be written now, those whose parent already has a page. The agent writes them side by side, and the same command records them and gives the next batch.

- **The number of steps follows the depth of the page tree,** not the number of pages. The demo's 12 pages take six batches: four levels, one for the Intent's page, which waits for the method page it links to, and one for the pages written before a page they link to.
- **A batch holds up to 24,000 characters of body.** More, and an agent's shell may cut the output or put it in a file, which costs the calls the batch saved. A larger page is given alone.
- **A page waits for the pages before it that it links to,** when that saves writing it twice. In the first measured run an Intent's page, the largest, went out one batch before the method page it links to, and was written again for that link alone.
- **The helper remembers which links each page was handed out without.** Pages of a batch can link to each other, and be recorded in any order, so the ledger at the time of recording doesn't say what the page was written with.
- **A batch is recorded whole or not at all,** so a mistyped key can't leave half of it recorded.
- **`publish next` and `publish page` stay,** for the script, which gains nothing from a batch.
- **The bodies still pass through the model.** Only a script avoids that.

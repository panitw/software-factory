---
status: accepted
---

# Publish writes its pages from one script where the agent can

ADR-0022 said that pages can't reach Confluence without passing through the model, because only the host agent's Atlassian MCP may write them. That no longer holds for every agent: some run code that calls the agent's own MCP tools. In one measured run, Publish took 69 of a Story's 156 model calls, most of them in the loop that asks for a page, writes it and records it.

From v2.30, accept writes one script that runs this loop, when its agent can: `publish next`, the MCP call, `publish page --next`. The model sees each page's title and ID, never its body. The credentials stay with the host agent, as before.

- **The script decides nothing.** It writes a page only where the rules already settle it, and stops for everything else, such as a page someone else wrote.
- **The step-by-step loop stays** for an agent whose code can't call its MCP tools. (Since v2.31 it writes the pages in batches: ADR-0035.)
- **Skills name no product.** They say what the script needs, not which tool runs it.
- **Tried once** on Grok Build with the demo: 12 pages, written in 18 writes, in 13 model calls for the whole Publish. The one page compared with the helper's body matched it.

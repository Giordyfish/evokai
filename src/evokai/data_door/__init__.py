"""The data door: what a gateway shares with the AI apps of its people (``{base}/mcp/data``).

One MCP server for Claude, ChatGPT, Claude Code, Codex and any other MCP client. A person signs in
with their gateway key or through the browser (OAuth 2.1), and gets the tools and knowledge bases a
gateway's owner chose, as themselves: the gateway's rules hold for what comes back, and a tool that
changes data waits for a person's yes, which only a signed-in human can give
(``docs/data-door.md``).

- ``sharing``: what is shared, by whom, and what may never be;
- ``calls``: a call from start to end (limits, confirmation, the rules on the result, the record);
- ``server``: the MCP server and who may speak to it;
- ``oauth`` and ``pages``: the sign-in of the apps, and the few pages a person sees;
- ``store``: the rows.
"""

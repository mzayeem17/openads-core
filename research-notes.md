# Research notes

What each integration was built against, checked on 2026-12-06. Re-check before building a live connector.

## MCP

| Item | Version / finding | Source |
| --- | --- | --- |
| MCP Python SDK | `mcp==2.3.0`. `FastMCP` is now `mcp.server.mcpserver.MCPServer`; `mcp.server.fastmcp` raises on import. Types live in the separate `mcp_types` package. | https://py.sdk.modelcontextprotocol.io/v2/migration/#fastmcp-renamed-to-mcpserver |
| Tools | `MCPServer.add_tool(fn, name=, description=, annotations=ToolAnnotations(read_only_hint=..., destructive_hint=...))`. Sync tools run in a worker thread (`anyio.to_thread`). | SDK source `mcp/server/mcpserver/server.py` |
| Testing | `mcp.Client(server)` connects to an `MCPServer` in process, no subprocess needed. | SDK source `mcp/client/client.py` |
| Transports | `run("stdio")`, `run("streamable-http", host=, port=)`; SSE still present. | SDK source |
| Protocol | SDK negotiates 2025-11-25 and 2026-07-28 (`mcp_types._v2025_11_25`, `_v2026_07_28`). | SDK source |

Platform notes live with each product: `openads-gam/research-notes.md` and `openads-springserve/research-notes.md`.

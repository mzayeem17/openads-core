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

## Discrepancy reconciliation (P0.2)

| Item | Finding | Source |
| --- | --- | --- |
| Before comparing | Same date range and time zone, same line items, exclude unfilled impressions. Investigate while the campaign is live. | https://support.google.com/admanager/answer/6160380 |
| Expected gaps | < 2 % with the Campaign Manager 360 creative type; up to 20 % with third-party creatives; each extra third-party hop adds more. | same |
| Common causes | Creative / macro setup, impression counting methods and IVT filtering, geo definitions, latency, network failures, ad blockers, low volume, passbacks, third-party day/time targeting, third-party frequency caps, multi-use creatives. | same |
| Escalation | Daily reports from both sides, live or test page URL (or a Charles session for apps). | same |
| Industry tolerance | ±10 % is the usual contractual benchmark. | IAB / industry practice, e.g. https://www.adlibertas.com/impression-discrepancy/ |
| Counting standard | An impression needs the ad to have loaded and begun to render (IAB / MRC). Pre-fetched or pre-rendered traffic is not counted, which is one reason "served" counts exceed "rendered" ones. | https://www.iab.com/guidelines/ad-impression-measurement-guidelines-us-global/, MRC IVT addendum |
| Method | Compare the same thing, find where the gap starts (one creative or device → tag; one day → change; everywhere → counting or filtering), and hand off aligned reports, IDs, first affected date, test URL, checks done and what is unknown. Ad server as the denominator. | Author's article "When two ad reports disagree" |

## Yield reports, alerts and refresh (P0.7)

| Item | Finding | Source |
| --- | --- | --- |
| Refresh method | Judge refresh on page RPM (revenue ÷ page views × 1,000) with viewability, impressions per page view and page performance, on comparable traffic (placement, device, geo, period). A mixed result (RPM +10 %, viewability −16 pts) needs a look at where the extra impressions landed before expanding. Three checks: watch the page, match the Ad Manager declaration, keep a comparison. | Author's article "When does ad refresh actually help?" and the refresh project note (https://mzayeem17.github.io/zayeem/writing/when-ad-refresh-helps/) |
| Refresh declaration | Refreshing inventory must be declared in Ad Manager with the trigger type and minimum interval, matching what the page does; the declaration does not implement refresh. Undeclared or wrong declarations are a policy violation. | https://support.google.com/admanager/answer/6286179 |
| Reporting a key-value in GAM | REST `ReportDefinition.customDimensionKeyIds[]` + `CUSTOM_DIMENSION_n_VALUE`; the key must be reportable as a custom dimension. | https://developers.google.com/ad-manager/api/reference/rest/v1/networks.reports |
| Slack | Incoming webhook: POST JSON `{"text": ...}` (blocks optional) to the secret webhook URL; keep the URL out of version control. | https://docs.slack.dev/messaging/sending-messages-using-incoming-webhooks |
| Email | Python `smtplib` with STARTTLS (port 587) or SSL (465); credentials from the environment only. | https://docs.python.org/3/library/smtplib.html |
| MCP prompts | `MCPServer.prompt()` registers prompts (*Morning revenue check*, *Weekly partner review*) as the design doc asks. | SDK source `mcp/server/mcpserver/server.py` |

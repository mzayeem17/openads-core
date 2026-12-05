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

## Google Ad Manager

| Item | Finding | Source |
| --- | --- | --- |
| REST API | "Ad Manager API (Beta)", major version `v1`; in-place backward-compatible releases; clients must ignore unknown fields. Money fields use `{currencyCode, units, nanos}` alongside deprecated `*Micros`. | https://developers.google.com/ad-manager/api/beta/versioning |
| REST coverage | Still missing some SOAP services (e.g. forecasting, some line-item writes); see the community discussion. Use SOAP only for those gaps. | https://github.com/googleapis/googleapis/discussions/912 |
| SOAP API | Latest `v202608` (sunset Aug 2027). `v202605` sunsets May 2027; `v202602` deprecated Nov 2026. Build against `v202608`. | https://developers.google.com/ad-manager/api/soap/deprecation |

## SpringServe

| Item | Finding | Source |
| --- | --- | --- |
| Auth | `POST /api/v0/auth` (email + password) → token in `Authorization` header; 2-hour expiry. | https://springserve.atlassian.net/wiki/spaces/SSD/pages/1573617663/API+-+Getting+Started |
| Reporting | `POST /api/v0/report`, sync or `async: "true"` + poll with `report_id` every 5 s. 20,000 rows/page (`page` param, stop on empty page); 500k rows max. Page updated Nov 5, 2025. | https://springserve.atlassian.net/wiki/spaces/SSD/pages/1588035603/Reporting+API |
| Time zone | Reports default to **America/New_York**; pass `timezone` explicitly. | same |
| Rates | Older responses give rates as percents (`fill_rate: 13.66`), newer as fractions (`0.18574`). The connector must normalise to fractions. | same |
| Dimensions | supply_tag_id, demand_tag_id, supply/demand_partner_id, supply_router_id, country, device_id (7 = CTV), app_bundle, vast_error_code, pod_settings, key:my_key, content_* … Domain dimensions only with `date_range` Today / Yesterday / Last 7 Days. Some dimensions are mutually exclusive (key-values vs adomain/content). | same |
| Metrics | revenue, cost, impressions, total_requests, opportunities, fill_rate, opportunity_fill_rate, bids, wins, win_rate, timeouts, timeout_rate, errors, error_rate, pod_time_requested/filled, pod_slot_requests, pod_slots_returned, IVT rates … | same |
| Rate limits | 240 requests/min per account; 10/min on the reporting endpoint; **3/min on reports by domain or app bundle** (new vs the design doc). | API - Getting Started (updated Jun 11) |
| Auth response | `{"token": "...", "expiration": "2026-01-01T12:00:00.0Z"}`; header is `Authorization: <token>` (no "Bearer"). | API - Getting Started |
| Objects | `GET /api/v0/{supply_tags,demand_tags,demand_partners,supply_partners,supply_routers,campaigns}`; 50 per page by default, `per` and `page` params. Supply tag edits use `PATCH /api/v0/supply_tags/<id>`; demand tags `PUT /api/v0/demand_tags/<id>`. | https://springserve.atlassian.net/wiki/spaces/SSD/pages/1623818239/Pagination+API |
| Supply tag fields | `demand_tag_priorities: [{demand_tag_id, tier, priority}]` (tier defaults to 1), `pod: {max_duration, ad_slots: [...]}`, `rate`, `supply_partner_id`, `active`. | https://springserve.atlassian.net/wiki/spaces/SSD/pages/1588035579/Supply+Tag+API |
| Demand tag fields | `rate` (string), `demand_partner_id`, `demand_class`, `format`, `timeout` (ms), `vast_endpoint_url`, `campaign_id`, budget and frequency-cap fields, `demand_tag_priorities: [{supply_tag_id, tier, priority}]`. | https://springserve.atlassian.net/wiki/spaces/SSD/pages/1588035581/Demand+Tag+API |
| Changelog | **`GET /api/v1/changelogs`** (v1). Params: `time` (today, yesterday, last_7_days, last_30_days, last_year), `user=exclude_system_updates`, `versioned_type` (SupplyTag, DemandTag, Pod, …), `change_type`. Paginated `{results, total_pages}`; each result has `versioned_type`, `versioned_id`, `description`, `change_type`, `updated_at`, `user{email}`. | https://springserve.atlassian.net/wiki/spaces/SSD/pages/4047339521/Changelog+API |

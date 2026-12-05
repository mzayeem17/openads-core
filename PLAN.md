# Plan — OpenAds core

## 2026-12-06: split into three repos

At the author's request, OpenAds is now three private repos, so each product's name says which platform it is for:

| Repo | Package | What |
| --- | --- | --- |
| `openads-core` | `openads_core` | Shared library: model, connector interface, demo world, write guard, cache, analysis, shared tools, product kit (server + CLI) |
| `openads-gam` | `openads_gam` | OpenAds GAM: end-to-end Google Ad Manager (reporting, order / line-item creation, trafficking QA, pacing, yield, demand channel and partner analysis) |
| `openads-springserve` | `openads_springserve` | OpenAds SpringServe: live SpringServe connector and the SpringServe Copilot tools |

The products depend on `openads-core` from git (a pinned commit). Each product picks `demo` or `live` mode from `<PRODUCT>_MODE`.

## History (before the split)

Covers build step 1 (Foundation) and the first features, built in one repo before the split. SpringServe and GAM sections now continue in their own repos.

## Foundation

| Piece | Module | Notes |
| --- | --- | --- |
| Unified data model | `openads_core/model.py` | `Money`, `Platform`, `EntityType`, `Entity`, `MetricRow`, `ReportQuery`, `ChangeEvent`. Rates are fractions; money is `{amount, currency}`; dates ISO 8601, time zone stated on every report. |
| Connector interface | `openads_core/connectors/base.py` | `Connector` ABC: `report`, `entities`, `entity`, `changes`, `preview_write`, `apply_write`. Tools only talk to this. |
| Demo connector | `openads_core/connectors/demo/` | Deterministic synthetic dataset: 90 days, display + video + CTV, three fictional publishers, GAM and SpringServe views, hourly drill-down, planted scenarios listed in `docs/demo-dataset.md`. Sample IO CSV and DSP report CSV for later tools. |
| Registry | `openads_core/connectors/registry.py` | Picks demo or live connectors from env. Live connectors are stubs until credentials exist. |
| Cache + rate limit | `openads_core/cache.py` | SQLite report cache with TTL; sliding-window limiter per bucket (SpringServe 240/min, 10/min reports). |
| Write guard | `openads_core/guard.py` | Off unless `OPENADS_ENABLE_WRITES=1`; dry-run diff by default; HMAC confirm token bound to the exact action, 10-minute expiry, single use; JSONL audit log. |
| Profiles | `openads_core/profiles.py` | `all`, `adops`, `yield`, `troubleshoot`; the server registers only the profile's tools. |
| Server + CLI | `openads_core/server.py`, `openads_core/cli.py` | `openads serve --profile yield --transport stdio`. Foundation tools: `list_accounts`, `inventory_tree`, `find_campaign`, `get_entity`, `run_report`, `revenue_summary`, `change_history`, `pause_or_resume`. |

## Test plan

- Model: derived rates, money arithmetic, validation of bad input.
- Demo data: determinism (same seed → same rows), 90-day span, every planted scenario detectable from raw rows.
- Cache / limiter: hits, expiry, window blocking with a fake clock.
- Guard: blocked when disabled, dry-run default, token required, token tied to action, expiry, single use, audit line written.
- Profiles: each profile exposes exactly its tools (via in-process `mcp.Client`).
- Tools: end to end through `mcp.Client` against the demo connector.

## Open questions

- Repo names on GitHub (asked before the first push).
- Live GAM / SpringServe credentials (optional; demo works without).

## P0.5 SpringServe Copilot

| Sub-point (01-brainstorm) | Built as | Notes |
| --- | --- | --- |
| 1. Natural-language reporting on any SpringServe dimension or metric | `ss_report` tool + `Connector.native_report` | Takes SpringServe's own dimension and metric names; the model maps the user's words to them. Demo maps names onto unified data; live passes them through. |
| 2. Supply → demand map | `ss_supply_demand_map` | From supply tags' `demand_tag_priorities`, with partner, rate, status, and last-7-day fill and revenue per tag. |
| 3. Demand partner scorecard | `ss_demand_scorecard` | Bid, win, timeout, error and fill rates plus revenue per demand request, by partner or demand tag; flags outliers vs the account median. |
| 4. Router and pod health | `ss_pod_performance` | Pod time fill, slot fill and returned rate per supply tag and router; flags weak pods. Plus `ss_vast_errors` (codes with meaning and usual fix). |
| 5. Cache reports locally within 10/min | live `SpringServeConnector` | Token auth with refresh, pagination, async reports with 5 s polling, SQLite cache, limiter (240/min, 10/min reports, 3/min domain/bundle reports), percent → fraction, explicit time zone. Tested against a mock SpringServe API; live tests opt-in. |

## P0.1 Revenue Drop Detective

| Sub-point | Built as | Notes |
| --- | --- | --- |
| 1. Daily baseline, rolling 28 days, weekday-aware | `analysis/baseline.py` | Expected = mean of the same weekday over the prior 4 weeks; spread from 28 days of residuals, floored at 3 %. |
| 2. Anomaly flags on revenue, requests, fill, eCPM | `detect_anomalies` | Any slice of site, ad unit, partner, country, device. |
| 3. Revenue bridge | `analysis/bridge.py`, `revenue_bridge` | Log-mean (LMDI) split of the revenue change into requests, fill and eCPM effects; parts add up exactly. |
| 4. Drill-down to where and when it started | `analysis/drill.py` | Greedy drill through dimensions by share of the change explained, then hourly vs the baseline to find the first hour. |
| 5. Cross-check change history | `analysis/causes.py` | Changes from 24 h before to the end of the day, scored by time before the start hour and overlap with the affected slice. |
| 6. Checklist of outside causes | `analysis/causes.py` | Limited ads, policy, CMP/consent, ads.txt; each marked likely / less likely from the evidence, with how to check. |
| 7. Slack-ready verdict + evidence table | `diagnose_revenue_drop` | `verdict`, `slack_markdown`, and structured evidence. |

As built (2026-12-06):
- The drill picks the split whose top slice is most *concentrated* (share of the gap minus share of expected revenue), so a slice that is down only in line with its size is not chosen.
- The tool diagnoses every connected platform. Drops that started on the day asked about come first; older drops are reported with their real start. The start is found by walking back days, then checking the evening before.
- Tools: `diagnose_revenue_drop`, `revenue_bridge`, `detect_anomalies` (yield + troubleshoot profiles).

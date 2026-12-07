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

## P0.2 Discrepancy Reconciler

Lives in core, so OpenAds GAM and OpenAds SpringServe both get it as a shared tool.

| Sub-point | Built as | Notes |
| --- | --- | --- |
| 1. Import GAM / SpringServe reports plus DSP, SSP or 3rd-party (CM360, IAS, DV) CSVs | `reconcile/importer.py` | CSV or TSV, delimiter sniffed. Columns are matched by common names (date, ID, name, device, country, impressions, clicks, spend or revenue, viewable, IVT). Dates in ISO, US or EU format; numbers with `$`, commas or `%`; device names normalised. The ad-server side comes from the connector, or from a second CSV for offline use. |
| 2. Map line items, deals, tags by ID or fuzzy name | `reconcile/match.py` | Exact ID first, then an ID embedded in a longer string, then normalised-name similarity (≥ 0.8). Each match states its method and confidence; unmatched rows on both sides are listed. |
| 3. Discrepancy % per campaign, day, device, geo vs a threshold | `reconcile/compare.py` | Gap = (ad server − partner) / ad server, so the ad server is the denominator (as in the author's article). Rows below a minimum volume are marked "low volume", not flagged. |
| 4. Likely-cause hints | `reconcile/causes.py` | Time zone (daily gaps that cancel, fitted hour offset), counting method (gap concentrated in one device, steady by day), IVT filtering (partner IVT column, or a steady small gap everywhere), viewability counting (partner ≈ our viewable impressions), sudden change on one day (with change history for the entity), low volume, pricing (spend gap ≠ impression gap), missing days. Each hint has evidence, confidence and how to check it. |
| 5. Monthly billing view and clawback risk | `reconcile/billing.py` | Per partner and month: ad-server vs partner counts and revenue, the billable amount under the terms (`ad_server`, `partner`, or `ad_server_within_tolerance`), and clawback risk = invoiced − payable. |
| 6. Escalation note | `reconcile/escalation.py` | Markdown for email or a ticket: aligned daily counts, the isolated gap (where and since when), reproducible steps, checks already done, and what is still unknown. |

Tools: `reconcile_delivery` (adops, troubleshoot, yield) and `reconcile_billing` (adops, yield). The report argument takes CSV text, a file path, or `demo:<sample>`.

Demo samples move to core (`connectors/demo/samples.py`) so both products share them:
- `dsp_report.csv` (GAM, unchanged): li-5301 mobile counted 22 % lower (rendered vs served); li-5002 dates shifted by the UTC / New York offset.
- `ssp_partner_report.csv` (SpringServe, new): Bluefin Exchange removes ~12 % SIVT on dt-8002 (IVT column present); one row for a deal that does not exist.
- `verification_report.csv` (SpringServe, new, 3rd-party style with names only): Adatum Video tracker lost from day −6, so the vendor counts ~55 % from then on.

Tests: importer formats and synonyms, matching (ID, embedded ID, fuzzy, unmatched), compare maths and thresholds, each cause detector on synthetic series plus a negative case, billing terms, escalation note content, every planted sample found end to end through `mcp.Client`.

## P0.7 Yield Reports and Alerts

Lives in core (`openads_core/reports/`), so both products get it as shared tools.

| Sub-point | Built as | Notes |
| --- | --- | --- |
| 1. Morning summary: yesterday vs last week, top movers, partner mix shift | `reports/summary.py`, tool `morning_summary` | Yesterday vs the same weekday last week, and vs the 4-week weekday baseline. Revenue bridge (requests, fill, eCPM). Top movers by site, ad unit, demand partner and device, ranked by revenue change. Partner mix shift in share points. Anomalies from the baseline. A Slack-ready text. |
| 2. Weekly partner review and monthly publisher scorecard | `reports/review.py`, tools `weekly_partner_review`, `publisher_scorecard` | Weekly: per demand partner, last 7 days vs the 7 before: revenue, share, eCPM, fill or win rate, bid, timeout and error rates, flags and one action each. Monthly: per site, month vs the month before: revenue, RPM, eCPM, fill, viewability, top partners, a grade and what moved it. |
| 3. Alerts to Slack or email when a metric breaks its baseline | `reports/alerts.py`, tool `run_alerts`, CLI `alerts` | Rules (TOML file or built-in defaults): metric, optional split, condition (`baseline` z-score, `change` vs last week, `below` / `above` a value), direction, minimum volume. Evaluated on one day. Dedupe state in `OPENADS_HOME/alerts_state.json`. Delivery: Slack incoming webhook (`OPENADS_SLACK_WEBHOOK_URL`) and SMTP email (`OPENADS_SMTP_*`). Sending is opt-in (`send=true`); the default returns the message for review. |
| 4. Ad refresh and lazy-load impact view | `reports/refresh.py`, tool `refresh_impact` | The author's method: judge on **page RPM** (revenue ÷ page views × 1,000) with viewability, impressions per page view and eCPM, against a control or a before period. Input: a CSV (control vs test, before vs after, or per refresh count) or, for lazy-load, ad units and a change date from the connector. Verdict: helps / mixed / hurts, the per-refresh breakdown, and the three rollout checks (watch the page, match the Ad Manager declaration, keep a comparison). |

Demo: the morning summary and alerts find the planted `adx_mobile_fill_drop` (yesterday) and the Fabrikam VAST error spike. Two refresh samples: `demo:refresh_test` (control vs a 30-second refresh group, RPM up and viewability down: mixed) and `demo:lazy_load_test` (before vs after lazy-load on mobile article units: fewer requests, higher viewability and eCPM, RPM up: helps).

Live notes: GAM can report a refresh key-value through REST `customDimensionKeyIds` once the key is set as a reportable custom dimension; until a product maps that, refresh data comes in as a CSV. Page views are not in ad-server data; without them the tool uses ad requests per unit as the denominator and says so.

Tests: summary movers and mix shift on the demo, partner review flags, scorecard grades, every alert condition plus dedupe, Slack and email delivery against fakes (no network), refresh verdicts on each sample and on edge cases, MCP prompts and profiles.

As built (2026-12-06):
- One report per dimension over 28 days feeds both "vs last week" and "vs the usual weekday", so a morning summary is five reports per platform (within SpringServe's 10 per minute).
- Alerts skip slices under 2 % of usual revenue or 1,000 requests, so a tiny partner's noise does not page anyone. Severity is high when z ≥ 5, the change is ≥ 30 %, or a rate is 1.5× past its line.
- Sending is a separate, explicit step (`send=true` / `--send`); those two tools are marked as not read-only and open-world in their MCP annotations. The Slack URL must be a Slack webhook host.
- The publisher scorecard compares revenue per day, so months of different length are fair.

## P0.6 Floor and Pricing Lab

Lives in core (`analysis/floors.py`, `tools/floors.py`), so both products get it as shared `yield` tools. The pricing-rule audit is per product (`gam_pricing_rules_review` in OpenAds GAM, `ss_floor_audit` in OpenAds SpringServe).

| Sub-point | Built as | Notes |
| --- | --- | --- |
| 1. Bid landscape by price band from GAM and SpringServe reports | `floor_landscape` | Impressions and revenue per price band, and the share a floor at each band edge would cut. From a bid-range export (CSV) when given; otherwise estimated from each demand source's average eCPM, and marked as an estimate. |
| 2. Break-even fill calculator for any floor change | `floor_breakeven` | break-even fill = current fill × current eCPM ÷ new eCPM (75% at 2.00 → 2.40 gives 62.5%). Pure arithmetic. |
| 3. Simulates a new floor's effect on revenue before you change it | `floor_simulate` | Replays the period with the new floor: revenue, fill, eCPM, break-even fill, and the range between no buyer and every buyer moving their bid. Raising and lowering. Reads the floor from the pricing rule or supply tag. |
| 4. Before/after test tracker so a floor change is judged on revenue, not eCPM | `floor_test_review` | Finds the floor change in the change history (or takes a date), compares the same weekdays before and after on revenue per 1,000 requests, takes the rest of the account's move out as a control, and says keep / roll back / too early / no clear effect. |
| 5. Unified pricing rule and SpringServe floor audit | per product | See above. |

As built (2026-12-07):
- The estimate gives each demand source a lognormal "natural" price curve; impressions that would price under the floor are taken to clear at the floor. `rebid_share` (default 0.5) is the share of buyers that follow the floor. Replaying the two weeks before the planted floor raise (pr-401, 6.00 → 9.00) with the defaults gives about −18% revenue and 31% fill; the planted change cost −21% per request and left fill at 31%.
- When the floor changed inside the default window, the window starts the day after.
- Demand sources that clear at or under the floor on average are treated as not bound by it, and the result says so.
- Direct and house demand is left out of the price curve (a floor does not price it) but stays in fill and revenue.

Tests: the maths on hand-made sources and a bid report, every tool on the demo world, scope and input errors, profiles.

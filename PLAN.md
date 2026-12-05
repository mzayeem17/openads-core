# Plan — OpenAds core

Covers build step 1 (Foundation). Later steps (P0.1–P0.7) append their own sections here.

## Foundation

| Piece | Module | Notes |
| --- | --- | --- |
| Unified data model | `openads/model.py` | `Money`, `Platform`, `EntityType`, `Entity`, `MetricRow`, `ReportQuery`, `ChangeEvent`. Rates are fractions; money is `{amount, currency}`; dates ISO 8601, time zone stated on every report. |
| Connector interface | `openads/connectors/base.py` | `Connector` ABC: `report`, `entities`, `entity`, `changes`, `preview_write`, `apply_write`. Tools only talk to this. |
| Demo connector | `openads/connectors/demo/` | Deterministic synthetic dataset: 90 days, display + video + CTV, three fictional publishers, GAM and SpringServe views, hourly drill-down, planted scenarios listed in `docs/demo-dataset.md`. Sample IO CSV and DSP report CSV for later tools. |
| Registry | `openads/connectors/registry.py` | Picks demo or live connectors from env. Live connectors are stubs until credentials exist. |
| Cache + rate limit | `openads/cache.py` | SQLite report cache with TTL; sliding-window limiter per bucket (SpringServe 240/min, 10/min reports). |
| Write guard | `openads/guard.py` | Off unless `OPENADS_ENABLE_WRITES=1`; dry-run diff by default; HMAC confirm token bound to the exact action, 10-minute expiry, single use; JSONL audit log. |
| Profiles | `openads/profiles.py` | `all`, `adops`, `yield`, `troubleshoot`; the server registers only the profile's tools. |
| Server + CLI | `openads/server.py`, `openads/cli.py` | `openads serve --profile yield --transport stdio`. Foundation tools: `list_accounts`, `inventory_tree`, `find_campaign`, `get_entity`, `run_report`, `revenue_summary`, `change_history`, `pause_or_resume`. |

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

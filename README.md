# OpenAds core

[![CI](https://github.com/mzayeem17/openads-core/actions/workflows/ci.yml/badge.svg)](https://github.com/mzayeem17/openads-core/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)

**The engine behind the OpenAds ad ops tools: one data model, a guard that keeps writes safe, a synthetic demo publisher, and the revenue, discrepancy, floor and reporting analysis the products share.**

![OpenAds core](docs/social-preview.png)

Part of **OpenAds by Zayeem**, open-source tools for ad ops, yield and ad troubleshooting: [OpenAds GAM](https://github.com/mzayeem17/openads-gam) · [OpenAds SpringServe](https://github.com/mzayeem17/openads-springserve) · [OpenAds Buy Side](https://github.com/mzayeem17/openads-buyside) · [vast-inspector](https://github.com/mzayeem17/vast-inspector) · [adstxt-manager](https://github.com/mzayeem17/adstxt-manager) · [schain-validator](https://github.com/mzayeem17/schain-validator) · [ad-debugger-extension](https://github.com/mzayeem17/ad-debugger-extension) · [inapp-ad-debugger](https://github.com/mzayeem17/inapp-ad-debugger) · [creative-safety-scanner](https://github.com/mzayeem17/creative-safety-scanner)

> v0.1.2 · A library with no server of its own. To use OpenAds from Claude, install [OpenAds GAM](https://github.com/mzayeem17/openads-gam), [OpenAds SpringServe](https://github.com/mzayeem17/openads-springserve) or [OpenAds Buy Side](https://github.com/mzayeem17/openads-buyside).

## Why this exists

Every ad platform reports in its own shape: different metric names, money formats, time zones and rate limits. An analysis written for one platform has to be written again for the next, and every tool that can change an ad server needs its own safety checks.

OpenAds core solves that once. A platform is described by a small connector; the analysis, the safety rules and the MCP server come with it. That is why the OpenAds products answer the same questions in the same way.

## Who it is for

- **Developers building ad ops tools or MCP servers** for an ad server, SSP or DSP who do not want to rewrite the analysis and safety layer.
- **Contributors to OpenAds** adding a platform or a tool.
- **Ad ops teams** do not need this repo directly: install one of the products above.

## What you get

- **One data model.** Money is always an amount with a currency, rates are fractions, dates carry a time zone.
- **Safe writes.** Changes are off by default, previewed as a diff, and applied only with a single-use confirm token. Every applied change is logged.
- **Analysis that explains.** Revenue bridges, weekday baselines and anomalies, drill-down to where a change started, discrepancy matching, floor simulation, scorecards and alerts.
- **A demo world.** 90 days of synthetic display, video and CTV data with planted problems, so every tool can be tried with no account.
- **A product kit.** Declare a name, connectors and tools; core builds the MCP server, persona profiles and command line.

## Install

```bash
pip install openads-core      # or: uv add openads-core
```

It is on [PyPI](https://pypi.org/project/openads-core/) and needs Python 3.11 or newer.

## What is in here

| Piece | Module | What it does |
| --- | --- | --- |
| Data model | `openads_core.model` | `Money {amount, currency}`, `MetricRow` (rates are fractions), `ReportQuery`, `Entity`, `ChangeEvent`, `WriteAction` |
| Connector interface | `openads_core.connectors.base` | What a platform connector implements: `report`, `entities`, `changes`, `preview_write`, `apply_write` |
| Demo world | `openads_core.connectors.demo` | 90 days of synthetic GAM and SpringServe data for a fictional publisher group, with planted problems ([docs/demo-dataset.md](docs/demo-dataset.md)) |
| Write guard | `openads_core.guard` | Writes off by default; dry-run diff; single-use confirm token tied to the exact change; audit log |
| Cache + rate limits | `openads_core.cache` | SQLite report cache; sliding-window rate limiter |
| Revenue analysis | `openads_core.analysis` | Weekday baseline and anomalies, revenue bridge (requests × fill × eCPM), drill-down to where and when a change started, change-history scoring, outside-cause checklist, VAST error codes |
| Discrepancy reconciliation | `openads_core.reconcile` | Reads DSP / SSP / CM360 / IAS / DV CSVs (column synonyms, preambles, totals, US or EU dates), matches rows to line items / deals / tags by ID or fuzzy name, gap per item × day × device × country, likely-cause hints, monthly billing and clawback view, escalation note |
| Yield reports and alerts | `openads_core.reports` | Morning summary (yesterday vs last week and the usual weekday, bridge, top movers, partner mix shift), weekly partner review, monthly publisher scorecard, alert rules with Slack / email delivery and dedupe, ad refresh and lazy-load impact on page RPM |
| Shared tools | `openads_core.tools` | `list_accounts`, `inventory_tree`, `targeting_lookup`, `find_campaign`, `pause_or_resume`, `run_report`, `revenue_summary`, `change_history`, `diagnose_revenue_drop`, `revenue_bridge`, `detect_anomalies`, `reconcile_delivery`, `reconcile_billing`, `morning_summary`, `weekly_partner_review`, `publisher_scorecard`, `run_alerts`, `refresh_impact`, `floor_breakeven`, `floor_landscape`, `floor_simulate`, `floor_test_review`; MCP prompts *Morning revenue check*, *Weekly partner review*, *Monthly publisher scorecard* |
| Product kit | `openads_core.product`, `server`, `cli` | A product declares its name, connectors and tools; core builds the MCP server, persona profiles and command line (`serve`, `tools`, `call`, `morning`, `alerts`) |

## Build a product on it

```python
from openads_core.cli import make_cli
from openads_core.connectors.demo.connector import demo_connectors
from openads_core.model import Platform
from openads_core.product import Product

PRODUCT = Product(
    name="openads-example",
    title="OpenAds Example",
    version="0.1.0",
    platforms=(Platform.GAM,),
    env_prefix="OPENADS_EXAMPLE",  # reads OPENADS_EXAMPLE_MODE=demo|live
    instructions="What this server is for.",
    connectors={"demo": demo_connectors(Platform.GAM)},
    tools=(my_tools.build,),  # your own tools; the shared ones are added
)
app = make_cli(PRODUCT)  # serve / tools / call
```

## Conventions

Money is always `{amount, currency}`. Rates are fractions (`0.25` = 25 %). Every report states its time zone. Every tool result starts with a `verdict`, then the evidence, then any `assumptions`.

## Safety

- **Read-only by default.** Write tools only preview unless `OPENADS_ENABLE_WRITES=1`.
- **Dry run first.** A write returns a diff and a `confirm_token`. Applying needs a second call with that token, which is tied to that exact change, expires in 10 minutes and works once.
- **Audit log.** Every applied write is appended to `~/.openads/audit.jsonl`.
- **No telemetry.** Credentials stay in your environment or a git-ignored `.env`.

## Development

```bash
git clone https://github.com/mzayeem17/openads-core.git
cd openads-core
uv sync
uv run pytest --cov
uv run ruff check . && uv run ruff format --check .
uv run mypy src
```

See [CONTRIBUTING.md](CONTRIBUTING.md). Never commit real client data or credentials.

## Feedback

If you are building on core and something is missing, please [open an issue](https://github.com/mzayeem17/openads-core/issues). A star helps other ad ops teams find the project.

## License

MIT — see [LICENSE](LICENSE). OpenAds by Zayeem · © 2026 Mohttashim Zayeem Chekan.

[OpenAds GAM]: https://github.com/mzayeem17/openads-gam
[OpenAds SpringServe]: https://github.com/mzayeem17/openads-springserve

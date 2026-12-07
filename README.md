# OpenAds core

**The shared library behind [OpenAds GAM] and [OpenAds SpringServe]: one data model, one write guard, one demo world, and the revenue analysis both products use.**

*OpenAds by Zayeem.*

> Status: v0.1.0. This repo has no server of its own. Install **OpenAds GAM** or **OpenAds SpringServe** to use it from Claude.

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
uv sync
uv run pytest --cov
uv run ruff check . && uv run ruff format --check .
uv run mypy src
```

See [CONTRIBUTING.md](CONTRIBUTING.md). Never commit real client data or credentials.

## License

MIT — see [LICENSE](LICENSE). OpenAds by Zayeem · © 2026 Mohttashim Zayeem Chekan.

[OpenAds GAM]: https://github.com/mzayeem17/openads-gam
[OpenAds SpringServe]: https://github.com/mzayeem17/openads-springserve

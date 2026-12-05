# OpenAds

**An MCP server that answers ad-ops questions across Google Ad Manager and SpringServe — display, video and CTV — with a verdict first and the evidence behind it.**

> Status: early development (v0.1 in progress). Demo mode works today. A live SpringServe connector is in (read-only reporting and objects); the live GAM connector is next.

Ask Claude "why did revenue drop yesterday?" or "pause that line item" and OpenAds does the ad-ops work: it pulls the right report, compares it with a sensible baseline, checks change history, and tells you what happened. Writes are off by default, always dry-run first, and need a confirm token.

## 60-second quick start (demo mode, no credentials)

Needs [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/mzayeem17/openads.git
cd openads
uv sync
uv run openads call revenue_summary '{"compare": "previous_week"}'
```

You get something like:

```
"verdict": "Revenue 2026-12-05: 34,828.96 USD (-8.6% vs the same days a week earlier). Fill 60.6% (-10.3 pts), eCPM 5.77 USD (+5.7%)."
```

The numbers are synthetic: a fictional publisher group with planted problems for the tools to find (see [docs/demo-dataset.md](docs/demo-dataset.md)).

### Use it from Claude Code

```bash
claude mcp add openads -- uv run --directory /absolute/path/to/openads openads serve
```

### Use it from Claude Desktop

Add this to `claude_desktop_config.json` (Settings → Developer → Edit Config), then restart Claude Desktop:

```json
{
  "mcpServers": {
    "openads": {
      "command": "uv",
      "args": ["run", "--directory", "/absolute/path/to/openads", "openads", "serve"]
    }
  }
}
```

Then ask: *"Why did revenue drop yesterday?"* In demo mode it finds the planted drop: Google Ad Exchange on mobile at acme-news from 11:00, 20 minutes after a targeting change on the AdX line item.

## What it does today

| Tool | Profile | What it does |
| --- | --- | --- |
| `list_accounts` | all | Connected GAM networks and SpringServe accounts |
| `inventory_tree` | all | Sites → ad units / supply tags, pods, supply routers |
| `targeting_lookup` | all | Key-values, countries, devices, sizes in use |
| `find_campaign` | adops, troubleshoot | Typo-tolerant search for orders, line items, demand tags, creatives |
| `get_line_item` / `ss_get_demand_tag` | adops, troubleshoot | Full settings with creatives |
| `revenue_summary` | yield, troubleshoot | Revenue, fill, eCPM, RPM with period-over-period or week-over-week change |
| `run_report` | yield, troubleshoot | Any dimensions and filters, daily or hourly — the escape hatch |
| `change_history` | yield, troubleshoot | What changed, when, by whom |
| `pause_or_resume` | adops | **Write, guarded.** Pause / resume a line item or demand tag |
| `ss_update_demand_priorities` | adops | **Write, guarded.** Reorder a SpringServe waterfall without dropping tags |
| `diagnose_revenue_drop` | yield, troubleshoot | **Revenue Drop Detective.** Verdict, revenue bridge, where the drop is (site → partner → device …), the hour it started, the change that lines up, outside causes to check, and a Slack-ready summary |
| `revenue_bridge` | yield, troubleshoot | Splits a revenue change into request, fill and eCPM effects that add up exactly, optionally per slice |
| `detect_anomalies` | yield, troubleshoot | Revenue, requests, fill or eCPM outside the normal range for that weekday, per slice |
| `ss_report` | yield, troubleshoot | SpringServe report in SpringServe's own dimension and metric names (rates as fractions) |
| `ss_supply_demand_map` | adops, troubleshoot | Which demand tags sit on which supply tags (tier, priority) with recent performance; flags paused, orphaned and idle tags |
| `ss_demand_scorecard` | yield, troubleshoot | Bid, win, timeout, error and fill rates per partner or demand tag, outliers vs the account median, revenue at risk |
| `ss_pod_performance` | yield, troubleshoot | CTV pod-time fill, slot fill and returned rate per supply tag and supply router |
| `ss_vast_errors` | troubleshoot | VAST error codes by demand tag, with meaning, usual cause and fix |

Coming next (see `PLAN.md`): Campaign Launch QA against an IO, Discrepancy Reconciler, Delivery Doctor, Floor Lab, morning reports and alerts.

### Persona profiles

Expose only what a role needs, so the model is not choosing from every tool:

```bash
uv run openads tools --profile yield        # list them
uv run openads serve --profile troubleshoot # serve them
```

Profiles: `all` (default), `adops`, `yield`, `troubleshoot`.

## Safety

- **Read-only by default.** Write tools only preview unless the server runs with `OPENADS_ENABLE_WRITES=1`.
- **Dry run first.** A write returns a diff and a `confirm_token`. Applying needs a second call with that token, which is tied to that exact change, expires in 10 minutes, and works once.
- **Audit log.** Every applied write is appended to `~/.openads/audit.jsonl`.
- **No telemetry.** Credentials stay in your environment or a git-ignored `.env`.

## Conventions

Money is always `{amount, currency}`. Rates are fractions (`0.25` = 25 %). Every report states its time zone. Every tool result starts with a `verdict`, then the evidence, then any `assumptions`.

## Command line

```bash
uv run openads --version
uv run openads tools [--profile yield]
uv run openads call <tool> '<json args>'
uv run openads serve [--profile adops] [--transport stdio|http] [--port 8765]
uv run openads demo export ./openads-demo   # sample IO and DSP report CSVs
```

## Live accounts

Copy `.env.example` to `.env` (it is git-ignored) and fill in what you have. Demo mode keeps working without any of it.

**SpringServe.** Create a **read-only** API user in SpringServe, then:

```bash
OPENADS_CONNECTORS=springserve      # or demo,springserve to keep the demo too
SPRINGSERVE_EMAIL=api-user@your-company.example
SPRINGSERVE_PASSWORD=...
SPRINGSERVE_ACCOUNT_NAME=My SpringServe   # optional label
SPRINGSERVE_TIMEZONE=America/New_York     # report time zone (SpringServe's default)
```

OpenAds keeps under SpringServe's limits on its own: 240 requests/min per account, 10 report calls/min, 3/min for domain or app-bundle reports. Reports are cached in `~/.openads/cache.sqlite` (15 minutes for recent days, 6 hours for older ones), and large reports run asynchronously and are paged. Domain and app-bundle dimensions only work for Today, Yesterday or the last 7 days — a SpringServe rule.

**Google Ad Manager.** Not built yet.

## Development

```bash
uv sync
uv run pytest --cov
uv run ruff check . && uv run ruff format --check .
uv run mypy src
```

See [CONTRIBUTING.md](CONTRIBUTING.md). Never commit real client data or credentials.

## Limitations

- The live GAM connector is not built yet.
- The live SpringServe connector is tested against a mock of the API, not yet against a real account; run `uv run pytest -m live` with credentials in `.env` to check yours.
- SpringServe writes (pause, reorder) work in demo mode only for now.
- Hourly reports are limited to 7 days.
- Revenue Drop Detective needs at least 4 weeks of history for a full baseline; with less it uses what there is. Outside causes (limited ads, policy, consent, ads.txt) are judged from the shape of the drop, not checked against Google or the CMP.

## License

MIT — see [LICENSE](LICENSE).

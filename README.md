# OpenAds

**An MCP server that answers ad-ops questions across Google Ad Manager and SpringServe — display, video and CTV — with a verdict first and the evidence behind it.**

> Status: early development (v0.1 in progress). Demo mode works today; live GAM and SpringServe connectors are next.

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

Then ask: *"Using OpenAds, how did revenue do yesterday compared with last week? What changed?"*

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

Coming next (see `PLAN.md`): Revenue Drop Detective, SpringServe Copilot (partner scorecard, pod health), Campaign Launch QA against an IO, Discrepancy Reconciler, Delivery Doctor, Floor Lab, morning reports and alerts.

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

Not available yet. When the connectors land, copy `.env.example` to `.env` and fill in a GAM service account and a **read-only** SpringServe API user. Demo mode will keep working without them.

## Development

```bash
uv sync
uv run pytest --cov
uv run ruff check . && uv run ruff format --check .
uv run mypy src
```

See [CONTRIBUTING.md](CONTRIBUTING.md). Never commit real client data or credentials.

## Limitations

- Live GAM and SpringServe connectors are not built yet; only demo mode works.
- Hourly reports are limited to 7 days.
- Analysis tools (anomalies, revenue bridge, diagnoses) are not in this release yet.

## License

MIT — see [LICENSE](LICENSE).

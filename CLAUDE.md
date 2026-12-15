# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

`openads-core` is the shared library behind OpenAds GAM, OpenAds SpringServe and OpenAds Buy Side. It has no command of its own: it is used through those products.

## Commands

```bash
uv sync                                              # Python 3.11+, everything pinned in uv.lock
uv run ruff check . && uv run ruff format --check .
uv run mypy src                                      # strict
uv run pytest                                        # live tests are skipped by default (addopts)
uv run pytest tests/test_model.py::test_name -q      # one test
uv run pytest --cov --cov-fail-under=80              # what CI runs
uv run pytest -m live                                # opt-in: real network or APIs
```

CI (`.github/workflows/ci.yml`) runs ruff, mypy and pytest with coverage on Python 3.11 to 3.13, plus a `secrets` job that runs the gitleaks CLI over the full history.

Tests build a two-platform test `Product` in `tests/conftest.py` with the demo world ending on a fixed Saturday (`END`), so weekday effects are deterministic. Keep new tests on that fixture rather than today's date.

## How the OpenAds packages fit together

`openads-core` is the library; `openads-gam`, `openads-springserve` and `openads-buyside` are products built on it. A product is one `Product(...)` record (`product.py` in each repo) giving its name, platforms, env prefix, server instructions, connector factories (`demo` and `live`), tool modules and optional extra CLI commands. Core supplies the rest: runtime, write guard, cache and rate limiter, shared tools, MCP server and CLI (`serve`, `tools`, `call`, `morning`, `alerts`).

- Tools never call an ad server directly; they call the `Connector` interface (`openads_core/connectors/base.py`) and return unified-model data (`model.py`: money is `{amount, currency}`, rates are fractions, dates are ISO with a stated time zone).
- A tool module is a function `Runtime -> list[ToolSpec]`. Each `ToolSpec` names its groups (`admin`, `adops`, `yield`, `troubleshoot`); persona profiles (`profiles.py`, plus a product's own) expose only the tools in their groups.
- Every result leads with a `verdict`, then the evidence, and flags anything assumed.
- Writes always go through `WriteGuard` (`guard.py`): blocked unless `OPENADS_ENABLE_WRITES=1`, the first call is a dry run that returns a diff and a confirm token (HMAC over the action, 10-minute expiry, single use), and applied writes are appended to a JSONL audit log. Never add a write path that skips it.
- Demo mode is the default and needs no credentials. The synthetic world (`openads_core/connectors/demo/world.py`, documented in `openads-core/docs/demo-dataset.md`) is deterministic: 90 days of GAM and SpringServe data ending on a fixed date, with planted anomalies listed in `PLANTED` so tests can assert the tools find them.
- Settings come from environment variables and a git-ignored `.env` in the working directory (`config.py`). `OPENADS_<PRODUCT>_MODE` (or `OPENADS_MODE`) picks `demo` or `live`.

## Where things are

- `analysis/`: revenue bridge, baselines, drill-down to the dimension where a change started, likely causes, floor maths, VAST error codes.
- `reconcile/`: importing a third-party report, matching rows, comparing, explaining discrepancies.
- `reports/`: morning summary, alert rules and delivery (Slack, email), scheduled refresh.
- `tools/`: the shared MCP tools, by group. Products add their own tool modules on top.

The products depend on core through `[tool.uv.sources]` pinned to a core git tag. A change in core reaches a product only after core is tagged and the product's pin and `uv.lock` are updated (`uv lock --upgrade-package openads-core`).

## Rules that shape the code

- All demo and test data is synthetic with fictional names ("Acme Media", "Northwind Video"). Never add real client, advertiser, publisher or partner names, IDs, domains or report exports.
- Tests that hit real APIs are marked `@pytest.mark.live` and need credentials in `.env`; CI never has credentials.
- Live connectors go through the core rate limiter and SQLite report cache (`cache.py`). SpringServe allows 240 requests/min per account, 10/min on the reporting endpoint and 3/min for reports by domain or app bundle; GAM quotas are shared with the UI.

## Releasing

The version lives in `pyproject.toml`, `src/openads_core/__init__.py` (`__version__`) and `uv.lock`; bump all of them together. Releases are tagged `vX.Y.Z` with a GitHub release, then published to PyPI as `openads-core`. Publishing needs the owner's approval.

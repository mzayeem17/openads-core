"""Shared pieces for tool modules: the ToolSpec record, date parsing and formatting."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from openads_core.model import MetricRow, Money
from openads_core.runtime import Runtime

GROUPS = ("admin", "adops", "yield", "troubleshoot")


@dataclass(frozen=True)
class ToolSpec:
    name: str
    fn: Callable[..., Any]
    groups: tuple[str, ...]
    write: bool = False
    title: str | None = None
    sends: bool = False  # can post to Slack / email when asked (send=true)


RANGE_WORDS = (
    "today, yesterday, last_7_days, last_28_days, last_30_days, this_month, last_month, "
    "or an ISO date (YYYY-MM-DD)"
)


def resolve_range(
    rt: Runtime, start: str | None, end: str | None, default: str = "last_7_days"
) -> tuple[date, date]:
    """Turn user date words into an inclusive (start, end) range in the account's time zone."""
    today = rt.today()
    yesterday = today - timedelta(days=1)

    def word(w: str) -> tuple[date, date] | None:
        w = w.strip().lower().replace(" ", "_").replace("-", "_")
        if w == "today":
            return today, today
        if w == "yesterday":
            return yesterday, yesterday
        if w.startswith("last_") and w.endswith("_days"):
            n = int(w[5:-5])
            return yesterday - timedelta(days=n - 1), yesterday
        if w == "this_month":
            return today.replace(day=1), yesterday
        if w == "last_month":
            first = today.replace(day=1)
            prev_end = first - timedelta(days=1)
            return prev_end.replace(day=1), prev_end
        return None

    if start and not end:
        r = word(start)
        if r:
            return r
    if not start and not end:
        r = word(default)
        assert r is not None
        return r
    try:
        s = date.fromisoformat(start) if start else None
        e = date.fromisoformat(end) if end else None
    except ValueError as exc:
        raise ValueError(f"dates must be {RANGE_WORDS}") from exc
    s = s or e
    e = e or s
    assert s is not None and e is not None
    if e < s:
        raise ValueError("end_date is before start_date")
    return s, e


def previous_period(start: date, end: date, mode: str = "previous_period") -> tuple[date, date]:
    """The comparison window: the same length right before, or the same days a week earlier."""
    days = (end - start).days + 1
    if mode == "previous_week":
        return start - timedelta(days=7), end - timedelta(days=7)
    return start - timedelta(days=days), start - timedelta(days=1)


def money(amount: float, currency: str) -> dict[str, Any]:
    return {"amount": round(amount, 2), "currency": currency}


def pct_change(new: float | None, old: float | None) -> float | None:
    if new is None or not old:
        return None
    return round((new - old) / old, 4)


def fmt_pct(x: float | None, signed: bool = True) -> str:
    if x is None:
        return "n/a"
    return f"{x * 100:+.1f}%" if signed else f"{x * 100:.1f}%"


def fmt_money(m: Money | dict[str, Any]) -> str:
    if isinstance(m, Money):
        return f"{m.amount:,.2f} {m.currency}"
    return f"{m['amount']:,.2f} {m['currency']}"


def headline(row: MetricRow) -> dict[str, Any]:
    """The usual yield numbers for one row, rates as fractions."""
    return {
        "revenue": money(row.revenue.amount, row.revenue.currency),
        "requests": round(row.requests),
        "impressions": round(row.impressions),
        "fill_rate": None if row.fill_rate is None else round(row.fill_rate, 4),
        "ecpm": None if row.ecpm is None else money(row.ecpm, row.revenue.currency),
        "rpm": None if row.rpm is None else money(row.rpm, row.revenue.currency),
    }

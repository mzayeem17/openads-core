"""Fetch daily rows once and slice them many ways (keeps SpringServe's 10 reports/min in reach)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from datetime import date

from openads_core.analysis.bridge import Side
from openads_core.connectors.base import Connector
from openads_core.model import Dimension, MetricRow, ReportQuery, sum_rows

Series = dict[tuple[str, ...], dict[date, MetricRow]]


def daily(
    c: Connector,
    start: date,
    end: date,
    dims: Iterable[Dimension] = (),
    filters: dict[Dimension, list[str]] | None = None,
) -> Series:
    """Rows by (slice) and day. The slice key is the tuple of dimension values (``()`` = total)."""
    dims = list(dims)
    q = ReportQuery(
        start_date=start,
        end_date=end,
        dimensions=[Dimension.DATE, *dims],
        filters=filters or {},
        timezone=c.timezone,
    )
    out: Series = defaultdict(dict)
    for r in c.report(q).rows:
        key = tuple(r.dimensions.get(d.value, "") for d in dims)
        out[key][date.fromisoformat(r.dimensions["date"])] = r
    return dict(out)


def window(by_day: dict[date, MetricRow], start: date, end: date, currency: str) -> MetricRow:
    """Sum one slice over [start, end]."""
    rows = [r for d, r in by_day.items() if start <= d <= end]
    if not rows:
        return MetricRow(revenue={"amount": 0.0, "currency": currency})
    return sum_rows(rows)


def side(r: MetricRow) -> Side:
    return Side(r.requests, r.impressions, r.revenue.amount)


def rnd(x: float | None, n: int = 4) -> float | None:
    return None if x is None else round(x, n)


def pts(new: float | None, old: float | None) -> float | None:
    """Change of a rate in percentage points (as a fraction: 0.02 = 2 pts)."""
    if new is None or old is None:
        return None
    return round(new - old, 4)

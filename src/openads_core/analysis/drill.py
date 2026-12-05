"""Find where and when a revenue change started.

``drill_down`` walks the dimensions greedily: at each step it splits the current slice by every
unused dimension and keeps the split whose biggest slice is most concentrated: its share of the
gap against the weekday baseline minus its share of expected revenue. It stops when no slice
explains at least ``min_share`` of the gap with at least ``min_lift`` of concentration, so a
slice that is down only in proportion to its size (say, the biggest country) is not chosen.
``start_hour`` then compares the slice hour by hour with the same weekday in earlier weeks.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta

from openads_core.analysis.baseline import same_weekdays
from openads_core.connectors.base import Connector
from openads_core.model import Dimension, MetricRow, ReportQuery

DRILL_DIMS = (
    Dimension.SITE,
    Dimension.DEMAND_PARTNER,
    Dimension.DEVICE,
    Dimension.COUNTRY,
    Dimension.FORMAT,
    Dimension.AD_UNIT,
)


@dataclass(frozen=True)
class Slice:
    key: tuple[str, ...]
    actual: float
    expected: float

    @property
    def gap(self) -> float:
        return self.actual - self.expected


@dataclass(frozen=True)
class Step:
    dimension: Dimension
    value: str
    actual: float
    expected: float
    share_of_parent_gap: float
    share_of_parent_revenue: float
    alternatives: list[tuple[str, float]] = field(default_factory=list)

    @property
    def gap(self) -> float:
        return self.actual - self.expected

    def as_dict(self) -> dict[str, object]:
        return {
            "dimension": self.dimension.value,
            "value": self.value,
            "actual_revenue": round(self.actual, 2),
            "expected_revenue": round(self.expected, 2),
            "gap": round(self.gap, 2),
            "change": round(self.actual / self.expected - 1, 4) if self.expected else None,
            "share_of_parent_gap": round(self.share_of_parent_gap, 3),
            "share_of_parent_expected_revenue": round(self.share_of_parent_revenue, 3),
        }


def _rows(
    c: Connector,
    start: date,
    end: date,
    dims: list[Dimension],
    filters: dict[Dimension, list[str]],
) -> list[MetricRow]:
    q = ReportQuery(
        start_date=start, end_date=end, dimensions=dims, filters=filters, timezone=c.timezone
    )
    return c.report(q).rows


def daily_slices(
    c: Connector,
    target: date,
    dims: list[Dimension],
    filters: dict[Dimension, list[str]] | None = None,
    weeks: int = 4,
    measure: str = "revenue",
) -> list[Slice]:
    """Actual vs weekday-baseline value of ``measure`` on ``target`` for each slice of ``dims``."""
    days = same_weekdays(target, weeks)
    rows = _rows(c, min(days), target, [Dimension.DATE, *dims], filters or {})
    by_key: dict[tuple[str, ...], dict[str, float]] = defaultdict(dict)
    for r in rows:
        key = tuple(r.dimensions[d.value] for d in dims)
        v = r.measure(measure)
        by_key[key][r.dimensions["date"]] = float(v or 0.0)
    out = []
    hist = [d.isoformat() for d in days]
    for key, series in by_key.items():
        expected = sum(series.get(d, 0.0) for d in hist) / len(hist)
        out.append(Slice(key, series.get(target.isoformat(), 0.0), expected))
    return out


def drill_down(
    c: Connector,
    target: date,
    dims: tuple[Dimension, ...] = DRILL_DIMS,
    min_share: float = 0.5,
    min_lift: float = 0.1,
    max_depth: int = 4,
) -> tuple[Slice, list[Step]]:
    total = daily_slices(c, target, [])
    root = total[0] if total else Slice((), 0.0, 0.0)
    steps: list[Step] = []
    filters: dict[Dimension, list[str]] = {}
    parent_gap, parent_expected = root.gap, root.expected
    sign = -1.0 if parent_gap < 0 else 1.0
    while len(steps) < max_depth and parent_gap and parent_expected:
        best: tuple[float, float, Dimension, Slice, list[Slice]] | None = None
        for dim in dims:
            if dim in filters:
                continue
            slices = daily_slices(c, target, [dim], filters)
            if len(slices) < 2:
                continue
            top = max(slices, key=lambda s: sign * s.gap)
            share = top.gap / parent_gap
            lift = share - top.expected / parent_expected
            if share >= min_share and lift >= min_lift and (best is None or lift > best[0]):
                best = (lift, share, dim, top, slices)
        if best is None:
            break
        _, share, dim, top, slices = best
        others = sorted(slices, key=lambda s: sign * s.gap, reverse=True)[1:4]
        steps.append(
            Step(
                dim,
                top.key[0],
                top.actual,
                top.expected,
                share,
                top.expected / parent_expected,
                [(s.key[0], round(s.gap, 2)) for s in others],
            )
        )
        filters[dim] = [top.key[0]]
        parent_gap, parent_expected = top.gap, top.expected
    return root, steps


@dataclass(frozen=True)
class HourPoint:
    hour: int
    actual: float
    expected: float

    @property
    def change(self) -> float | None:
        return self.actual / self.expected - 1 if self.expected else None


def hourly_profile(
    c: Connector,
    target: date,
    filters: dict[Dimension, list[str]],
    weeks: int = 2,
) -> list[HourPoint]:
    def by_hour(d: date) -> dict[int, float]:
        return {
            int(r.dimensions["hour"]): r.revenue.amount
            for r in _rows(c, d, d, [Dimension.HOUR], filters)
        }

    actual = by_hour(target)
    hist = [by_hour(target - timedelta(days=7 * k)) for k in range(1, weeks + 1)]
    return [
        HourPoint(h, actual.get(h, 0.0), sum(x.get(h, 0.0) for x in hist) / len(hist))
        for h in range(24)
    ]


def start_hour(points: list[HourPoint], threshold: float = 0.2, sustain: int = 3) -> int | None:
    """First hour from which the slice stays at least ``threshold`` off its baseline (in the
    direction of the day's change) for ``sustain`` hours, or to the end of the day."""
    total_gap = sum(p.actual - p.expected for p in points)
    sign = -1.0 if total_gap < 0 else 1.0

    def off(p: HourPoint) -> bool:
        ch = p.change
        return ch is not None and sign * ch >= threshold

    for i, _ in enumerate(points):
        run = points[i : i + sustain]
        if run and all(off(p) for p in run):
            return points[i].hour
    return None


def onset_day(
    c: Connector,
    target: date,
    filters: dict[Dimension, list[str]],
    threshold: float = 0.2,
    max_back: int = 14,
) -> date:
    """First day of the run of days, ending on ``target``, on which the slice was at least
    ``threshold`` off its weekday baseline in the same direction as on ``target``."""
    first = target - timedelta(days=max_back + 28)
    series = {
        date.fromisoformat(r.dimensions["date"]): r.revenue.amount
        for r in _rows(c, first, target, [Dimension.DATE], filters)
    }

    def change(d: date) -> float | None:
        hist = [series.get(x, 0.0) for x in same_weekdays(d)]
        exp = sum(hist) / len(hist)
        return series.get(d, 0.0) / exp - 1 if exp else None

    ch = change(target)
    if ch is None:
        return target
    sign = -1.0 if ch < 0 else 1.0
    onset = target
    for k in range(1, max_back + 1):
        d = target - timedelta(days=k)
        c_d = change(d)
        if c_d is None or sign * c_d < threshold:
            break
        onset = d
    return onset


def tail_start(points: list[HourPoint], sign: float, threshold: float = 0.2) -> int | None:
    """Earliest hour from which every hour to the end of the day is ``threshold`` off in the
    direction ``sign`` — a change that began late in the day before."""
    start = None
    for p in reversed(points):
        ch = p.change
        if ch is None or sign * ch < threshold:
            break
        start = p.hour
    return start

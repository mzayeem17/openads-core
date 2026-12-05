"""Yield tools: raw reports and revenue summaries. Analyst tools are added in later releases."""

from __future__ import annotations

from typing import Any

from openads_core.model import DERIVED_METRICS, Dimension, MetricRow, ReportQuery, sum_rows
from openads_core.runtime import Runtime
from openads_core.tools.base import (
    RANGE_WORDS,
    ToolSpec,
    fmt_money,
    fmt_pct,
    headline,
    money,
    pct_change,
    previous_period,
    resolve_range,
)

MAX_ROWS = 500
DIMENSION_NAMES = ", ".join(d.value for d in Dimension)


def parse_dimensions(names: list[str] | None) -> list[Dimension]:
    out = []
    for n in names or []:
        try:
            out.append(Dimension(n.strip().lower()))
        except ValueError as exc:
            raise ValueError(f"unknown dimension {n!r}; use: {DIMENSION_NAMES}") from exc
    return out


def parse_filters(filters: dict[str, list[str]] | None) -> dict[Dimension, list[str]]:
    return {parse_dimensions([k])[0]: list(v) for k, v in (filters or {}).items()}


def build(rt: Runtime) -> list[ToolSpec]:
    def run_report(
        start_date: str | None = None,
        end_date: str | None = None,
        dimensions: list[str] | None = None,
        filters: dict[str, list[str]] | None = None,
        platform: str = "all",
        sort_by: str = "revenue",
        limit: int = 100,
    ) -> dict[str, Any]:
        """Raw report with any dimensions and filters — the escape hatch when no other tool fits.

        start_date / end_date: {range_words}. A single word like "last_7_days" in start_date works.
        dimensions: any of {dims}. "hour" needs a range of 7 days or less.
        filters: {{"dimension": ["value or id", ...]}}, e.g. {{"site": ["acme-news"]}}.
        sort_by: a measure or rate (revenue, impressions, fill_rate, ecpm, error_rate, ...).
        """
        start, end = resolve_range(rt, start_date, end_date)
        dims = parse_dimensions(dimensions)
        flt = parse_filters(filters)
        out_rows: list[dict[str, Any]] = []
        notes: list[str] = []
        tzs = set()
        for c in rt.select(platform):
            q = ReportQuery(
                start_date=start, end_date=end, dimensions=dims, filters=flt, timezone=c.timezone
            )
            rep = c.report(q)
            tzs.add(rep.timezone)
            notes += [f"{c.platform.value}: {n}" for n in rep.notes]
            for r in rep.rows:
                d = r.to_dict()
                d = {"platform": c.platform.value, **d}
                d["_sort"] = (
                    r.measure(sort_by)
                    if sort_by in DERIVED_METRICS or hasattr(r, sort_by)
                    else r.revenue.amount
                )
                out_rows.append(d)
        out_rows.sort(key=lambda d: (d["_sort"] is None, -(d["_sort"] or 0)))
        total = len(out_rows)
        limit = max(1, min(limit, MAX_ROWS))
        for d in out_rows:
            d.pop("_sort", None)
        if total > limit:
            notes.append(f"showing top {limit} of {total} rows by {sort_by}")
        return {
            "verdict": f"{total} row(s) for {start} to {end}"
            + (f", top {limit} by {sort_by}." if total > limit else "."),
            "period": {"start": start.isoformat(), "end": end.isoformat(), "timezone": sorted(tzs)},
            "rows": out_rows[:limit],
            "notes": notes,
            "assumptions": ["Rates are fractions (0.25 = 25%). Money is {amount, currency}."],
        }

    run_report.__doc__ = (run_report.__doc__ or "").format(
        range_words=RANGE_WORDS, dims=DIMENSION_NAMES
    )

    def revenue_summary(
        start_date: str | None = None,
        end_date: str | None = None,
        compare: str = "previous_period",
        platform: str = "all",
    ) -> dict[str, Any]:
        """Revenue, impressions, fill, eCPM and RPM for a date range, with change vs a prior period.

        start_date / end_date: {range_words}. Defaults to yesterday.
        compare: "previous_period" (same length, just before) or "previous_week" (same weekdays a
        week earlier — better for single days, since weekends differ).
        """
        start, end = resolve_range(rt, start_date, end_date, default="yesterday")
        pstart, pend = previous_period(start, end, compare)
        per_platform = []
        cur_rows: list[MetricRow] = []
        prev_rows: list[MetricRow] = []
        tzs = set()
        for c in rt.select(platform):
            cur = sum_rows(c.report(ReportQuery(start_date=start, end_date=end)).rows)
            prev = sum_rows(c.report(ReportQuery(start_date=pstart, end_date=pend)).rows)
            tzs.add(c.timezone)
            cur_rows.append(cur)
            prev_rows.append(prev)
            per_platform.append(_compare(c.platform.value, c.account_name, cur, prev))
        currencies = {r.revenue.currency for r in cur_rows + prev_rows}
        result: dict[str, Any] = {
            "period": {"start": start.isoformat(), "end": end.isoformat(), "timezone": sorted(tzs)},
            "comparison": {"start": pstart.isoformat(), "end": pend.isoformat(), "mode": compare},
            "by_platform": per_platform,
            "assumptions": [
                "Fill = impressions / ad requests (SpringServe CTV: per ad slot).",
                "Rates are fractions; money is {amount, currency}.",
            ],
        }
        if len(currencies) == 1 and len(per_platform) > 1:
            total = _compare("all", "all accounts", sum_rows(cur_rows), sum_rows(prev_rows))
            result["total"] = total
            focus = total
        else:
            focus = per_platform[0]
            if len(currencies) > 1:
                result["assumptions"].append("Accounts use different currencies; not summed.")
        result = {"verdict": _verdict(focus, start, end, compare), **result}
        return result

    revenue_summary.__doc__ = (revenue_summary.__doc__ or "").format(range_words=RANGE_WORDS)

    return [
        ToolSpec("run_report", run_report, ("yield", "troubleshoot")),
        ToolSpec("revenue_summary", revenue_summary, ("yield", "troubleshoot")),
    ]


def _compare(platform: str, name: str, cur: MetricRow, prev: MetricRow) -> dict[str, Any]:
    h, p = headline(cur), headline(prev)
    fill_pts = None
    if cur.fill_rate is not None and prev.fill_rate is not None:
        fill_pts = round(cur.fill_rate - prev.fill_rate, 4)
    return {
        "platform": platform,
        "account": name,
        "current": h,
        "previous": p,
        "change": {
            "revenue": pct_change(cur.revenue.amount, prev.revenue.amount),
            "revenue_abs": money(cur.revenue.amount - prev.revenue.amount, cur.revenue.currency),
            "requests": pct_change(cur.requests, prev.requests),
            "impressions": pct_change(cur.impressions, prev.impressions),
            "fill_rate_points": fill_pts,
            "ecpm": pct_change(cur.ecpm, prev.ecpm),
            "rpm": pct_change(cur.rpm, prev.rpm),
        },
    }


def _verdict(block: dict[str, Any], start: Any, end: Any, compare: str) -> str:
    cur, ch = block["current"], block["change"]
    when = f"{start}" if start == end else f"{start} to {end}"
    vs = "the same days a week earlier" if compare == "previous_week" else "the previous period"
    fill = cur["fill_rate"]
    pts = ch["fill_rate_points"]
    fill_txt = "n/a" if fill is None else f"{fill * 100:.1f}%"
    pts_txt = "" if pts is None else f" ({pts * 100:+.1f} pts)"
    ecpm = cur["ecpm"]
    return (
        f"Revenue {when}: {fmt_money(cur['revenue'])} ({fmt_pct(ch['revenue'])} vs {vs}). "
        f"Fill {fill_txt}{pts_txt}, eCPM {fmt_money(ecpm) if ecpm else 'n/a'} "
        f"({fmt_pct(ch['ecpm'])})."
    )

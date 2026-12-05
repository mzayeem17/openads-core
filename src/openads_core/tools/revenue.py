"""P0.1 Revenue Drop Detective: anomalies, revenue bridge and the full drop diagnosis."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from openads_core.analysis.baseline import DEFAULT_Z, Baseline, same_weekdays, weekday_baseline
from openads_core.analysis.bridge import Bridge, Side, revenue_bridge
from openads_core.analysis.causes import GOOGLE_WORDS, outside_causes, score_changes
from openads_core.analysis.drill import (
    daily_slices,
    drill_down,
    hourly_profile,
    onset_day,
    start_hour,
    tail_start,
)
from openads_core.connectors.base import Connector
from openads_core.model import (
    DEMAND_DIMENSIONS,
    Dimension,
    Entity,
    MetricRow,
    ReportQuery,
    sum_rows,
)
from openads_core.runtime import Runtime
from openads_core.tools.base import (
    RANGE_WORDS,
    ToolSpec,
    fmt_pct,
    money,
    previous_period,
    resolve_range,
)
from openads_core.tools.yield_ import parse_dimensions

ANOMALY_METRICS = ("revenue", "requests", "fill_rate", "ecpm")
DRIVER_WORDS = {"requests": "request volume", "fill": "fill rate", "ecpm": "eCPM"}


def _rows(c: Connector, start: date, end: date, dims: list[Dimension],
          filters: dict[Dimension, list[str]] | None = None) -> list[MetricRow]:  # fmt: skip
    q = ReportQuery(
        start_date=start, end_date=end, dimensions=dims, filters=filters or {}, timezone=c.timezone
    )
    return c.report(q).rows


def _side(r: MetricRow) -> Side:
    return Side(r.requests, r.impressions, r.revenue.amount)


def _bridge_dict(b: Bridge, currency: str) -> dict[str, Any]:
    d = b.as_dict()
    return {
        "before": {**money(b.before.revenue, currency), "requests": round(b.before.requests),
                   "fill_rate": round(b.before.fill, 4), "ecpm": round(b.before.ecpm, 4)},
        "after": {**money(b.after.revenue, currency), "requests": round(b.after.requests),
                  "fill_rate": round(b.after.fill, 4), "ecpm": round(b.after.ecpm, 4)},
        "change": money(b.change, currency),
        "requests_effect": money(b.requests_effect, currency),
        "fill_effect": money(b.fill_effect, currency),
        "ecpm_effect": money(b.ecpm_effect, currency),
        "main_driver": d["main_driver"],
        "method": d["method"],
    }  # fmt: skip


def _amt(x: float, currency: str) -> str:
    return f"{x:+,.0f} {currency}" if x else f"0 {currency}"


def _parse_day(rt: Runtime, day: str | None) -> date:
    start, _ = resolve_range(rt, day or "yesterday", None)
    return start


def build(rt: Runtime) -> list[ToolSpec]:
    # ------------------------------------------------------------------ anomalies
    def detect_anomalies(
        day: str | None = None,
        dimension: str | None = None,
        platform: str = "all",
        metrics: list[str] | None = None,
        z: float = DEFAULT_Z,
        min_revenue_share: float = 0.01,
    ) -> dict[str, Any]:
        """Flag revenue, requests, fill rate or eCPM outside their normal range on one day, against
        a weekday-aware baseline (the same weekday over the previous 4 weeks).

        day: "yesterday" (default), "today" or YYYY-MM-DD.
        dimension: split by site, ad_unit, demand_partner, country, device, format, ...; omit for
          account totals.
        metrics: any of revenue, requests, fill_rate, ecpm (default all four).
        z: how many normal spreads away counts as an anomaly (default 3).
        min_revenue_share: skip slices smaller than this share of expected revenue.
        """
        target = _parse_day(rt, day)
        dims = parse_dimensions([dimension] if dimension else [])
        mets = metrics or list(ANOMALY_METRICS)
        bad = [m for m in mets if m not in ANOMALY_METRICS]
        if bad:
            raise ValueError(f"unknown metric(s) {bad}; use {list(ANOMALY_METRICS)}")
        flags: list[dict[str, Any]] = []
        checked = 0
        notes: list[str] = []
        for c in rt.select(platform):
            rows = _rows(c, target - timedelta(days=28), target, [Dimension.DATE, *dims])
            series: dict[tuple[str, ...], dict[str, dict[date, float | None]]] = defaultdict(
                lambda: defaultdict(dict)
            )
            for r in rows:
                key = tuple(r.dimensions[d.value] for d in dims)
                day_ = date.fromisoformat(r.dimensions["date"])
                for m in mets:
                    series[key][m][day_] = r.measure(m)
                series[key]["_rev"][day_] = r.revenue.amount
            exp_rev = {k: weekday_baseline(v["_rev"], target).expected or 0.0
                       for k, v in series.items()}  # fmt: skip
            total_exp = sum(exp_rev.values()) or 1.0
            for key, by_metric in series.items():
                if dims and exp_rev[key] / total_exp < min_revenue_share:
                    continue
                checked += 1
                for m in mets:
                    b = weekday_baseline(by_metric[m], target)
                    if b.history_days < 2 or not b.is_anomaly(z):
                        continue
                    rev_gap = (by_metric["_rev"].get(target) or 0.0) - exp_rev[key]
                    flags.append({
                        "platform": c.platform.value,
                        **({d.value: v for d, v in zip(dims, key, strict=True)}),
                        "metric": m,
                        "actual": None if b.actual is None else round(b.actual, 4),
                        "expected": None if b.expected is None else round(b.expected, 4),
                        "change": None if b.change is None else round(b.change, 4),
                        "normal_spread": round(b.spread, 4),
                        "z": None if b.z is None else round(b.z, 1),
                        "revenue_gap": money(rev_gap, c.currency),
                    })  # fmt: skip
            if any(d in DEMAND_DIMENSIONS for d in dims):
                notes.append(f"{c.platform.value}: requests are demand requests at this level")
        flags.sort(key=lambda f: f["revenue_gap"]["amount"])
        if flags:
            f0 = flags[0]
            where = ", ".join(f"{d.value}={f0[d.value]}" for d in dims) or "account total"
            verdict = (
                f"{len(flags)} anomal{'y' if len(flags) == 1 else 'ies'} on {target} across "
                f"{checked} slice(s). Biggest: {f0['metric']} {fmt_pct(f0['change'])} vs the "
                f"usual {target:%A} on {f0['platform']} ({where})."
            )
        else:
            verdict = f"No anomalies on {target} across {checked} slice(s) at z ≥ {z}."
        return {
            "verdict": verdict,
            "anomalies": flags,
            "baseline": "mean of the same weekday over the previous 4 weeks; spread from the "
            "last 28 days, at least 3%",
            "day": target.isoformat(),
            "notes": notes,
        }

    # ------------------------------------------------------------------ bridge
    def revenue_bridge_tool(
        start_date: str | None = None,
        end_date: str | None = None,
        compare: str = "previous_period",
        by: str | None = None,
        platform: str = "all",
        limit: int = 10,
    ) -> dict[str, Any]:
        """Revenue bridge: how much of a revenue change came from request volume, fill rate and
        eCPM. The three effects add up exactly to the change (log-mean Divisia split).

        start_date / end_date: {range_words}. Defaults to yesterday.
        compare: "previous_period" (same length right before) or "previous_week" (same days a
          week earlier).
        by: optional dimension (site, ad_unit, demand_partner, country, device, format, ...) to
          bridge each slice; slices are sorted by the size of their change.
        """
        start, end = resolve_range(rt, start_date, end_date, default="yesterday")
        pstart, pend = previous_period(start, end, compare)
        dims = parse_dimensions([by] if by else [])
        out: list[dict[str, Any]] = []
        notes: list[str] = []
        for c in rt.select(platform):
            cur = _rows(c, start, end, dims)
            prev = _rows(c, pstart, pend, dims)
            # Totals from an undivided query, so requests are supply requests at every level.
            total = revenue_bridge(
                _side(sum_rows(_rows(c, pstart, pend, []))),
                _side(sum_rows(_rows(c, start, end, []))),
            )
            entry: dict[str, Any] = {"platform": c.platform.value,
                                     "total": _bridge_dict(total, c.currency)}  # fmt: skip
            if dims:
                key = dims[0].value
                pmap = {r.dimensions[key]: r for r in prev}
                cmap = {r.dimensions[key]: r for r in cur}
                slices = []
                for name in set(pmap) | set(cmap):
                    b = revenue_bridge(
                        _side(pmap[name]) if name in pmap else Side(0, 0, 0),
                        _side(cmap[name]) if name in cmap else Side(0, 0, 0),
                    )
                    slices.append({key: name, **_bridge_dict(b, c.currency)})
                slices.sort(key=lambda s: -abs(s["change"]["amount"]))
                entry["by_" + key] = slices[: max(1, limit)]
                if dims[0] in DEMAND_DIMENSIONS:
                    notes.append(
                        f"{c.platform.value}: per-{key} requests are demand requests, so slice "
                        "effects do not add up to the account total's request effect"
                    )
            out.append(entry)
        parts = []
        for e in out:
            t = e["total"]
            cur_ = t["change"]["currency"]
            parts.append(
                f"{e['platform']}: revenue {_amt(t['change']['amount'], cur_)} "
                f"({_amt(t['requests_effect']['amount'], cur_)} from requests, "
                f"{_amt(t['fill_effect']['amount'], cur_)} from fill, "
                f"{_amt(t['ecpm_effect']['amount'], cur_)} from eCPM); "
                f"main driver {DRIVER_WORDS[t['main_driver']]}"
            )
        return {
            "verdict": f"{start} to {end} vs {pstart} to {pend}. " + ". ".join(parts) + ".",
            "bridges": out,
            "period": {"start": start.isoformat(), "end": end.isoformat()},
            "comparison": {"start": pstart.isoformat(), "end": pend.isoformat()},
            "notes": notes,
        }

    revenue_bridge_tool.__doc__ = (revenue_bridge_tool.__doc__ or "").format(
        range_words=RANGE_WORDS
    )

    # ------------------------------------------------------------------ diagnosis
    def diagnose_revenue_drop(
        day: str | None = None, platform: str = "all", z: float = DEFAULT_Z
    ) -> dict[str, Any]:
        """Why did revenue drop? Compares the day with the usual same weekday, splits the change
        into requests / fill / eCPM, drills down to the site, partner, device, country or ad unit
        where it started and the hour it started, checks the change history around it, and
        rates known outside causes. Returns a verdict, the evidence and a Slack-ready summary.

        day: "yesterday" (default), "today" or YYYY-MM-DD.
        """
        target = _parse_day(rt, day)
        cands = []
        for c in rt.select(platform):
            rows = _rows(c, target - timedelta(days=28), target, [Dimension.DATE])
            by_day = {date.fromisoformat(r.dimensions["date"]): r for r in rows}
            base = weekday_baseline({d: r.revenue.amount for d, r in by_day.items()}, target)
            cands.append((c, by_day, base))
        if not cands:
            raise ValueError("no connectors")
        found = [_diagnose(rt, c, by_day, base, target, z) for c, by_day, base in cands]
        drops = [d for d in found if d["drop"]]
        # New drops (started on the day asked about) first, then ongoing ones, biggest first.
        drops.sort(key=lambda d: (d["started_on"] != d["day"], d["gap"]))
        if not drops:
            main = min(found, key=lambda d: d["gap"])
            main["also"] = [_brief(d) for d in found if d is not main]
            return main
        main = drops[0]
        rest = drops[1:]
        main["also"] = [_brief(d) for d in found if d is not main and not d["drop"]]
        main["other_drops"] = rest
        if rest:
            main["verdict"] += " Also: " + " ".join(d["verdict"] for d in rest)
            main["slack_markdown"] += "\n\n" + "\n\n".join(d["slack_markdown"] for d in rest)
        return main

    return [
        ToolSpec("diagnose_revenue_drop", diagnose_revenue_drop, ("yield", "troubleshoot"),
                 title="Revenue Drop Detective"),
        ToolSpec("revenue_bridge", revenue_bridge_tool, ("yield", "troubleshoot")),
        ToolSpec("detect_anomalies", detect_anomalies, ("yield", "troubleshoot")),
    ]  # fmt: skip


def _brief(d: dict[str, Any]) -> dict[str, Any]:
    keys = ("platform", "actual_revenue", "expected_revenue", "change", "is_anomaly", "verdict")
    return {k: d[k] for k in keys}


def _diagnose(
    rt: Runtime,
    c: Connector,
    by_day: dict[date, MetricRow],
    base: Baseline,
    target: date,
    z: float,
) -> dict[str, Any]:
    """Diagnose one connector's day against its weekday baseline."""
    cur, tz = c.currency, c.timezone
    actual = by_day.get(target)
    hist = [by_day[d] for d in same_weekdays(target) if d in by_day]
    if actual is None or not hist or base.expected is None:
        raise ValueError(f"not enough data for {target} on {c.platform.value}")
    n = len(hist)
    expected_side = Side(sum(r.requests for r in hist) / n,
                         sum(r.impressions for r in hist) / n,
                         sum(r.revenue.amount for r in hist) / n)  # fmt: skip
    bridge = revenue_bridge(expected_side, _side(actual))
    gap = bridge.change
    anomalous = base.is_anomaly(z)
    result: dict[str, Any] = {
        "day": target.isoformat(),
        "weekday": f"{target:%A}",
        "timezone": tz,
        "platform": c.platform.value,
        "account": c.account_name,
        "actual_revenue": money(actual.revenue.amount, cur),
        "expected_revenue": money(base.expected, cur),
        "change": None if base.change is None else round(base.change, 4),
        "normal_range": {"low": money(base.low or 0, cur), "high": money(base.high or 0, cur)},
        "z": None if base.z is None else round(base.z, 1),
        "is_anomaly": anomalous,
        "bridge_vs_baseline": _bridge_dict(bridge, cur),
        "gap": round(gap, 2),
        "drop": gap < 0,
        "started_on": target.isoformat(),
    }
    if gap >= 0:
        result["verdict"] = (
            f"No revenue drop on {c.platform.value.upper()} on {target:%a} {target}: "
            f"{actual.revenue.amount:,.2f} {cur} vs {base.expected:,.2f} {cur} usual "
            f"({fmt_pct(base.change)})."
        )
        result["slack_markdown"] = f"*Revenue check {target}*: {result['verdict']}"
        return result

    root, steps = drill_down(c, target)
    path = {s.dimension: s.value for s in steps}
    filters = {d: [v] for d, v in path.items()}
    onset = onset_day(c, target, filters) if steps else target
    points = hourly_profile(c, onset, filters)
    hour = start_hour(points)
    if steps and hour in (None, 0):
        # A drop that began late the evening before barely moves that day's total.
        prev = onset - timedelta(days=1)
        prev_points = hourly_profile(c, prev, filters)
        tail = tail_start(prev_points, -1.0)
        if tail is not None and tail > 0:
            onset, points, hour = prev, prev_points, tail
    slice_gap = steps[-1].gap if steps else root.gap

    losers = sorted(
        (s for s in daily_slices(c, target, [Dimension.DEMAND], filters) if s.gap < 0),
        key=lambda s: s.gap,
    )[:3]
    affected = {s.key[0] for s in losers}
    if Dimension.DEMAND_PARTNER in path:
        google_share = (
            1.0 if any(w in path[Dimension.DEMAND_PARTNER].lower() for w in GOOGLE_WORDS) else 0.0
        )
    else:
        parts = daily_slices(c, target, [Dimension.DEMAND_PARTNER], filters)
        lost = sum(-s.gap for s in parts if s.gap < 0) or 1.0
        google_share = sum(-s.gap for s in parts if s.gap < 0 and any(
            w in s.key[0].lower() for w in GOOGLE_WORDS)) / lost  # fmt: skip

    zone = ZoneInfo(tz)
    onset_start = datetime.combine(onset, time.min, zone)
    started_at = datetime.combine(onset, time(hour or 0), zone)
    events = c.changes(onset_start - timedelta(hours=24),
                       datetime.combine(target, time.min, zone) + timedelta(days=1))  # fmt: skip
    entities: dict[str, Entity] = {}
    for ev in events:
        ent = c.entity(ev.entity_id)
        if ent:
            entities[ev.entity_id] = ent
    affected_ids = set(affected)
    for name in affected:
        affected_ids |= {e.id for e in c.entities(search=name) if e.name == name}
    scored = score_changes(events, started_at, path, affected_ids, entities)
    top_change = scored[0] if scored and scored[0].score >= 0.3 else None
    checklist = outside_causes(path, bridge.main_driver, hour, google_share)

    where = " → ".join(s.value for s in steps) or "spread across the account"
    when = f"{hour:02d}:00 {tz}" if hour is not None else "the start of the day"
    if onset != target:
        when = f"on {onset:%a} {onset} at {when} and still running"
    share = slice_gap / gap if gap else 0.0
    sentences = [
        f"{c.platform.value.upper()} revenue on {target:%a} {target} was "
        f"{actual.revenue.amount:,.2f} {cur}, {fmt_pct(-(base.change or 0), False)} below "
        f"the usual {target:%A} ({base.expected:,.2f} {cur})"
        + ("" if anomalous else ", inside the account's normal day-to-day range")
        + ".",
    ]
    if steps:
        last = steps[-1]
        slice_change = last.gap / last.expected if last.expected else None
        sentences.append(
            f"The drop is in {where}: {fmt_pct(slice_change)} "
            f"({_amt(slice_gap, cur)}, {min(share, 1.0):.0%} of the drop), starting {when}."
        )
    sentences.append(
        f"{DRIVER_WORDS[bridge.main_driver].capitalize()} drove it "
        f"({_amt(getattr(bridge, bridge.main_driver + '_effect'), cur)}; total "
        f"{_amt(gap, cur)})."
    )
    if top_change:
        ev = top_change.event
        sentences.append(
            f"Most likely cause: {ev.entity_name} ({ev.entity_id}) — {ev.action}"
            + (f" {ev.field}" if ev.field else "")
            + (f" → {ev.new_value}" if ev.new_value else "")
            + f" by {ev.user}, {top_change.reason.split(';')[0]}."
        )
    else:
        likely = [x["cause"] for x in checklist if x["status"] in ("likely", "possible")]
        sentences.append(
            "No account change lines up with it"
            + (f"; check: {', '.join(likely)}." if likely else ".")
        )
    result.update({
        "verdict": " ".join(sentences),
        "started_on": onset.isoformat(),
        "where": [s.as_dict() for s in steps],
        "started_at_hour": hour,
        "hourly": [{"hour": p.hour, "actual": round(p.actual, 2),
                    "expected": round(p.expected, 2),
                    "change": None if p.change is None else round(p.change, 4)}
                   for p in points],
        "hourly_day": onset.isoformat(),
        "top_losing_demand": [{"demand": s.key[0], "actual": money(s.actual, cur),
                               "expected": money(s.expected, cur), "gap": money(s.gap, cur)}
                              for s in losers],
        "changes": [s.as_dict() for s in scored[:5]],
        "outside_causes": checklist,
        "assumptions": [
            "Expected = mean of the same weekday over the previous 4 weeks.",
            "Hourly baseline = the same weekday over the previous 2 weeks.",
            "Change scores combine timing (closer before the start = higher) and overlap "
            "with the affected slice; they rank candidates, they do not prove cause.",
            "Outside-cause ratings are read from the shape of the drop, not checked "
            "against Google or the CMP.",
        ],
    })  # fmt: skip
    result["slack_markdown"] = _slack(result, bridge, cur)
    return result


def _slack(r: dict[str, Any], b: Bridge, cur: str) -> str:
    lines = [f"*Revenue drop — {r['weekday']} {r['day']} ({r['platform']}, {r['timezone']})*",
             f"> {r['verdict']}", "",
             f"• *Bridge vs usual {r['weekday']}:* requests {_amt(b.requests_effect, cur)}, "
             f"fill {_amt(b.fill_effect, cur)}, eCPM {_amt(b.ecpm_effect, cur)} "
             f"= {_amt(b.change, cur)}"]  # fmt: skip
    if r["where"]:
        path = " → ".join(f"{w['dimension']}={w['value']}" for w in r["where"])
        lines.append(f"• *Where:* {path}")
    if r["started_at_hour"] is not None:
        lines.append(f"• *Started:* {r['started_on']} {r['started_at_hour']:02d}:00")
    for ch in r["changes"][:2]:
        lines.append(f"• *Change:* {ch['entity_name']} — {ch['action']} "
                     f"{ch.get('field') or ''} ({ch['reason']})")  # fmt: skip
    flagged = [x for x in r["outside_causes"] if x["status"] != "less likely"]
    for x in flagged:
        lines.append(f"• *Check:* {x['cause']} ({x['status']}) — {x['how_to_check']}")
    lines += ["", "```", f"{'slice':<40}{'actual':>12}{'expected':>12}{'change':>9}"]
    for w in r["where"]:
        label = f"{w['dimension']}={w['value']}"[:39]
        ch = "n/a" if w["change"] is None else f"{w['change'] * 100:+.1f}%"
        lines.append(f"{label:<40}{w['actual_revenue']:>12,.0f}{w['expected_revenue']:>12,.0f}"
                     f"{ch:>9}")  # fmt: skip
    lines.append("```")
    return "\n".join(lines)

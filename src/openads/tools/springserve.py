"""P0.5 SpringServe Copilot: native reporting, supply → demand map, partner scorecard,
pod health and VAST errors."""

from __future__ import annotations

import statistics
from collections import defaultdict
from typing import Any

from openads.analysis.vast_codes import explain
from openads.connectors.base import Connector
from openads.connectors.springserve.vocab import DEFAULT_NATIVE_METRICS
from openads.model import Dimension, EntityType, MetricRow, ReportQuery, sum_rows
from openads.runtime import Runtime
from openads.tools.base import (
    RANGE_WORDS,
    ToolSpec,
    fmt_pct,
    money,
    pct_change,
    previous_period,
    resolve_range,
)

MAX_ROWS = 500


def _rate(x: float | None) -> float | None:
    return None if x is None else round(x, 4)


def _median(vals: list[float]) -> float:
    return statistics.median(vals) if vals else 0.0


def build(rt: Runtime) -> list[ToolSpec]:
    def ss() -> Connector:
        return rt.one("springserve")

    def _report(
        dims: list[Dimension],
        start: Any,
        end: Any,
        filters: dict[Dimension, list[str]] | None = None,
    ) -> tuple[list[MetricRow], bool]:
        c = ss()
        rep = c.report(
            ReportQuery(
                start_date=start,
                end_date=end,
                dimensions=dims,
                filters=filters or {},
                timezone=c.timezone,
            )
        )
        return rep.rows, rep.cached

    # ------------------------------------------------------------------ 1. native reporting
    def ss_report(
        dimensions: list[str] | None = None,
        metrics: list[str] | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        filters: dict[str, list[str]] | None = None,
        interval: str = "day",
        limit: int = 100,
    ) -> dict[str, Any]:
        """SpringServe report in SpringServe's own names — use for any SpringServe question.

        dimensions: e.g. supply_tag_id, demand_tag_id, demand_partner_id, supply_partner_id,
          country, device_id, vast_error_code, campaign_id, app_bundle, declared_domain,
          detected_domain, content_genre, channel_name, key:<name> (live supports all of
          SpringServe's dimensions; domain/app dimensions only for the last 7 days).
        metrics: e.g. revenue, total_requests, opportunities, impressions, fill_rate,
          opportunity_fill_rate, cpm, rpm, bids, wins, bid_rate, win_rate, timeouts,
          timeout_rate, errors, error_rate, pod_time_requested, pod_time_filled,
          pod_slot_requests, pod_slots_returned, pod_slot_request_fill_rate,
          pod_time_request_fill_rate, ias_ivt_rate, cost, profit. Rates come back as fractions.
        filters: SpringServe filter params, e.g. {{"supply_tag_ids": ["st-601"]}},
          {{"device_ids": ["7"]}}, {{"country_codes": ["US"]}}.
        start_date / end_date: {range_words}. interval: day, hour or cumulative.
        """
        start, end = resolve_range(rt, start_date, end_date)
        mets = metrics or DEFAULT_NATIVE_METRICS
        out = ss().native_report(start, end, dimensions or [], mets, filters, interval)
        rows = out["rows"]
        total = len(rows)
        if mets and mets[0] in (rows[0] if rows else {}):
            rows = sorted(rows, key=lambda r: -(r.get(mets[0]) or 0))
        limit = max(1, min(limit, MAX_ROWS))
        notes = list(out["notes"])
        if total > limit:
            notes.append(f"showing top {limit} of {total} rows by {mets[0]}")
        return {
            "verdict": f"{total} SpringServe row(s), {start} to {end} ({out['timezone']})"
            + (" — served from cache." if out.get("cached") else "."),
            "rows": rows[:limit],
            "notes": notes,
            "cached": out.get("cached", False),
        }

    ss_report.__doc__ = (ss_report.__doc__ or "").format(range_words=RANGE_WORDS)

    # ------------------------------------------------------------------ 2. supply → demand map
    def ss_supply_demand_map(supply_tag: str | None = None, days: int = 7) -> dict[str, Any]:
        """Which demand tags sit on which supply tags (tier, priority), with recent performance.

        supply_tag: id or name to show one waterfall; omit for all.
        days: performance window ending yesterday.
        """
        c = ss()
        tags = c.entities(EntityType.SUPPLY_TAG)
        if supply_tag:
            s = supply_tag.lower()
            tags = [t for t in tags if t.id.lower() == s or s in t.name.lower()]
        demand = {e.id: e for e in c.entities(EntityType.DEMAND_TAG)}
        partners = {e.id: e.name for e in c.entities(EntityType.DEMAND_PARTNER)}
        end = rt.yesterday()
        start = end.fromordinal(end.toordinal() - max(days, 1) + 1)
        rows, cached = _report([Dimension.AD_UNIT, Dimension.DEMAND], start, end)
        perf = {(r.dimensions["ad_unit"], r.dimensions["demand"]): r for r in rows}

        used: set[str] = set()
        waterfalls = []
        issues: list[str] = []
        for t in tags:
            entries = []
            for p in t.attributes.get("demand_tag_priorities", []):
                dt = demand.get(p["demand_tag_id"])
                used.add(p["demand_tag_id"])
                name = dt.name if dt else p["demand_tag_id"]
                r = perf.get((t.name, name))
                partner = (
                    (dt.attributes.get("demand_partner") if dt else None)
                    or partners.get(dt.parent_id or "", "")
                    if dt
                    else ""
                )
                entry = {
                    "tier": p["tier"],
                    "priority": p["priority"],
                    "demand_tag_id": p["demand_tag_id"],
                    "demand_tag": name,
                    "partner": partner,
                    "status": dt.status if dt else "missing",
                    "rate": dt.attributes.get("rate") if dt else None,
                    "timeout_ms": dt.attributes.get("timeout_ms") if dt else None,
                    "requests": round(r.requests) if r else 0,
                    "impressions": round(r.impressions) if r else 0,
                    "fill_rate": _rate(r.fill_rate) if r else None,
                    "revenue": money(r.revenue.amount, r.revenue.currency) if r else None,
                }
                if dt is None:
                    issues.append(f"{t.name}: demand tag {p['demand_tag_id']} no longer exists")
                elif dt.status != "active":
                    issues.append(f"{t.name}: {name} is {dt.status} but still in the waterfall")
                elif r is None or r.requests == 0:
                    issues.append(f"{t.name}: {name} got no requests in the last {days} days")
                entries.append(entry)
            waterfalls.append(
                {"supply_tag_id": t.id, "supply_tag": t.name, "status": t.status, "demand": entries}
            )
        orphans = [d.name for d in demand.values() if d.id not in used and d.status == "active"]
        if orphans and not supply_tag:
            issues.append(f"active demand tags on no supply tag: {orphans}")
        n_links = sum(len(w["demand"]) for w in waterfalls)
        return {
            "verdict": f"{len(waterfalls)} supply tag(s) with {n_links} demand links; "
            + (f"{len(issues)} issue(s): " + "; ".join(issues[:3]) if issues else "no issues."),
            "waterfalls": waterfalls,
            "issues": issues,
            "period": {"start": start.isoformat(), "end": end.isoformat(), "timezone": c.timezone},
            "cached": cached,
        }

    # ------------------------------------------------------------------ 3. partner scorecard
    def ss_demand_scorecard(
        level: str = "partner",
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> dict[str, Any]:
        """Demand scorecard: bid, win, timeout, error and fill rates and revenue per 1,000 demand
        requests, by demand partner or demand tag, with outliers flagged vs the account median and
        the change vs the previous period.

        level: "partner" or "demand_tag". start_date / end_date: {range_words}.
        """
        dim = Dimension.DEMAND_PARTNER if level == "partner" else Dimension.DEMAND
        if level not in ("partner", "demand_tag"):
            raise ValueError("level must be 'partner' or 'demand_tag'")
        start, end = resolve_range(rt, start_date, end_date)
        pstart, pend = previous_period(start, end)
        cur, cached = _report([dim], start, end)
        prev_rows, _ = _report([dim], pstart, pend)
        prev = {r.dimensions[dim.value]: r for r in prev_rows}
        active = [r for r in cur if r.requests > 0]

        def med(attr: str) -> float:
            return _median([v for r in active if (v := getattr(r, attr)) is not None])

        m = {k: med(k) for k in ("error_rate", "timeout_rate", "win_rate", "fill_rate")}
        cards: list[dict[str, Any]] = []
        for r in sorted(active, key=lambda r: -r.revenue.amount):
            name = r.dimensions[dim.value]
            p = prev.get(name)
            flags: list[str] = []
            at_risk = 0.0
            ecpm = (r.ecpm or 0.0) / 1000
            if (r.error_rate or 0) > max(2 * m["error_rate"], 0.10):
                flags.append(
                    f"error rate {fmt_pct(r.error_rate, False)} vs median "
                    f"{fmt_pct(m['error_rate'], False)}"
                )
                at_risk += ((r.error_rate or 0) - m["error_rate"]) * r.requests * ecpm
            if (r.timeout_rate or 0) > max(2 * m["timeout_rate"], 0.08):
                flags.append(
                    f"timeout rate {fmt_pct(r.timeout_rate, False)} vs median "
                    f"{fmt_pct(m['timeout_rate'], False)}"
                )
                at_risk += ((r.timeout_rate or 0) - m["timeout_rate"]) * r.requests * ecpm
            if r.win_rate is not None and m["win_rate"] and r.win_rate < 0.5 * m["win_rate"]:
                flags.append(f"win rate {fmt_pct(r.win_rate, False)} is under half the median")
            if (
                p
                and p.error_rate is not None
                and r.error_rate is not None
                and (r.error_rate - p.error_rate > 0.05)
            ):
                flags.append(
                    f"error rate up {(r.error_rate - p.error_rate) * 100:.1f} pts vs "
                    "previous period"
                )
            if p and p.fill_rate and r.fill_rate is not None and r.fill_rate < p.fill_rate * 0.8:
                flags.append(
                    f"fill down {fmt_pct(pct_change(r.fill_rate, p.fill_rate))} vs previous period"
                )
            cards.append(
                {
                    level: name,
                    "revenue": money(r.revenue.amount, r.revenue.currency),
                    "revenue_change": pct_change(r.revenue.amount, p.revenue.amount if p else None),
                    "demand_requests": round(r.requests),
                    "impressions": round(r.impressions),
                    "fill_rate": _rate(r.fill_rate),
                    "bid_rate": _rate(r.bid_rate),
                    "win_rate": _rate(r.win_rate),
                    "timeout_rate": _rate(r.timeout_rate),
                    "error_rate": _rate(r.error_rate),
                    "revenue_per_1000_requests": None
                    if r.rpm is None
                    else money(r.rpm, r.revenue.currency),
                    "ecpm": None if r.ecpm is None else money(r.ecpm, r.revenue.currency),
                    "flags": flags,
                    "estimated_revenue_at_risk": money(at_risk, r.revenue.currency)
                    if at_risk
                    else None,
                }
            )
        flagged = sorted(
            (c for c in cards if c["flags"]),
            key=lambda c: -((c["estimated_revenue_at_risk"] or {}).get("amount", 0)),
        )
        if flagged:
            top = flagged[0]
            verdict = (
                f"{len(flagged)} of {len(cards)} {level}s need attention. Worst: "
                f"{top[level]} — {top['flags'][0]}."
            )
        else:
            verdict = f"All {len(cards)} {level}s are within normal ranges."
        return {
            "verdict": verdict,
            "scorecard": cards,
            "medians": {k: _rate(v) for k, v in m.items()},
            "period": {
                "start": start.isoformat(),
                "end": end.isoformat(),
                "timezone": ss().timezone,
            },
            "comparison": {"start": pstart.isoformat(), "end": pend.isoformat()},
            "assumptions": [
                "Rates use demand requests (calls that reached the partner) as the base.",
                "Revenue at risk = excess errors/timeouts over the median × requests × current "
                "eCPM; a rough upper bound, not a forecast.",
            ],
            "cached": cached,
        }

    ss_demand_scorecard.__doc__ = (ss_demand_scorecard.__doc__ or "").format(
        range_words=RANGE_WORDS
    )

    # ------------------------------------------------------------------ 4. pod and router health
    def ss_pod_performance(
        start_date: str | None = None,
        end_date: str | None = None,
        min_time_fill: float = 0.6,
    ) -> dict[str, Any]:
        """CTV pod health per supply tag and supply router: pod time filled, slot fill rate,
        returned rate (ads returned / slots requested) and requested pod length.

        min_time_fill: flag pods whose pod-time fill is below this fraction (default 0.6).
        start_date / end_date: {range_words}.
        """
        start, end = resolve_range(rt, start_date, end_date)
        c = ss()
        rows, cached = _report([Dimension.AD_UNIT], start, end)
        pods = [r for r in rows if r.pod_slots_requested > 0]
        tags = {e.name: e for e in c.entities(EntityType.SUPPLY_TAG)}
        by_name = {r.dimensions["ad_unit"]: r for r in pods}

        def card(r: MetricRow) -> dict[str, Any]:
            returned = (r.pod_slots_filled + r.errors) / r.pod_slots_requested
            pods_req = r.pod_slots_requested
            return {
                "pod_time_fill_rate": _rate(r.pod_time_fill_rate),
                "slot_fill_rate": _rate(r.pod_slot_fill_rate),
                "returned_rate": _rate(min(returned, 1.0)),
                "unrendered_share_of_returned": _rate(
                    r.errors / (r.pod_slots_filled + r.errors)
                    if r.pod_slots_filled + r.errors
                    else None
                ),
                "pod_seconds_requested": round(r.pod_time_requested),
                "pod_seconds_filled": round(r.pod_time_filled),
                "slot_requests": round(pods_req),
                "revenue": money(r.revenue.amount, r.revenue.currency),
            }

        out = []
        weak = []
        for name, r in sorted(by_name.items(), key=lambda kv: kv[1].pod_time_fill_rate or 0):
            cd = {
                "supply_tag": name,
                "supply_tag_id": tags[name].id if name in tags else None,
                "pod": tags[name].attributes.get("pod") if name in tags else None,
                **card(r),
            }
            if (r.pod_time_fill_rate or 0) < min_time_fill:
                weak.append(cd)
                gap = (
                    "few ads returned"
                    if (cd["returned_rate"] or 0) < min_time_fill
                    else ("ads returned but did not render")
                )
                cd["diagnosis"] = (
                    f"pod time fill {fmt_pct(r.pod_time_fill_rate, False)}: "
                    f"{gap}; add demand for this pod length or shorten the pod"
                )
            out.append(cd)
        routers = []
        for router in c.entities(EntityType.SUPPLY_ROUTER):
            members = [
                n for n, t in tags.items() if t.id in router.attributes.get("supply_tags", [])
            ]
            rs = [by_name[n] for n in members if n in by_name]
            if rs:
                routers.append(
                    {"supply_router": router.name, "supply_tags": members, **card(sum_rows(rs))}
                )
        verdict = (
            f"{len(weak)} of {len(out)} pod supply tags are under "
            f"{min_time_fill:.0%} pod-time fill"
            + (
                f"; weakest: {weak[0]['supply_tag']} at "
                f"{fmt_pct(weak[0]['pod_time_fill_rate'], False)}."
                if weak
                else "."
            )
        )
        return {
            "verdict": verdict,
            "supply_tags": out,
            "routers": routers,
            "period": {"start": start.isoformat(), "end": end.isoformat(), "timezone": c.timezone},
            "cached": cached,
        }

    ss_pod_performance.__doc__ = (ss_pod_performance.__doc__ or "").format(range_words=RANGE_WORDS)

    # ------------------------------------------------------------------ VAST errors
    def ss_vast_errors(
        start_date: str | None = None,
        end_date: str | None = None,
        demand_tag: str | None = None,
        top: int = 5,
    ) -> dict[str, Any]:
        """VAST error codes by demand tag, with what each code means, the usual cause and fix,
        and the change in error rate vs the previous period.

        demand_tag: id or name to focus on one tag. start_date / end_date: {range_words}.
        """
        start, end = resolve_range(rt, start_date, end_date)
        pstart, pend = previous_period(start, end)
        flt = {Dimension.DEMAND: [demand_tag]} if demand_tag else {}
        codes, cached = _report([Dimension.DEMAND, Dimension.VAST_ERROR_CODE], start, end, flt)
        totals, _ = _report([Dimension.DEMAND], start, end, flt)
        prev, _ = _report([Dimension.DEMAND], pstart, pend, flt)
        prev_by = {r.dimensions["demand"]: r for r in prev}
        by_tag: dict[str, list[MetricRow]] = defaultdict(list)
        for r in codes:
            by_tag[r.dimensions["demand"]].append(r)
        tags: list[dict[str, Any]] = []
        for t in sorted(totals, key=lambda r: -r.errors):
            if not t.errors:
                continue
            name = t.dimensions["demand"]
            p = prev_by.get(name)
            top_codes = sorted(by_tag[name], key=lambda r: -r.errors)[:top]
            tags.append(
                {
                    "demand_tag": name,
                    "errors": round(t.errors),
                    "error_rate": _rate(t.error_rate),
                    "previous_error_rate": _rate(p.error_rate) if p else None,
                    "top_codes": [
                        {
                            "code": r.dimensions["vast_error_code"],
                            "errors": round(r.errors),
                            "share": _rate(r.errors / t.errors),
                            **{
                                k: v
                                for k, v in vars(explain(r.dimensions["vast_error_code"])).items()
                                if k != "code"
                            },
                        }
                        for r in top_codes
                    ],
                }
            )
        rising = [
            t
            for t in tags
            if t["previous_error_rate"] is not None
            and (t["error_rate"] or 0) - t["previous_error_rate"] > 0.05
        ]
        if rising:
            w = rising[0]
            c0 = w["top_codes"][0] if w["top_codes"] else None
            verdict = (
                f"{w['demand_tag']} error rate rose to {fmt_pct(w['error_rate'], False)} "
                f"from {fmt_pct(w['previous_error_rate'], False)}"
                + (f", mostly {c0['code']} ({c0['meaning']}). {c0['fix']}" if c0 else ".")
            )
        elif tags:
            verdict = (
                f"Highest error volume: {tags[0]['demand_tag']} at "
                f"{fmt_pct(tags[0]['error_rate'], False)}; no tag rose sharply."
            )
        else:
            verdict = "No VAST errors in this period."
        return {
            "verdict": verdict,
            "demand_tags": tags,
            "period": {
                "start": start.isoformat(),
                "end": end.isoformat(),
                "timezone": ss().timezone,
            },
            "comparison": {"start": pstart.isoformat(), "end": pend.isoformat()},
            "cached": cached,
        }

    ss_vast_errors.__doc__ = (ss_vast_errors.__doc__ or "").format(range_words=RANGE_WORDS)

    return [
        ToolSpec("ss_report", ss_report, ("yield", "troubleshoot")),
        ToolSpec("ss_supply_demand_map", ss_supply_demand_map, ("adops", "troubleshoot")),
        ToolSpec("ss_demand_scorecard", ss_demand_scorecard, ("yield", "troubleshoot")),
        ToolSpec("ss_pod_performance", ss_pod_performance, ("yield", "troubleshoot")),
        ToolSpec("ss_vast_errors", ss_vast_errors, ("troubleshoot",)),
    ]

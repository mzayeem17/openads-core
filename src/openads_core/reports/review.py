"""Weekly demand-partner review and monthly publisher (site) scorecard."""

from __future__ import annotations

import statistics
from datetime import date, timedelta
from typing import Any

from openads_core.connectors.base import Connector
from openads_core.model import Dimension, MetricRow
from openads_core.reports.data import daily, pts, rnd, window
from openads_core.tools.base import fmt_pct, money, pct_change

# ----------------------------------------------------------------------------- weekly partners

TIMEOUT_HIGH = 0.05
ERROR_HIGH = 0.10
REVENUE_DROP = -0.15
ECPM_DROP = -0.10
SHARE_DROP_PTS = -0.02

ACTIONS = {
    "revenue_down": "Find where the drop sits (site, device, deal) with diagnose_revenue_drop and "
    "ask the partner whether budgets or bidding changed.",
    "share_down": "Check whether another partner is outbidding it or its floors / deal settings "
    "changed.",
    "ecpm_down": "Compare bid prices by site and size; check floors and whether its top buyers "
    "paused.",
    "timeouts_high": "Check the timeout setting and the partner's response times; consider a "
    "lower priority or a shorter timeout if it holds up the auction.",
    "errors_high": "Look at the VAST error codes (ss_vast_errors) and the creative / endpoint "
    "setup with the partner.",
    "win_rate_low": "It bids but rarely wins: check its bid prices against the floor and the "
    "competition.",
    "went_dark": "No revenue this week: check the tag or deal is still live on both sides.",
}


def _partner_rates(r: MetricRow) -> dict[str, float | None]:
    return {
        "fill_rate": r.fill_rate,
        "bid_rate": r.bid_rate,
        "win_rate": r.win_rate,
        "timeout_rate": r.timeout_rate,
        "error_rate": r.error_rate,
    }


def partner_review(c: Connector, end: date) -> dict[str, Any]:
    cur = c.currency
    w0, w1 = (end - timedelta(days=6), end), (end - timedelta(days=13), end - timedelta(days=7))
    series = daily(c, w1[0], end, [Dimension.DEMAND_PARTNER])
    now = {k[0]: window(v, *w0, cur) for k, v in series.items()}
    then = {k[0]: window(v, *w1, cur) for k, v in series.items()}
    tot_now = sum(r.revenue.amount for r in now.values()) or 1.0
    tot_then = sum(r.revenue.amount for r in then.values()) or 1.0
    win_rates = [r.win_rate for r in now.values() if r.win_rate]
    median_win = statistics.median(win_rates) if win_rates else None

    partners: list[dict[str, Any]] = []
    for p in sorted(now, key=lambda p: -now[p].revenue.amount):
        a, b = now[p], then.get(p)
        if not (a.revenue.amount or (b and b.revenue.amount)) and not a.requests:
            continue
        rev_chg = pct_change(a.revenue.amount, b.revenue.amount if b else None)
        ecpm_chg = pct_change(a.ecpm, b.ecpm if b else None)
        share, share_then = a.revenue.amount / tot_now, (b.revenue.amount if b else 0) / tot_then
        rates = _partner_rates(a)
        flags = []
        if b and b.revenue.amount and not a.revenue.amount:
            flags.append("went_dark")
        elif rev_chg is not None and rev_chg <= REVENUE_DROP:
            flags.append("revenue_down")
        if share - share_then <= SHARE_DROP_PTS:
            flags.append("share_down")
        if ecpm_chg is not None and ecpm_chg <= ECPM_DROP:
            flags.append("ecpm_down")
        if (rates["timeout_rate"] or 0) >= TIMEOUT_HIGH:
            flags.append("timeouts_high")
        if (rates["error_rate"] or 0) >= ERROR_HIGH:
            flags.append("errors_high")
        if median_win and rates["win_rate"] is not None and rates["win_rate"] < 0.5 * median_win:
            flags.append("win_rate_low")
        trend = [
            round(series[(p,)].get(w0[0] + timedelta(days=i), _zero(cur)).revenue.amount, 2)
            for i in range(7)
        ]
        partners.append(
            {
                "partner": p,
                "revenue": money(a.revenue.amount, cur),
                "revenue_last_week": money(b.revenue.amount if b else 0.0, cur),
                "revenue_change": rev_chg,
                "share": round(share, 4),
                "share_shift_pts": round(share - share_then, 4),
                "ecpm": None if a.ecpm is None else money(a.ecpm, cur),
                "ecpm_change": ecpm_chg,
                **{k: rnd(v) for k, v in rates.items()},
                "daily_revenue": trend,
                "flags": flags,
                "actions": [ACTIONS[f] for f in flags],
            }
        )
    need = [p for p in partners if p["flags"]]
    total_chg = pct_change(tot_now, tot_then)
    verdict = (
        f"{c.platform.value}: week {w0[0]} to {w0[1]} revenue {tot_now:,.0f} {cur} "
        f"({fmt_pct(total_chg)} w/w) across {len(partners)} partners. "
    )
    if need:
        verdict += f"{len(need)} need attention: " + "; ".join(
            f"{p['partner']} ({', '.join(f.replace('_', ' ') for f in p['flags'])})"
            for p in need[:4]
        )
        verdict += "."
    else:
        verdict += "No partner needs attention."
    return {
        "platform": c.platform.value,
        "account": c.account_id,
        "currency": cur,
        "week": {"start": w0[0].isoformat(), "end": w0[1].isoformat()},
        "previous_week": {"start": w1[0].isoformat(), "end": w1[1].isoformat()},
        "verdict": verdict,
        "revenue": money(tot_now, cur),
        "revenue_change": total_chg,
        "partners": partners,
        "thresholds": {
            "revenue_drop": REVENUE_DROP,
            "ecpm_drop": ECPM_DROP,
            "share_drop_pts": SHARE_DROP_PTS,
            "timeout_rate": TIMEOUT_HIGH,
            "error_rate": ERROR_HIGH,
            "win_rate": "below half the median partner",
        },
    }


def _zero(cur: str) -> MetricRow:
    return MetricRow(revenue={"amount": 0.0, "currency": cur})


# ----------------------------------------------------------------------------- monthly sites

VIEWABILITY_TARGET = 0.70
VIEWABILITY_FLOOR = 0.50
CONCENTRATION = 0.60


def month_bounds(month: date) -> tuple[date, date]:
    start = month.replace(day=1)
    nxt = (start + timedelta(days=32)).replace(day=1)
    return start, nxt - timedelta(days=1)


def _grade(score: int) -> str:
    for g, cut in (("A", 90), ("B", 80), ("C", 70), ("D", 60)):
        if score >= cut:
            return g
    return "F"


def publisher_scorecard(c: Connector, month: date) -> dict[str, Any]:
    cur = c.currency
    start, end = month_bounds(month)
    pstart, pend = month_bounds(start - timedelta(days=1))
    by_site = daily(c, pstart, end, [Dimension.SITE])
    mix = daily(c, start, end, [Dimension.SITE, Dimension.DEMAND_PARTNER])
    days_now = (end - start).days + 1
    days_then = (pend - pstart).days + 1

    cur_rows = {k[0]: window(v, start, end, cur) for k, v in by_site.items()}
    prev_rows = {k[0]: window(v, pstart, pend, cur) for k, v in by_site.items()}
    covered = {d for v in by_site.values() for d in v}
    partial = [
        label
        for label, (s, e) in (("this month", (start, end)), ("previous month", (pstart, pend)))
        if any((s + timedelta(days=i)) not in covered for i in range((e - s).days + 1))
    ]
    fills = [r.fill_rate for r in cur_rows.values() if r.fill_rate is not None]
    median_fill = statistics.median(fills) if fills else None
    total = sum(r.revenue.amount for r in cur_rows.values()) or 1.0

    sites: list[dict[str, Any]] = []
    for s in sorted(cur_rows, key=lambda s: -cur_rows[s].revenue.amount):
        a, b = cur_rows[s], prev_rows.get(s)
        # compare daily averages so months of different length are fair
        rev_d = a.revenue.amount / days_now
        prev_d = (b.revenue.amount / days_then) if b else None
        mom = pct_change(rev_d, prev_d)
        ecpm_mom = pct_change(a.ecpm, b.ecpm if b else None)
        partners = {
            k[1]: window(v, start, end, cur).revenue.amount for k, v in mix.items() if k[0] == s
        }
        ptot = sum(partners.values()) or 1.0
        top = sorted(partners.items(), key=lambda kv: -kv[1])[:3]
        top_share = top[0][1] / ptot if top else 0.0
        score, reasons = 100, []
        if mom is not None and mom <= -0.10:
            score -= 20
            reasons.append(f"revenue per day {fmt_pct(mom)} month on month")
        elif mom is not None and mom <= -0.05:
            score -= 10
            reasons.append(f"revenue per day {fmt_pct(mom)} month on month")
        if median_fill and a.fill_rate is not None and a.fill_rate < median_fill - 0.10:
            score -= 10
            reasons.append(
                f"fill {a.fill_rate * 100:.0f}% vs {median_fill * 100:.0f}% for the median site"
            )
        v = a.viewability_rate
        if v is not None and a.measurable_impressions:
            if v < VIEWABILITY_FLOOR:
                score -= 15
                reasons.append(f"viewability {v * 100:.0f}% (below 50%)")
            elif v < VIEWABILITY_TARGET:
                score -= 5
                reasons.append(f"viewability {v * 100:.0f}% (below the 70% target)")
        if ecpm_mom is not None and ecpm_mom <= -0.10:
            score -= 10
            reasons.append(f"eCPM {fmt_pct(ecpm_mom)} month on month")
        if top_share > CONCENTRATION:
            score -= 10
            reasons.append(f"{top[0][0]} earns {top_share * 100:.0f}% of revenue")
        sites.append(
            {
                "site": s,
                "grade": _grade(score),
                "score": score,
                "revenue": money(a.revenue.amount, cur),
                "share_of_revenue": round(a.revenue.amount / total, 4),
                "revenue_per_day_mom": mom,
                "requests": round(a.requests),
                "impressions": round(a.impressions),
                "fill_rate": rnd(a.fill_rate),
                "fill_rate_mom_pts": pts(a.fill_rate, b.fill_rate if b else None),
                "ecpm": None if a.ecpm is None else money(a.ecpm, cur),
                "ecpm_mom": ecpm_mom,
                "rpm": None if a.rpm is None else money(a.rpm, cur),
                "viewability": rnd(v) if a.measurable_impressions else None,
                "top_partners": [{"partner": p, "share": round(x / ptot, 4)} for p, x in top],
                "what_moved_the_grade": reasons or ["nothing: on or above target everywhere"],
            }
        )
    worst = min(sites, key=lambda s: s["score"]) if sites else None
    verdict = (
        f"{c.platform.value}: {start:%B %Y} revenue {total:,.0f} {cur} across {len(sites)} "
        f"site(s). Grades: " + ", ".join(f"{s['site']} {s['grade']}" for s in sites) + "."
    )
    if worst and worst["score"] < 100:
        verdict += f" Weakest: {worst['site']} ({'; '.join(worst['what_moved_the_grade'])})."
    return {
        "platform": c.platform.value,
        "account": c.account_id,
        "currency": cur,
        "month": f"{start:%Y-%m}",
        "compared_with": f"{pstart:%Y-%m}",
        "verdict": verdict,
        "sites": sites,
        "grading": "Start at 100. Revenue per day down ≥10% −20 (≥5% −10); fill 10 pts under "
        "the median site −10; viewability under 50% −15 (under 70% −5); eCPM down ≥10% −10; one "
        "partner over 60% of revenue −10. A ≥ 90, B ≥ 80, C ≥ 70, D ≥ 60.",
        "notes": [
            f"Data does not cover the whole {p}; revenue is compared per day." for p in partial
        ],
    }

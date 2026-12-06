"""Morning summary: yesterday vs the same weekday last week and vs the usual weekday, the revenue
bridge, top movers, the partner mix shift and anything outside its normal range."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from openads_core.analysis.baseline import DEFAULT_Z, weekday_baseline
from openads_core.analysis.bridge import revenue_bridge
from openads_core.connectors.base import Connector
from openads_core.model import Dimension
from openads_core.reports.data import daily, pts, rnd, side, window
from openads_core.tools.base import fmt_pct, money, pct_change

MOVER_DIMS = (Dimension.SITE, Dimension.AD_UNIT, Dimension.DEMAND_PARTNER, Dimension.DEVICE)
HEADLINE = ("revenue", "requests", "impressions", "fill_rate", "ecpm", "viewability_rate")
DRIVER_WORDS = {"requests": "request volume", "fill": "fill rate", "ecpm": "eCPM"}
MIX_SHIFT_PTS = 0.02  # report partner share moves of 2 points or more


def _metrics(r: Any) -> dict[str, Any]:
    return {
        "revenue": r.revenue.amount,
        "requests": r.requests,
        "impressions": r.impressions,
        "fill_rate": r.fill_rate,
        "ecpm": r.ecpm,
        "viewability_rate": r.viewability_rate,
    }


def platform_summary(c: Connector, day: date, top: int = 5) -> dict[str, Any]:
    cur = c.currency
    last_week = day - timedelta(days=7)
    start = day - timedelta(days=28)

    totals = daily(c, start, day).get((), {})
    y, lw = window(totals, day, day, cur), window(totals, last_week, last_week, cur)
    ym, lwm = _metrics(y), _metrics(lw)
    headline: dict[str, Any] = {}
    anomalies: list[dict[str, Any]] = []
    for m in HEADLINE:
        b = weekday_baseline({d: r.measure(m) for d, r in totals.items()}, day)
        rate = m in ("fill_rate", "viewability_rate")
        headline[m] = {
            "yesterday": rnd(ym[m]),
            "last_week": rnd(lwm[m]),
            "vs_last_week": pts(ym[m], lwm[m]) if rate else pct_change(ym[m], lwm[m]),
            "usual": rnd(b.expected),
            "vs_usual": rnd(b.change),
        }
        if m != "viewability_rate" and b.history_days >= 2 and b.is_anomaly(DEFAULT_Z):
            anomalies.append(
                {"scope": "total", "metric": m, "change": rnd(b.change), "z": rnd(b.z, 1)}
            )
    for k in ("revenue",):
        headline[k] = {
            **headline[k],
            "yesterday": money(ym[k], cur),
            "last_week": money(lwm[k], cur),
            "usual": None if headline[k]["usual"] is None else money(headline[k]["usual"], cur),
        }
    bridge = revenue_bridge(side(lw), side(y))
    total_usual = weekday_baseline(_rev(totals), day).expected or 1.0

    movers: list[dict[str, Any]] = []
    mix: list[dict[str, Any]] = []
    for dim in MOVER_DIMS:
        series = daily(c, start, day, [dim])
        for key, by_day in series.items():
            a, b_ = window(by_day, day, day, cur), window(by_day, last_week, last_week, cur)
            change = a.revenue.amount - b_.revenue.amount
            if not (a.revenue.amount or b_.revenue.amount):
                continue
            usual = weekday_baseline({d: r.revenue.amount for d, r in by_day.items()}, day)
            br = revenue_bridge(side(b_), side(a))
            movers.append(
                {
                    "dimension": dim.value,
                    "value": key[0],
                    "revenue": money(a.revenue.amount, cur),
                    "change": money(change, cur),
                    "change_pct": pct_change(a.revenue.amount, b_.revenue.amount),
                    "vs_usual": rnd(usual.change),
                    "driver": br.main_driver,
                }
            )
            if (
                usual.history_days >= 2
                and usual.is_anomaly(DEFAULT_Z)
                and usual.expected
                and usual.expected >= 0.02 * total_usual
            ):
                anomalies.append(
                    {
                        "scope": f"{dim.value}={key[0]}",
                        "metric": "revenue",
                        "change": rnd(usual.change),
                        "z": rnd(usual.z, 1),
                    }
                )
        if dim == Dimension.DEMAND_PARTNER:
            mix = _mix(series, day, last_week, cur)
    movers.sort(key=lambda m: -abs(m["change"]["amount"]))
    down = [m for m in movers if m["change"]["amount"] < 0][:top]
    up = [m for m in movers if m["change"]["amount"] > 0][:top]
    anomalies.sort(key=lambda a: a["z"] if a["z"] is not None else 0)

    verdict = _verdict(c, day, headline, bridge.main_driver, bridge.change, down, up, mix, cur)
    return {
        "platform": c.platform.value,
        "account": c.account_id,
        "currency": cur,
        "timezone": c.timezone,
        "verdict": verdict,
        "headline": headline,
        "bridge_vs_last_week": {
            "change": money(bridge.change, cur),
            "requests_effect": money(bridge.requests_effect, cur),
            "fill_effect": money(bridge.fill_effect, cur),
            "ecpm_effect": money(bridge.ecpm_effect, cur),
            "main_driver": bridge.main_driver,
        },
        "top_movers_down": down,
        "top_movers_up": up,
        "partner_mix": mix,
        "anomalies": anomalies,
    }


def _rev(totals: dict[date, Any]) -> dict[date, float | None]:
    return {d: r.revenue.amount for d, r in totals.items()}


def _mix(series: Any, day: date, last_week: date, cur: str) -> list[dict[str, Any]]:
    now = {k[0]: window(v, day, day, cur).revenue.amount for k, v in series.items()}
    then = {k[0]: window(v, last_week, last_week, cur).revenue.amount for k, v in series.items()}
    tn, tt = sum(now.values()) or 1.0, sum(then.values()) or 1.0
    out = []
    for p in sorted(set(now) | set(then), key=lambda p: -now.get(p, 0.0)):
        s_now, s_then = now.get(p, 0.0) / tn, then.get(p, 0.0) / tt
        if not (now.get(p) or then.get(p)):
            continue
        shift = round(s_now - s_then, 4)
        out.append(
            {
                "partner": p,
                "share": round(s_now, 4),
                "share_last_week": round(s_then, 4),
                "shift_pts": shift,
                "notable": abs(shift) >= MIX_SHIFT_PTS,
            }
        )
    return out


def _verdict(
    c: Connector,
    day: date,
    h: dict[str, Any],
    driver: str,
    change: float,
    down: list[dict[str, Any]],
    up: list[dict[str, Any]],
    mix: list[dict[str, Any]],
    cur: str,
) -> str:
    rev = h["revenue"]
    parts = [
        f"{c.platform.value}: revenue {day:%a} {day} {rev['yesterday']['amount']:,.0f} {cur}, "
        f"{fmt_pct(rev['vs_last_week'])} vs last {day:%A}"
        + (f" and {fmt_pct(rev['vs_usual'])} vs the usual {day:%A}" if rev["vs_usual"] else "")
        + "."
    ]
    if abs(change) > 0:
        parts.append(f"Mostly {DRIVER_WORDS[driver]}.")
    top = (down if change < 0 else up) or down or up
    if top:
        m = top[0]
        parts.append(
            f"Biggest mover: {m['dimension']} {m['value']} {m['change']['amount']:+,.0f} {cur} "
            f"({fmt_pct(m['change_pct'])})."
        )
    shifts = [x for x in mix if x["notable"]]
    if shifts:
        s = max(shifts, key=lambda x: abs(x["shift_pts"]))
        parts.append(
            f"Mix: {s['partner']} {s['shift_pts'] * 100:+.1f} pts of revenue share "
            f"({s['share'] * 100:.0f}% now)."
        )
    return " ".join(parts)


def slack_text(day: date, platforms: list[dict[str, Any]]) -> str:
    lines = [f"*Morning yield summary – {day:%a} {day}*"]
    for p in platforms:
        cur = p["currency"]
        lines.append("")
        lines.append(f"*{p['platform']}* · {p['account']} ({p['timezone']})")
        lines.append(p["verdict"])
        h = p["headline"]
        lines.append(
            f"Revenue {h['revenue']['yesterday']['amount']:,.0f} {cur} "
            f"({fmt_pct(h['revenue']['vs_last_week'])} w/w) · fill "
            f"{fmt_pct(h['fill_rate']['yesterday'], False)} "
            f"({_pts(h['fill_rate']['vs_last_week'])}) · eCPM "
            f"{(h['ecpm']['yesterday'] or 0):.2f} {cur} ({fmt_pct(h['ecpm']['vs_last_week'])})"
        )
        for m in p["top_movers_down"][:3]:
            lines.append(
                f"  ▼ {m['dimension']} {m['value']}: {m['change']['amount']:+,.0f} {cur} "
                f"({fmt_pct(m['change_pct'])}, {DRIVER_WORDS[m['driver']]})"
            )
        for m in p["top_movers_up"][:2]:
            lines.append(
                f"  ▲ {m['dimension']} {m['value']}: {m['change']['amount']:+,.0f} {cur} "
                f"({fmt_pct(m['change_pct'])})"
            )
        if p["anomalies"]:
            lines.append(
                "  Outside normal range: "
                + "; ".join(
                    f"{a['scope']} {a['metric']} {fmt_pct(a['change'])}" for a in p["anomalies"][:4]
                )
            )
    return "\n".join(lines)


def _pts(x: float | None) -> str:
    return "n/a" if x is None else f"{x * 100:+.1f} pts"

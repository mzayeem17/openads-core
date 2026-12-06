"""Likely-cause hints for one entity's gap, read from the shape of the data.

Each detector looks for the pattern a cause leaves behind (see research-notes.md):

* time zone      – daily gaps that swing and cancel; partner day ≈ a blend of two ad-server days
* counting method – the gap sits on one device and is steady day to day (served vs rendered)
* IVT filtering  – the partner's own IVT column explains the gap, or a steady gap everywhere
* viewability    – the partner's count matches the ad server's viewable impressions
* sudden change  – the gap steps up on one day (look at changes made around then)
* geo            – countries disagree in opposite directions while the total agrees
* pricing        – the spend gap differs from the impression gap
* missing days   – one side has days the other lacks

Hints rank candidates; they do not prove a cause.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from openads_core.reconcile.compare import Cell, Key, Ledger, gap, rollup

DEVICE_WHY = {
    "mobile": "Mobile web and in-app ads are often served but never rendered (fast scrolling, "
    "background tabs, SDK pre-caching). One side counts on serve, the other on render.",
    "ctv": "On CTV and SSAI the impression beacon fires from the player or the stitching server; "
    "if one side counts on ad decision and the other on the beacon, they differ.",
    "tablet": "Tablet apps pre-cache and render late, like mobile apps.",
    "desktop": "On desktop, ad blockers and slow third-party tags drop impressions after the ad "
    "server has counted them.",
}


@dataclass
class Hint:
    cause: str
    label: str
    confidence: str  # high | medium | low
    evidence: str
    how_to_check: str
    details: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "cause": self.cause,
            "label": self.label,
            "confidence": self.confidence,
            "evidence": self.evidence,
            "how_to_check": self.how_to_check,
        }
        if self.details:
            d["details"] = self.details
        return d


_RANK = {"high": 0, "medium": 1, "low": 2}


def pct(x: float | None) -> str:
    return "n/a" if x is None else f"{x * 100:.1f}%"


def _daily(ledger: Ledger) -> list[tuple[date, float, float]]:
    cells = rollup(ledger, ("date",))
    return sorted((k.date, c.ours, c.theirs) for k, c in cells.items() if k.date is not None)


# ----------------------------------------------------------------------------- detectors


def time_zone(
    ledger: Ledger, total: Cell, threshold: float, edges: dict[date, float] | None = None
) -> Hint | None:
    """``edges`` holds ad-server counts for the day before and after the period, so the first and
    last day can be fitted too (a shift shows most clearly there when delivery is steady)."""
    days = _daily(ledger)
    if len(days) < 7:
        return None
    ours = {d: o for d, o, _ in days}
    theirs = {d: t for d, _, t in days}
    around = {**(edges or {}), **ours}
    daily_gaps = [gap(o, t) for _, o, t in days if o]
    mean_abs = statistics.mean(abs(g) for g in daily_gaps if g is not None) if daily_gaps else 0.0
    edge_gaps = [g for g in (daily_gaps[0], daily_gaps[-1]) if g is not None] if daily_gaps else []
    if mean_abs < 0.03 and not any(abs(g) > threshold for g in edge_gaps):
        return None

    def sse(direction: int, f: float) -> tuple[float, int]:
        pairs = []
        for d in ours:
            nb = d + timedelta(days=direction)
            if nb not in around:
                continue
            pairs.append(((1 - f) * ours[d] + f * around[nb], theirs[d]))
        if not pairs:
            return float("inf"), 0
        num = sum(x * y for x, y in pairs)
        den = sum(x * x for x, _ in pairs) or 1.0
        k = num / den
        return sum((y - k * x) ** 2 for x, y in pairs), len(pairs)

    edge = _edge_shift(days, daily_gaps, total, threshold)
    if edge:
        return edge
    base, _ = sse(-1, 0.0)
    best = min(
        ((sse(s, h / 24)[0], s, h) for s in (-1, 1) for h in range(1, 13)), key=lambda x: x[0]
    )
    err, direction, hours = best
    if base <= 0 or err > 0.5 * base:
        return None
    swings = sum(1 for g in daily_gaps if g is not None and abs(g) > threshold)
    ahead = "ahead of" if direction == -1 else "behind"
    return Hint(
        cause="time_zone",
        label=f"Time zone: the partner's day looks about {hours} h {ahead} the ad server's",
        confidence="high" if (total.gap is not None and abs(total.gap) <= threshold) else "medium",
        evidence=(
            f"Daily gaps average {pct(mean_abs)} ({swings} day(s) over the threshold, first day "
            f"{pct(edge_gaps[0] if edge_gaps else None)}) but the "
            f"period total is {pct(total.gap)}. Shifting {hours} h of each day "
            f"{'from the previous' if direction == -1 else 'from the next'} day explains "
            f"{(1 - err / base) * 100:.0f}% of the daily differences."
        ),
        how_to_check="Ask which time zone the partner reports in (often UTC) and re-pull both "
        "reports in the same zone, or compare weekly totals instead of days.",
        details={"offset_hours": hours if direction == -1 else -hours},
    )


def _edge_shift(
    days: list[tuple[date, float, float]],
    daily_gaps: list[float | None],
    total: Cell,
    threshold: float,
) -> Hint | None:
    """The first (or last) day is short by a whole number of hours and the days between agree:
    the partner's day starts at a different midnight, so part of an edge day is outside its
    report."""
    gaps = [g for g in daily_gaps if g is not None]
    if len(gaps) < 7:
        return None
    middle = gaps[1:-1]
    if statistics.mean(abs(g) for g in middle) >= 0.03:
        return None
    for pos, g in (("first", gaps[0]), ("last", gaps[-1])):
        hours = round(abs(g) * 24)
        if abs(g) > threshold and 1 <= hours <= 12 and abs(abs(g) * 24 - hours) < 0.35:
            d = days[0][0] if pos == "first" else days[-1][0]
            side = "fewer" if g > 0 else "more"
            return Hint(
                cause="time_zone",
                label=f"Time zone: the partner's day boundary is about {hours} h off "
                "the ad server's",
                confidence="high"
                if (total.gap is not None and abs(total.gap) <= threshold)
                else "medium",
                evidence=(
                    f"The {pos} day ({d}) has {pct(abs(g))} {side} partner impressions, about "
                    f"{hours} of 24 "
                    "hours, while the days in between agree (mean gap "
                    f"{pct(statistics.mean(abs(x) for x in middle))}) "
                    f"and the period total is {pct(total.gap)}. That is what a report in another "
                    "time zone "
                    "(e.g. UTC vs America/New_York, 5 h) looks like at the edge of the window or "
                    "flight."
                ),
                how_to_check="Ask which time zone the partner reports in (often UTC), "
                "re-pull both reports "
                "in the same zone, and compare whole weeks or the full flight instead of single "
                "days.",
                details={"offset_hours": hours, "edge_day": d.isoformat()},
            )
    return None


def device_counting(ledger: Ledger, threshold: float, min_volume: float) -> Hint | None:
    by_dev = rollup(ledger, ("device",))
    devs = {k.device: c for k, c in by_dev.items() if k.device and c.ours >= min_volume}
    if len(devs) < 2:
        return None
    off = {d: c for d, c in devs.items() if c.gap is not None and abs(c.gap) > threshold}
    ok = {d: c for d, c in devs.items() if d not in off}
    if len(off) != 1 or not ok:
        return None
    dev, cell = next(iter(off.items()))
    daily = rollup({k: c for k, c in ledger.items() if k.device == dev}, ("date",))
    gaps = [c.gap for c in daily.values() if c.gap is not None and c.ours >= min_volume / 30]
    steady = len(gaps) >= 5 and statistics.pstdev(gaps) < 0.05
    others = ", ".join(f"{d} {pct(c.gap)}" for d, c in sorted(ok.items()))
    return Hint(
        cause="counting_method",
        label=f"Counting method on {dev}: served vs rendered",
        confidence="high" if steady else "medium",
        evidence=(
            f"{dev} is {pct(cell.gap)} apart ({cell.ours:,.0f} vs {cell.theirs:,.0f}) while the "
            "other "
            f"devices agree ({others})"
            + (
                f"; the {dev} gap is steady every day (sd {pct(statistics.pstdev(gaps))})."
                if steady
                else "."
            )
            + f" {DEVICE_WHY.get(dev or '', '')}"
        ),
        how_to_check=f"Ask the partner how it counts {dev} impressions (on serve, on render, "
        "on viewable-eligible). Load a test ad on a real device and compare the ad-server "
        "impression with the partner's pixel or SDK event.",
        details={"device": dev, "gap": round(cell.gap or 0, 4), "steady": steady},
    )


def ivt(total: Cell, threshold: float) -> Hint | None:
    share = total.ivt_share
    g = total.gap
    if share is not None and g is not None and share > 0.005:
        explained = abs(g - share) <= 0.025
        if not explained and abs(g) <= threshold:
            return None
        share_of_gap = share / g if g else 0.0
        return Hint(
            cause="ivt_filtering",
            label="IVT filtering: the partner removes invalid traffic before reporting",
            confidence="high" if explained else ("medium" if share_of_gap >= 0.3 else "low"),
            evidence=(
                f"The partner's own report removes {pct(share)} as IVT; the gap is {pct(g)}"
                + (
                    ", so IVT explains almost all of it."
                    if explained
                    else f", so IVT explains about {share / g * 100:.0f}% of it."
                    if g
                    else "."
                )
            ),
            how_to_check="Ask for the GIVT / SIVT split and the vendor that filters it. Check the "
            "ad server's own IVT filtering for the same traffic; if the partner's SIVT rate is "
            "far above yours, look at the supply sources behind it.",
            details={"ivt_share": round(share, 4)},
        )
    return None


def steady_everywhere(
    ledger: Ledger, total: Cell, threshold: float, min_volume: float
) -> Hint | None:
    """A similar gap on every device, country and day: methodology or filtering, not one tag."""
    g = total.gap
    if g is None or abs(g) <= threshold or total.theirs_ivt is not None:
        return None
    slices = []
    for dim in ("device", "country"):
        for k, c in rollup(ledger, (dim,)).items():
            if getattr(k, dim) and c.ours >= min_volume and c.gap is not None:
                slices.append(c.gap)
    days = [c.gap for c in rollup(ledger, ("date",)).values() if c.gap is not None]
    if len(days) < 5 or statistics.pstdev(days) > 0.05:
        return None
    if slices and (max(slices) - min(slices)) > 0.06:
        return None
    return Hint(
        cause="methodology",
        label="Methodology or filtering: the same gap everywhere",
        confidence="medium",
        evidence=f"The gap is {pct(g)} and about the same on every day"
        + (" and every device / country." if slices else "."),
        how_to_check="Compare the two counting definitions (served, rendered, viewable, "
        "IVT-filtered) and the report scope (filters, deals, creatives included).",
    )


def viewability(total: Cell, threshold: float) -> Hint | None:
    g = total.gap
    if g is None or abs(g) <= threshold or not total.ours_viewable:
        return None
    vg = gap(total.ours_viewable, total.theirs)
    if vg is None or abs(vg) > 0.05:
        return None
    return Hint(
        cause="viewability",
        label="Viewability: the partner seems to count only viewable impressions",
        confidence="medium",
        evidence=f"The partner's {total.theirs:,.0f} is within {pct(abs(vg))} of the ad server's "
        f"viewable impressions ({total.ours_viewable:,.0f}).",
        how_to_check="Check whether the partner's report is viewable or measured impressions, and "
        "where its viewability tag sits (in the creative vs wrapping it).",
    )


def sudden_change(ledger: Ledger, threshold: float, changes: list[dict[str, Any]]) -> Hint | None:
    days = [(d, gap(o, t)) for d, o, t in _daily(ledger) if o]
    series = [(d, g) for d, g in days if g is not None]
    if len(series) < 6:
        return None
    best: tuple[float, int] | None = None
    for i in range(3, len(series) - 2):
        before = [g for _, g in series[:i]]
        after = [g for _, g in series[i:]]
        diff = statistics.mean(after) - statistics.mean(before)
        spread = max(statistics.pstdev(before), statistics.pstdev(after))
        if (
            abs(diff) > threshold
            and spread < abs(diff) / 3
            and (best is None or abs(diff) > abs(best[0]))
        ):
            best = (diff, i)
    if best is None:
        return None
    diff, i = best
    onset = series[i][0]
    gap_before = statistics.mean(g for _, g in series[:i])
    gap_after = statistics.mean(g for _, g in series[i:])
    near = [
        c for c in changes if onset - timedelta(days=3) <= date.fromisoformat(c["at"][:10]) <= onset
    ]
    ev = (
        f"The gap was {pct(gap_before)} until {series[i - 1][0]} "
        f"and {pct(gap_after)} from {onset} on."
    )
    if near:
        ev += " Changes around then: " + "; ".join(
            f"{c['at'][:16]} {c['action']} {c.get('field') or ''}".strip() for c in near[:3]
        )
    return Hint(
        cause="sudden_change",
        label=f"Sudden change on {onset}: something broke or changed that day",
        confidence="high",
        evidence=ev + ".",
        how_to_check="Compare the tag, creative and trackers before and after that date (ad "
        "server change history, the partner's change log). Load the ad on a live page or "
        "device and check that the partner's impression pixel still fires.",
        details={
            "onset": onset.isoformat(),
            "gap_before": round(gap_before, 4),
            "gap_after": round(gap_after, 4),
            "changes": near[:3],
        },
    )


def geo(ledger: Ledger, total: Cell, threshold: float, min_volume: float) -> Hint | None:
    by = {
        k.country: c
        for k, c in rollup(ledger, ("country",)).items()
        if k.country and c.ours >= min_volume
    }
    if len(by) < 2 or total.gap is None or abs(total.gap) > threshold:
        return None
    hi = [(k, c) for k, c in by.items() if c.gap is not None and c.gap > threshold]
    lo = [(k, c) for k, c in by.items() if c.gap is not None and c.gap < -threshold]
    if not (hi and lo):
        return None
    return Hint(
        cause="geo",
        label="Geo definitions: the two sides place the same users in different countries",
        confidence="medium",
        evidence=f"Total agrees ({pct(total.gap)}) but "
        + ", ".join(f"{k} {pct(c.gap)}" for k, c in hi + lo)
        + " disagree in opposite directions.",
        how_to_check="Compare the IP-to-geo providers; check VPN / proxy traffic and border "
        "regions.",
    )


def pricing(total: Cell) -> Hint | None:
    g, rg = total.gap, total.revenue_gap
    if g is None or rg is None or abs(rg - g) <= 0.05:
        return None
    return Hint(
        cause="pricing",
        label="Pricing: spend differs more (or less) than impressions",
        confidence="medium",
        evidence=f"Impressions are {pct(g)} apart but spend is {pct(rg)} apart.",
        how_to_check="Compare the CPM each side applies: gross vs net of fees, revenue share, "
        "rate-card changes mid-flight, currency conversion.",
        details={"impression_gap": round(g, 4), "spend_gap": round(rg, 4)},
    )


def missing_days(ledger: Ledger, min_volume: float) -> Hint | None:
    cells = rollup(ledger, ("date",))
    only_ours = sorted(
        k.date for k, c in cells.items() if k.date and c.ours >= min_volume / 30 and not c.theirs
    )
    only_theirs = sorted(k.date for k, c in cells.items() if k.date and c.theirs and not c.ours)
    if not only_ours and not only_theirs:
        return None
    parts = []
    if only_ours:
        parts.append(
            f"{len(only_ours)} day(s) with delivery only on the ad server "
            f"({', '.join(map(str, only_ours[:5]))})"
        )
    if only_theirs:
        parts.append(
            f"{len(only_theirs)} day(s) only in the partner report "
            f"({', '.join(map(str, only_theirs[:5]))})"
        )
    return Hint(
        cause="missing_days",
        label="Report scope: days missing on one side",
        confidence="high",
        evidence="; ".join(parts) + ".",
        how_to_check="Re-pull both reports for exactly the same dates; check whether the partner's "
        "data for recent days is final.",
    )


GENERIC = [
    (
        "Creative setup",
        "Check the creative wrapper, click and impression macros, and that the partner's tag is "
        "the one trafficked.",
    ),
    (
        "Latency and ad blockers",
        "Third-party ads load after the ad server counts; users leave or block them. Expect a "
        "few percent, up to ~20 % with third-party creatives.",
    ),
    ("Passbacks and chains", "Each extra third-party hop adds loss."),
    (
        "Third-party targeting or frequency caps",
        "The partner may refuse to serve (day / time targeting, caps) after the ad server "
        "counted the impression.",
    ),
]


def hints_for(
    ledger: Ledger,
    total: Cell,
    *,
    threshold: float,
    min_volume: float,
    changes: list[dict[str, Any]] | None = None,
    edges: dict[date, float] | None = None,
) -> list[Hint]:
    found = [
        h
        for h in (
            time_zone(ledger, total, threshold, edges),
            ivt(total, threshold),
            device_counting(ledger, threshold, min_volume),
            viewability(total, threshold),
            sudden_change(ledger, threshold, changes or []),
            geo(ledger, total, threshold, min_volume),
            pricing(total),
            missing_days(ledger, min_volume),
        )
        if h is not None
    ]
    if not any(
        h.cause in ("time_zone", "sudden_change", "counting_method", "ivt_filtering") for h in found
    ):
        s = steady_everywhere(ledger, total, threshold, min_volume)
        if s:
            found.append(s)
    if total.ours < min_volume:
        found.append(
            Hint(
                cause="low_volume",
                label="Low volume: small numbers make large percentages",
                confidence="medium",
                evidence=f"Only {total.ours:,.0f} ad-server impressions in the period.",
                how_to_check="Judge the gap in impressions, not percent, or widen the date range.",
            )
        )
    found.sort(key=lambda h: _RANK[h.confidence])
    return found


def generic_checks() -> list[dict[str, str]]:
    return [{"cause": c, "how_to_check": how} for c, how in GENERIC]


def entity_ledger(ledger: Ledger, entity: str) -> Ledger:
    return {k: c for k, c in ledger.items() if k.entity == entity}


__all__ = ["Hint", "Key", "entity_ledger", "generic_checks", "hints_for"]

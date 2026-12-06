"""Ad refresh and lazy-load impact, judged on the whole page (the author's method).

Page RPM = revenue ÷ page views × 1,000, read with viewability, impressions per page view and
eCPM, on comparable traffic: a control group, or the period before the change. More impressions
only help if the page earns more without weakening the inventory.
"""

from __future__ import annotations

import csv
import io
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from typing import Any

from openads_core.reconcile.importer import ReportImportError, _sniff, load_text, parse_number

COLUMNS: dict[str, tuple[str, ...]] = {
    "group": ("test group", "test_group", "group", "variant", "arm", "period", "phase", "cohort"),
    "refresh": (
        "refresh count",
        "refresh_count",
        "refresh",
        "refresh number",
        "refresh_index",
        "refresh level",
        "rfc",
    ),
    "date": ("date", "day"),
    "page_views": ("page views", "page_views", "pageviews", "views", "screen page views"),
    "requests": ("ad requests", "ad_requests", "requests", "total ad requests"),
    "impressions": ("impressions", "ad impressions", "total impressions", "ad server impressions"),
    "revenue": (
        "revenue",
        "revenue usd",
        "revenue_usd",
        "estimated revenue",
        "earnings",
        "total revenue",
        "cpm and cpc revenue",
    ),
    "measurable": (
        "measurable impressions",
        "measurable_impressions",
        "active view measurable impressions",
        "eligible impressions",
    ),
    "viewable": (
        "viewable impressions",
        "viewable_impressions",
        "active view viewable impressions",
    ),
    "clicks": ("clicks", "total clicks"),
}

CONTROL_WORDS = ("control", "before", "baseline", "off", "a", "pre", "holdout", "no refresh")
RPM_MOVE = 0.02  # page RPM must move at least 2 % to count
VIEW_DROP_PTS = 0.05  # a viewability drop of 5+ points makes a gain "mixed"
ECPM_DROP = 0.15  # so does an eCPM drop of 15+ %
CAP_VIEWABILITY = 0.50
CAP_ECPM_SHARE = 0.40  # a refresh level must earn at least 40 % of the first impression's eCPM

CHECKS = [
    {
        "check": "Watch the page",
        "how": "Test visible and out-of-view slots, background tabs and long sessions; check "
        "layout shift and loading on mobile.",
    },
    {
        "check": "Match the declaration",
        "how": "Declare the refreshing inventory, the trigger and the minimum interval in Ad "
        "Manager exactly as the page behaves; the declaration does not implement refresh. Check "
        "each buyer's and platform's refresh rules.",
    },
    {
        "check": "Keep a comparison",
        "how": "Keep a control (or a matched before period), record other changes made at the "
        "same time, and decide in advance when to pause or roll back.",
    },
]


@dataclass
class Agg:
    page_views: float = 0.0
    requests: float = 0.0
    impressions: float = 0.0
    revenue: float = 0.0
    measurable: float = 0.0
    viewable: float = 0.0
    clicks: float = 0.0
    days: int = 0

    def add(self, r: dict[str, float]) -> None:
        for k in (
            "page_views",
            "requests",
            "impressions",
            "revenue",
            "measurable",
            "viewable",
            "clicks",
        ):
            setattr(self, k, getattr(self, k) + r.get(k, 0.0))

    def metrics(self, use_page_views: bool) -> dict[str, float | None]:
        base = self.page_views if use_page_views else self.requests
        view_base = self.measurable or self.impressions
        return {
            "page_views": round(self.page_views) if use_page_views else None,
            "ad_requests": round(self.requests),
            "impressions": round(self.impressions),
            "revenue": round(self.revenue, 2),
            "page_rpm" if use_page_views else "request_rpm": _r(self.revenue / base * 1000, 4)
            if base
            else None,
            "impressions_per_page_view": _r(self.impressions / self.page_views, 3)
            if use_page_views and self.page_views
            else None,
            "requests_per_page_view": _r(self.requests / self.page_views, 3)
            if use_page_views and self.page_views
            else None,
            "fill_rate": _r(self.impressions / self.requests) if self.requests else None,
            "ecpm": _r(self.revenue / self.impressions * 1000) if self.impressions else None,
            "viewability": _r(self.viewable / view_base) if self.viewable and view_base else None,
            "ctr": _r(self.clicks / self.impressions, 5) if self.impressions else None,
        }


def _r(x: float, n: int = 4) -> float:
    return round(x, n)


def _norm(h: str) -> str:
    return re.sub(r"\s+", " ", h.strip().lower().replace("_", " ").replace("(usd)", "")).strip()


def _columns(headers: list[str]) -> dict[str, int]:
    normed = [_norm(h) for h in headers]
    out: dict[str, int] = {}
    for canon, names in COLUMNS.items():
        for n in names:
            n2 = _norm(n)
            if n2 in normed and normed.index(n2) not in out.values():
                out[canon] = normed.index(n2)
                break
    return out


@dataclass
class TestTable:
    rows: list[dict[str, Any]]
    has_page_views: bool
    has_refresh: bool
    has_group: bool


def read_test(source: str) -> TestTable:
    text = load_text(source).lstrip("﻿")
    if not text.strip():
        raise ReportImportError("the report is empty")
    raw = [r for r in csv.reader(io.StringIO(text), _sniff(text)) if any(c.strip() for c in r)]
    hi = next((i for i, r in enumerate(raw[:30]) if len(_columns(r)) >= 3), None)
    if hi is None:
        raise ReportImportError(
            "no header row with impressions, revenue and a group / period / refresh column"
        )
    cols = _columns(raw[hi])
    missing = [c for c in ("impressions", "revenue") if c not in cols]
    if missing:
        raise ReportImportError(f"missing column(s): {', '.join(missing)}")
    if "group" not in cols and "refresh" not in cols:
        raise ReportImportError(
            "need a column that says which group or period each row is (test_group, variant, "
            "period: control / test or before / after) or a refresh_count column"
        )
    rows = []
    for r in raw[hi + 1 :]:
        rec: dict[str, Any] = {}
        for k, i in cols.items():
            v = r[i].strip() if i < len(r) else ""
            if k in ("group", "refresh", "date"):
                rec[k] = v
            else:
                rec[k] = parse_number(v) or 0.0
        if str(rec.get("group", "")).lower() in ("total", "grand total"):
            continue
        rows.append(rec)
    return TestTable(
        rows=rows,
        has_page_views="page_views" in cols and any(r.get("page_views") for r in rows),
        has_refresh="refresh" in cols,
        has_group="group" in cols,
    )


def _control(groups: list[str]) -> str:
    for g in groups:
        if g.strip().lower() in CONTROL_WORDS or g.strip().lower().startswith(
            ("control", "before")
        ):
            return g
    return groups[0]


def _level_key(level: str) -> tuple[int, str]:
    m = re.match(r"\d+", level)
    return (int(m.group()) if m else 999, level)


def analyse(table: TestTable, change: str = "the change") -> dict[str, Any]:
    pv = table.has_page_views
    groups: dict[str, Agg] = defaultdict(Agg)
    levels: dict[str, Agg] = defaultdict(Agg)
    for r in table.rows:
        g = r.get("group") or "all"
        groups[g].add(r)
        if table.has_refresh:
            lvl = str(r.get("refresh") or "0")
            if not table.has_group or g != _control(sorted(groups)):
                levels[lvl].add(r)
    if table.has_group and len(groups) >= 2:
        ctrl = _control(list(groups))
        tests = [g for g in groups if g != ctrl]
    else:
        ctrl, tests = None, []

    rate_name = "page_rpm" if pv else "request_rpm"
    result: dict[str, Any] = {
        "measure": "page RPM (revenue ÷ page views × 1,000)"
        if pv
        else "revenue per 1,000 ad requests (no page views in the report)",
        "groups": {g: a.metrics(pv) for g, a in groups.items()},
    }
    assumptions = []
    if not pv:
        assumptions.append(
            "No page views: compared revenue per 1,000 ad requests instead. That understates a "
            "lazy-load change (it cuts requests on purpose) and overstates refresh (it adds "
            "requests). Add a page_views column from analytics to judge the page."
        )
    verdicts = []
    for t in tests:
        assert ctrl is not None
        c, x = groups[ctrl].metrics(pv), groups[t].metrics(pv)
        rpm_c, rpm_t = c[rate_name], x[rate_name]
        rpm_chg = (rpm_t / rpm_c - 1) if rpm_c and rpm_t is not None else None
        view_pts = (
            x["viewability"] - c["viewability"]
            if x["viewability"] is not None and c["viewability"] is not None
            else None
        )
        ecpm_chg = (
            round(x["ecpm"] / c["ecpm"] - 1, 4) if c["ecpm"] and x["ecpm"] is not None else None
        )
        ipv_c, ipv_x = c.get("impressions_per_page_view"), x.get("impressions_per_page_view")
        ipv_chg = ipv_x / ipv_c - 1 if ipv_c and ipv_x is not None else None
        worse = []
        if view_pts is not None and view_pts <= -VIEW_DROP_PTS:
            worse.append(f"viewability {view_pts * 100:+.1f} pts")
        if ecpm_chg is not None and ecpm_chg <= -ECPM_DROP:
            worse.append(f"eCPM {ecpm_chg * 100:+.1f}%")
        if rpm_chg is None:
            v = "unknown"
        elif rpm_chg >= RPM_MOVE:
            v = "mixed" if worse else "helps"
        elif rpm_chg <= -RPM_MOVE:
            v = "hurts"
        else:
            v = "no clear effect"
        verdicts.append(
            {
                "test": t,
                "control": ctrl,
                "verdict": v,
                f"{rate_name}_change": None if rpm_chg is None else round(rpm_chg, 4),
                "viewability_change_pts": None if view_pts is None else round(view_pts, 4),
                "ecpm_change": None if ecpm_chg is None else round(ecpm_chg, 4),
                "impressions_per_page_view_change": None if ipv_chg is None else round(ipv_chg, 4),
                "weaker": worse,
            }
        )
    result["comparisons"] = verdicts

    if levels:
        result["by_refresh"] = _by_refresh(levels)
    top = verdicts[0] if verdicts else None
    result["verdict"] = _verdict(top, rate_name, change, result.get("by_refresh"))
    result["checks_before_rollout"] = CHECKS
    result["assumptions"] = assumptions
    return result


def _by_refresh(levels: dict[str, Agg]) -> dict[str, Any]:
    order = sorted(levels, key=_level_key)
    first = levels[order[0]]
    first_ecpm = first.revenue / first.impressions * 1000 if first.impressions else None
    tot_rev = sum(a.revenue for a in levels.values()) or 1.0
    tot_imp = sum(a.impressions for a in levels.values()) or 1.0
    rows: list[dict[str, Any]] = []
    cap: str | None = None
    for lv in order:
        a = levels[lv]
        m = a.metrics(False)
        ecpm_share = (m["ecpm"] / first_ecpm) if first_ecpm and m["ecpm"] is not None else None
        ok = (m["viewability"] is None or m["viewability"] >= CAP_VIEWABILITY) and (
            ecpm_share is None or ecpm_share >= CAP_ECPM_SHARE
        )
        if ok and (cap is None or cap == order[order.index(lv) - 1]):
            cap = lv
        rows.append(
            {
                "refresh": lv,
                "impressions": m["impressions"],
                "share_of_impressions": round(a.impressions / tot_imp, 4),
                "revenue": m["revenue"],
                "share_of_revenue": round(a.revenue / tot_rev, 4),
                "ecpm": m["ecpm"],
                "ecpm_vs_first": None if ecpm_share is None else round(ecpm_share, 3),
                "viewability": m["viewability"],
                "ctr": m["ctr"],
                "worth_serving": ok,
            }
        )
    beyond = [r for r in rows if _level_key(r["refresh"]) > _level_key(cap or order[0])]
    return {
        "levels": rows,
        "suggested_cap": cap,
        "beyond_cap": {
            "share_of_impressions": round(sum(r["share_of_impressions"] for r in beyond), 4),
            "share_of_revenue": round(sum(r["share_of_revenue"] for r in beyond), 4),
        },
        "rule": f"A refresh level is worth serving while viewability ≥ {CAP_VIEWABILITY:.0%} and "
        f"its eCPM is ≥ {CAP_ECPM_SHARE:.0%} of the first impression's.",
    }


def _verdict(
    top: dict[str, Any] | None, rate_name: str, change: str, by: dict[str, Any] | None
) -> str:
    label = "Page RPM" if rate_name == "page_rpm" else "Revenue per 1,000 requests"
    parts = []
    if top:
        rpm = top[f"{rate_name}_change"]
        v = top["verdict"]
        head = {
            "helps": f"{change.capitalize()} helps",
            "mixed": f"Mixed: {change} earns more but weakens the inventory",
            "hurts": f"{change.capitalize()} hurts",
            "no clear effect": f"No clear effect from {change}",
            "unknown": f"Cannot judge {change}",
        }[v]
        parts.append(
            f"{head}. {label} {rpm * 100:+.1f}% ({top['test']} vs {top['control']})"
            if rpm is not None
            else head + "."
        )
        if top["viewability_change_pts"] is not None:
            parts[-1] += f", viewability {top['viewability_change_pts'] * 100:+.1f} pts"
        if top["ecpm_change"] is not None:
            parts[-1] += f", eCPM {top['ecpm_change'] * 100:+.1f}%"
        parts[-1] += "."
        if v == "mixed":
            parts.append(
                "Look at where the extra impressions land and whether buyers or readers react "
                "before expanding it."
            )
    if by and by["suggested_cap"] is not None:
        b = by["beyond_cap"]
        if b["share_of_impressions"]:
            parts.append(
                f"Refreshes beyond {by['suggested_cap']} are "
                f"{b['share_of_impressions'] * 100:.0f}% "
                f"of impressions but {b['share_of_revenue'] * 100:.0f}% of revenue: consider "
                f"capping at {by['suggested_cap']}."
            )
    return " ".join(parts) or "Not enough data to compare."


def lazy_load_table(
    before: dict[str, float], after: dict[str, float], page_views: tuple[float, float] | None
) -> TestTable:
    """Build a two-period table from connector totals (for a lazy-load change on ad units)."""
    rows = []
    for period, m, pv in (
        ("before", before, page_views[0] if page_views else 0.0),
        ("after", after, page_views[1] if page_views else 0.0),
    ):
        rows.append({"group": period, "page_views": pv, **m})
    return TestTable(rows=rows, has_page_views=bool(page_views), has_refresh=False, has_group=True)


def split_dates(change: date, days: int) -> tuple[tuple[date, date], tuple[date, date]]:
    """Equal windows of whole weeks either side of the change day (the change day is skipped)."""
    from datetime import timedelta

    weeks = max(1, days // 7)
    n = weeks * 7
    return (change - timedelta(days=n), change - timedelta(days=1)), (
        change + timedelta(days=1),
        change + timedelta(days=n),
    )

"""Partner-side sample reports for the demo world, with planted discrepancies.

Each sample is generated from the same ``DemoWorld`` as demo-mode reports, so the two sides line
up except where a discrepancy is planted. ``SAMPLE_DISCREPANCIES`` lists what each sample hides,
for tests and for the docs.
"""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from datetime import date, timedelta
from typing import Any

from openads_core.connectors.demo.world import DemoWorld, _noise

# sample file -> demand id -> what is planted
SAMPLE_DISCREPANCIES: dict[str, dict[str, dict[str, Any]]] = {
    "dsp_report.csv": {
        "li-5301": {
            "cause": "counting_method",
            "device": "mobile",
            "ratio": 0.78,
            "about": "DSP counts rendered (viewable-eligible) mobile impressions",
        },
        "li-5002": {
            "cause": "time_zone",
            "shift_hours": 5,
            "about": "DSP reports in UTC, the ad server in America/New_York",
        },
    },
    "ssp_partner_report.csv": {
        "dt-8002": {"cause": "ivt_filtering", "ratio": 0.88, "about": "Bluefin removes ~12 % SIVT"},
        "Bluefin PMP Deal 77": {"cause": "unmatched", "about": "a deal that is not set up"},
    },
    "verification_report.csv": {
        "dt-8004": {
            "cause": "sudden_change",
            "from_offset": -6,
            "ratio": 0.55,
            "about": "the vendor's impression tracker stopped firing on most CTV apps",
        },
    },
}


def dsp_report_csv(world: DemoWorld, days: int = 30) -> str:
    """A buyer-side daily delivery report for the direct GAM line items (last ``days`` days).

    Dates for the time-zone case are shifted by the 5-hour UTC offset, which moves part of each
    day's delivery into the next day without changing the monthly total much.
    """
    start = world.end_date - timedelta(days=days - 1)
    per: dict[tuple[str, str, str], list[float]] = defaultdict(lambda: [0.0, 0.0])
    for f in world.demand_facts:
        if f.platform.value != "gam" or f.day < start or not f.demand.startswith("li-5"):
            continue
        k = (f.demand, f.day.isoformat(), f.device)
        per[k][0] += f.impressions
        per[k][1] += f.revenue

    planted = SAMPLE_DISCREPANCIES["dsp_report.csv"]
    rows: list[dict[str, Any]] = []
    for (li, day, device), (imps, spend) in sorted(per.items()):
        if imps <= 0:
            continue
        ratio = _noise("dsp", li, day, device, spread=0.025)  # normal 0–3 % noise
        p = planted.get(li)
        if p and p.get("device") == device:
            ratio *= p["ratio"]
        rows.append(
            {
                "date": day,
                "line_item_id": li,
                "device": device,
                "impressions": round(imps * ratio),
                "spend_usd": round(spend * ratio, 2),
            }
        )

    # Time-zone case: move ~21 % (5 of 24 hours) of each day's li-5002 delivery forward a day.
    tz_rows = [r for r in rows if r["line_item_id"] == "li-5002"]
    others = [r for r in rows if r["line_item_id"] != "li-5002"]
    shifted: dict[tuple[str, str], list[float]] = defaultdict(lambda: [0.0, 0.0])
    for r in tz_rows:
        day = str(r["date"])
        nxt = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
        imps, spend = float(r["impressions"]), float(r["spend_usd"])
        shifted[(day, str(r["device"]))][0] += imps * 0.79
        shifted[(day, str(r["device"]))][1] += spend * 0.79
        if nxt <= world.end_date.isoformat():
            shifted[(nxt, str(r["device"]))][0] += imps * 0.21
            shifted[(nxt, str(r["device"]))][1] += spend * 0.21
    for (day, device), (imps, spend) in shifted.items():
        others.append(
            {
                "date": day,
                "line_item_id": "li-5002",
                "device": device,
                "impressions": round(imps),
                "spend_usd": round(spend, 2),
            }
        )
    others.sort(key=lambda r: (str(r["date"]), str(r["line_item_id"]), str(r["device"])))
    return to_csv(others)


def ssp_partner_report_csv(world: DemoWorld, days: int = 30) -> str:
    """Bluefin Exchange's own report for its SpringServe demand tag, by day and country.

    Bluefin removes sophisticated invalid traffic before reporting (``ivt_impressions`` column),
    and lists a PMP deal that was never set up in SpringServe.
    """
    start = world.end_date - timedelta(days=days - 1)
    per: dict[tuple[str, str], list[float]] = defaultdict(lambda: [0.0, 0.0])
    for f in world.demand_facts:
        if f.platform.value != "springserve" or f.day < start or f.demand != "dt-8002":
            continue
        k = (f.day.isoformat(), f.country)
        per[k][0] += f.impressions
        per[k][1] += f.revenue
    rows: list[dict[str, Any]] = []
    for (day, country), (imps, rev) in sorted(per.items()):
        if imps <= 0:
            continue
        gross = imps * _noise("bluefin", day, country, spread=0.015)
        ivt = gross * (1 - 0.88) * _noise("bluefin-ivt", day, country, spread=0.1)
        net = gross - ivt
        d = date.fromisoformat(day)
        rows.append(
            {
                "Day": d.strftime("%m/%d/%Y"),
                "Deal / Tag ID": "dt-8002",
                "Deal Name": "Bluefin Exchange – CTV",
                "Country": country,
                "Gross Impressions": f"{round(gross):,}",
                "IVT Impressions": f"{round(ivt):,}",
                "Net Impressions": f"{round(net):,}",
                "Net Revenue (USD)": f"${rev * net / imps:,.2f}",
            }
        )
    for i in range(3):  # a deal that does not exist on the ad server
        d = world.end_date - timedelta(days=i)
        rows.append(
            {
                "Day": d.strftime("%m/%d/%Y"),
                "Deal / Tag ID": "BF-PMP-77",
                "Deal Name": "Bluefin PMP Deal 77",
                "Country": "US",
                "Gross Impressions": "4,210",
                "IVT Impressions": "120",
                "Net Impressions": "4,090",
                "Net Revenue (USD)": "$61.35",
            }
        )
    return to_csv(rows)


def verification_report_csv(world: DemoWorld, days: int = 30) -> str:
    """A third-party verification vendor's daily report, by campaign name and device (no IDs).

    The vendor's tracker stops firing on most CTV apps for Adatum Video from day −6.
    """
    start = world.end_date - timedelta(days=days - 1)
    broken_from = world.day(
        SAMPLE_DISCREPANCIES["verification_report.csv"]["dt-8004"]["from_offset"]
    )
    per: dict[tuple[str, str], list[float]] = defaultdict(lambda: [0.0, 0.0, 0.0])
    for f in world.demand_facts:
        if f.platform.value != "springserve" or f.day < start or f.demand != "dt-8004":
            continue
        k = (f.day.isoformat(), f.device)
        per[k][0] += f.impressions
        per[k][1] += f.measurable_impressions
        per[k][2] += f.viewable_impressions
    device_names = {
        "ctv": "Connected TV",
        "desktop": "Desktop",
        "mobile": "Mobile Web",
        "tablet": "Tablet",
    }
    rows: list[dict[str, Any]] = []
    for (day, device), (imps, _measurable, _viewable) in sorted(per.items()):
        if imps <= 0:
            continue
        ratio = _noise("verify", day, device, spread=0.02)
        if date.fromisoformat(day) >= broken_from:
            ratio *= 0.55
        counted = imps * ratio
        rows.append(
            {
                "Date": day,
                "Campaign": "ADATUM VIDEO - DIRECT (CTV)",
                "Device Type": device_names.get(device, device),
                "Impressions": round(counted),
                "Measured Impressions": round(counted * 0.97),
                "In-View Impressions": round(counted * 0.91),
                "GIVT Impressions": round(counted * 0.004),
                "SIVT Impressions": round(counted * 0.006),
            }
        )
    return to_csv(rows)


SAMPLES: dict[str, Callable[[DemoWorld], str]] = {
    "dsp_report.csv": dsp_report_csv,
    "ssp_partner_report.csv": ssp_partner_report_csv,
    "verification_report.csv": verification_report_csv,
}


# ----------------------------------------------------------------------------- refresh tests

# Ad refresh and lazy-load test exports (page views from analytics joined to ad-server data).
REFRESH_PLANTED: dict[str, dict[str, Any]] = {
    "refresh_test.csv": {
        "verdict": "mixed",
        "about": "30-second refresh on acme-news article pages: page RPM up ~12 %, viewability "
        "down ~13 pts; refreshes 2 and 3+ earn little and are mostly not viewable",
        "cap": 1,
    },
    "lazy_load_test.csv": {
        "verdict": "helps",
        "about": "lazy-load on acme-news mobile article units: ad requests per page view down "
        "~21 %, viewability up ~18 pts, eCPM up ~25 %, page RPM up slightly",
    },
}

# per refresh level: impressions per page view, eCPM (USD), viewable share, CTR
_REFRESH_GROUPS: dict[str, list[tuple[str, float, float, float, float]]] = {
    "control": [("0", 3.0, 2.00, 0.70, 0.0012)],
    "refresh_30s": [
        ("0", 3.0, 1.80, 0.68, 0.0012),
        ("1", 1.0, 0.90, 0.50, 0.0008),
        ("2", 0.5, 0.55, 0.32, 0.0005),
        ("3+", 0.4, 0.30, 0.20, 0.0003),
    ],
}


def refresh_test_csv(world: DemoWorld, days: int = 14) -> str:
    """A/B test: half the article page views get a 30-second in-view refresh."""
    start = world.end_date - timedelta(days=days - 1)
    rows: list[dict[str, Any]] = []
    for i in range(days):
        d = start + timedelta(days=i)
        pv = round(7143 * _noise("pv", d.isoformat(), spread=0.04))
        for group, levels in _REFRESH_GROUPS.items():
            gpv = round(pv * _noise("pvg", group, d.isoformat(), spread=0.01))
            for level, ipv, ecpm, view, ctr in levels:
                n = _noise("rf", group, level, d.isoformat(), spread=0.03)
                imps = gpv * ipv * n
                req = imps / 0.92
                e = ecpm * _noise("rfe", group, level, d.isoformat(), spread=0.03)
                rows.append(
                    {
                        "date": d.isoformat(),
                        "test_group": group,
                        "refresh_count": level,
                        "page_views": gpv if level == "0" else 0,
                        "ad_requests": round(req),
                        "impressions": round(imps),
                        "revenue_usd": round(imps * e / 1000, 2),
                        "measurable_impressions": round(imps * 0.95),
                        "viewable_impressions": round(imps * 0.95 * view),
                        "clicks": round(imps * ctr),
                    }
                )
    return to_csv(rows)


def lazy_load_test_csv(world: DemoWorld, days: int = 14) -> str:
    """Before / after turning on lazy-load for the mobile article units."""
    change = world.end_date - timedelta(days=days - 1)
    rows: list[dict[str, Any]] = []
    for period, (rpp, fill, ecpm, view) in (
        ("before", (2.4, 0.85, 1.40, 0.48)),
        ("after", (1.9, 0.88, 1.75, 0.66)),
    ):
        for i in range(days):
            d = change + timedelta(days=i - days if period == "before" else i)
            pv = round(200_000 * _noise("llpv", d.isoformat(), spread=0.04))
            req = pv * rpp * _noise("llr", d.isoformat(), spread=0.02)
            imps = req * fill
            e = ecpm * _noise("lle", d.isoformat(), spread=0.03)
            rows.append(
                {
                    "date": d.isoformat(),
                    "period": period,
                    "ad_unit": "acme-news/mobile/article_*",
                    "page_views": pv,
                    "ad_requests": round(req),
                    "impressions": round(imps),
                    "revenue_usd": round(imps * e / 1000, 2),
                    "measurable_impressions": round(imps * 0.93),
                    "viewable_impressions": round(imps * 0.93 * view),
                    "clicks": round(imps * 0.0011),
                }
            )
    return to_csv(rows)


REFRESH_SAMPLES: dict[str, Callable[[DemoWorld], str]] = {
    "refresh_test.csv": refresh_test_csv,
    "lazy_load_test.csv": lazy_load_test_csv,
}


def sample(world: DemoWorld, name: str) -> str:
    key = name if name.endswith(".csv") else f"{name}.csv"
    try:
        return SAMPLES[key](world)
    except KeyError as exc:
        raise ValueError(f"unknown demo sample {name!r}; use one of {sorted(SAMPLES)}") from exc


def to_csv(rows: Sequence[Mapping[str, Any]]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(rows[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()

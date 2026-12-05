"""P0.1 Revenue Drop Detective: baseline, bridge, drill-down, causes and the tools."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from conftest import END, PRODUCT

from openads_core.analysis.baseline import MIN_SPREAD, Baseline, weekday_baseline
from openads_core.analysis.bridge import Side, revenue_bridge
from openads_core.analysis.causes import outside_causes, score_changes
from openads_core.analysis.drill import HourPoint, drill_down, start_hour, tail_start
from openads_core.connectors.demo.connector import DemoConnector
from openads_core.connectors.demo.world import PLANTED
from openads_core.model import ChangeEvent, Dimension, EntityType, Platform
from openads_core.runtime import Runtime
from openads_core.tools import all_tools


def call(rt: Runtime, name: str, **kw: Any) -> dict[str, Any]:
    out: dict[str, Any] = {t.name: t for t in all_tools(PRODUCT, rt)}[name].fn(**kw)
    return out


# ---------------------------------------------------------------- baseline


def test_weekday_baseline_uses_same_weekday() -> None:
    target = date(2026, 12, 5)
    series: dict[date, float | None] = {}
    for i in range(1, 29):
        d = target - timedelta(days=i)
        series[d] = 200.0 if d.weekday() == target.weekday() else 100.0
    series[target] = 140.0
    b = weekday_baseline(series, target)
    assert b.expected == 200.0 and b.history_days == 4
    assert b.spread == MIN_SPREAD  # perfectly regular series → floor
    assert b.change == pytest.approx(-0.3) and b.is_anomaly()
    assert b.low is not None and b.high is not None and b.low < 200 < b.high


def test_baseline_edge_cases() -> None:
    empty = weekday_baseline({}, date(2026, 12, 5))
    assert empty.expected is None and empty.change is None and empty.z is None
    assert not empty.is_anomaly() and empty.low is None and empty.high is None
    noisy = {date(2026, 12, 5) - timedelta(days=i): float(100 + (i % 3) * 40) for i in range(29)}
    assert weekday_baseline(noisy, date(2026, 12, 5)).spread > MIN_SPREAD
    assert Baseline(5.0, 0.0, 0.03, 1).change is None


# ---------------------------------------------------------------- bridge


def test_bridge_adds_up_exactly() -> None:
    before = Side(1_000_000, 600_000, 3_000.0)
    after = Side(1_100_000, 450_000, 2_700.0)
    b = revenue_bridge(before, after)
    assert b.method == "lmdi"
    assert b.requests_effect + b.fill_effect + b.ecpm_effect == pytest.approx(b.change)
    assert b.requests_effect > 0 and b.fill_effect < 0 and b.main_driver == "fill"
    up = revenue_bridge(Side(100, 50, 1.0), Side(100, 50, 2.0))
    assert up.main_driver == "ecpm" and up.as_dict()["change"] == 1.0
    same = revenue_bridge(Side(100, 50, 1.0), Side(100, 50, 1.0))
    assert same.change == 0


def test_bridge_with_zeros_falls_back() -> None:
    b = revenue_bridge(Side(0, 0, 0), Side(1000, 500, 5.0))
    assert b.method == "sequential"
    assert b.requests_effect + b.fill_effect + b.ecpm_effect == pytest.approx(5.0)
    assert Side(0, 0, 0).fill == 0 and Side(0, 0, 0).ecpm == 0


# ---------------------------------------------------------------- drill + hours


def test_drill_finds_planted_slice(gam: DemoConnector) -> None:
    p = PLANTED["adx_mobile_fill_drop"]
    root, steps = drill_down(gam, END)
    assert root.gap < 0
    path = {s.dimension.value: s.value for s in steps}
    assert path["site"] == p["site"] and path["device"] == p["device"]
    assert path["demand_partner"] == p["demand_partner"]
    assert "country" not in path  # only down in proportion to its size
    assert steps[0].as_dict()["share_of_parent_gap"] > 0.5


def test_start_hour_and_tail() -> None:
    pts = [HourPoint(h, 100.0 if h < 9 else 40.0, 100.0) for h in range(24)]
    assert start_hour(pts) == 9
    flat = [HourPoint(h, 100.0, 100.0) for h in range(24)]
    assert start_hour(flat) is None and tail_start(flat, -1.0) is None
    late = [HourPoint(h, 100.0 if h < 20 else 30.0, 100.0) for h in range(24)]
    assert tail_start(late, -1.0) == 20
    assert HourPoint(0, 1.0, 0.0).change is None


# ---------------------------------------------------------------- causes


def _ev(at: datetime, eid: str, name: str) -> ChangeEvent:
    return ChangeEvent(
        at=at,
        platform=Platform.GAM,
        account_id="a",
        entity_type=EntityType.LINE_ITEM,
        entity_id=eid,
        entity_name=name,
        user="u@example.com",
        action="update",
        field="targeting",
    )


def test_score_changes_ranks_by_timing_and_overlap() -> None:
    start = datetime(2026, 12, 5, 11, tzinfo=UTC)
    events = [
        _ev(start - timedelta(minutes=20), "li-1", "Hit"),
        _ev(start - timedelta(hours=3), "li-2", "Mobile thing"),
        _ev(start + timedelta(hours=2), "li-3", "Later"),
        _ev(start, "li-4", "Same time"),
    ]
    out = score_changes(events, start, {Dimension.DEVICE: "mobile"}, {"li-1"}, {})
    assert [s.event.entity_id for s in out[:2]] == ["li-1", "li-2"]
    by = {s.event.entity_id: s for s in out}
    assert "20 min before" in by["li-1"].reason and by["li-1"].score > 0.9
    assert "touches the affected slice" in by["li-2"].reason
    assert "after the drop" in by["li-3"].reason
    assert "right when" in by["li-4"].reason
    assert by["li-1"].as_dict()["entity_id"] == "li-1"


def test_outside_causes_shapes() -> None:
    def status(out: list[dict[str, str]], word: str) -> str:
        return next(x["status"] for x in out if word in x["cause"])

    g = outside_causes({Dimension.DEMAND_PARTNER: "Google Ad Exchange", Dimension.SITE: "s"},
                       "fill", 11, 1.0)  # fmt: skip
    assert status(g, "Limited ads") == "possible" and status(g, "Policy") == "possible"
    consent = outside_causes({Dimension.COUNTRY: "GB"}, "ecpm", None, 0.0)
    assert status(consent, "CMP") == "likely" and status(consent, "Limited") == "less likely"
    assert status(outside_causes({Dimension.COUNTRY: "US"}, "fill", 5, 0), "CMP") == "less likely"
    ads = outside_causes({Dimension.SITE: "s"}, "fill", 0, 0.0)
    assert status(ads, "ads.txt") == "possible"
    assert status(outside_causes({Dimension.SITE: "s", Dimension.DEMAND_PARTNER: "X"}, "fill",
                                 10, 0.0), "ads.txt") == "less likely"  # fmt: skip
    dev = outside_causes({Dimension.SITE: "s", Dimension.DEVICE: "mobile"}, "fill", 3, 0.9)
    assert status(dev, "Policy") == "less likely"


# ---------------------------------------------------------------- tools


def test_diagnose_finds_planted_drop(rt: Runtime) -> None:
    p = PLANTED["adx_mobile_fill_drop"]
    out = call(rt, "diagnose_revenue_drop")
    assert out["platform"] == "gam" and out["started_on"] == END.isoformat()
    assert out["started_at_hour"] == p["start_hour"]
    path = {w["dimension"]: w["value"] for w in out["where"]}
    assert path["site"] == p["site"] and path["device"] == p["device"]
    assert out["changes"][0]["entity_id"] == "li-9001"
    assert out["bridge_vs_baseline"]["main_driver"] == p["driver"]
    assert "li-9001" in out["verdict"] and "11:00" in out["verdict"]
    assert out["slack_markdown"].startswith("*Revenue drop") and "```" in out["slack_markdown"]
    # SpringServe's older drop is reported too, with its real start.
    ss = out["other_drops"][0]
    assert ss["platform"] == "springserve" and ss["started_on"] == "2026-12-02"
    assert ss["started_at_hour"] == PLANTED["fabrikam_vast_errors"]["start_hour"]
    assert ss["changes"][0]["entity_id"] == "dt-8001"


def test_diagnose_no_drop(rt: Runtime) -> None:
    for back in range(1, 20):
        d = (END - timedelta(days=back)).isoformat()
        out = call(rt, "diagnose_revenue_drop", day=d, platform="gam")
        if not out["drop"]:
            assert out["verdict"].startswith("No revenue drop")
            return
    pytest.fail("expected at least one day without a drop")


def test_revenue_bridge_tool(rt: Runtime) -> None:
    out = call(rt, "revenue_bridge", compare="previous_week", platform="gam", by="device")
    t = out["bridges"][0]["total"]
    parts = t["requests_effect"]["amount"] + t["fill_effect"]["amount"] + t["ecpm_effect"]["amount"]
    assert parts == pytest.approx(t["change"]["amount"], abs=0.05)
    assert out["bridges"][0]["by_device"][0]["device"] == "mobile"
    demand = call(rt, "revenue_bridge", start_date="last_7_days", by="demand_partner")
    assert demand["notes"] and "demand requests" in demand["notes"][0]


def test_detect_anomalies(rt: Runtime) -> None:
    out = call(rt, "detect_anomalies", dimension="site", platform="gam")
    top = out["anomalies"][0]
    assert top["site"] == "acme-news" and top["revenue_gap"]["amount"] < 0
    assert "acme-news" in out["verdict"]
    none = call(rt, "detect_anomalies", z=50)
    assert none["anomalies"] == [] and none["verdict"].startswith("No anomalies")
    part = call(rt, "detect_anomalies", dimension="demand_partner", metrics=["fill_rate"])
    assert part["notes"]
    with pytest.raises(ValueError):
        call(rt, "detect_anomalies", metrics=["clicks"])

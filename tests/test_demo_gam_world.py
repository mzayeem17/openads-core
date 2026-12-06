"""GAM demo world: demand channels, ad sizes, viewability, pacing, creatives and pricing rules."""

from datetime import date, timedelta

from conftest import END

from openads_core.connectors.demo.connector import DemoConnector
from openads_core.connectors.demo.world import PLANTED, size_split
from openads_core.model import Dimension as D
from openads_core.model import EntityType, MetricRow, Platform, ReportQuery


def q(dims: list[D], days: int = 7, **filters: list[str]) -> ReportQuery:
    return ReportQuery(
        start_date=END - timedelta(days=days - 1),
        end_date=END,
        dimensions=dims,
        filters={D(k): v for k, v in filters.items()},
    )


def by(rows: list[MetricRow], dim: D) -> dict[str, MetricRow]:
    return {r.dimensions[dim.value]: r for r in rows}


def test_every_gam_demand_channel_is_present(gam: DemoConnector) -> None:
    rows = by(gam.report(q([D.DEMAND_CHANNEL])).rows, D.DEMAND_CHANNEL)
    assert set(rows) == {
        "Ad server",
        "Ad Exchange",
        "Header bidding",
        "Open Bidding",
        "AdSense",
        "Preferred Deals",
        "House",
    }
    assert rows["House"].revenue.amount == 0
    # Deals clear well above open auction; AdSense backfill clears lowest of the paid channels.
    ecpm = {k: r.ecpm or 0 for k, r in rows.items()}
    assert ecpm["Preferred Deals"] > ecpm["Ad Exchange"] > ecpm["AdSense"] > 0
    assert max(rows.values(), key=lambda r: r.revenue.amount).dimensions == {
        "demand_channel": "Ad server"
    }


def test_channel_filter_and_springserve_channels(gam: DemoConnector, ss: DemoConnector) -> None:
    ob = gam.report(q([D.DEMAND], demand_channel=["open bidding"])).rows
    assert {r.dimensions["demand"] for r in ob} == {
        "Open Bidding — Kestrel Exchange",
        "Open Bidding — Osprey Ads",
    }
    ss_rows = by(ss.report(q([D.DEMAND_CHANNEL])).rows, D.DEMAND_CHANNEL)
    assert set(ss_rows) == {"Programmatic", "Direct", "House"}


def test_weak_open_bidding_partner(gam: DemoConnector) -> None:
    rows = by(gam.report(q([D.DEMAND_PARTNER])).rows, D.DEMAND_PARTNER)
    osprey, kestrel = rows["Osprey Ads"], rows["Kestrel Exchange"]
    assert (osprey.timeout_rate or 0) > 0.08 > (kestrel.timeout_rate or 0)
    assert (osprey.win_rate or 0) < (kestrel.win_rate or 0)
    assert PLANTED["weak_open_bidding_partner"]["demand"] == "yg-9202"


def test_size_split_conserves_totals(gam: DemoConnector) -> None:
    total = gam.report(q([], days=3)).rows[0]
    sized = gam.report(q([D.AD_SIZE], days=3)).rows
    assert abs(sum(r.requests for r in sized) - total.requests) < 1
    assert abs(sum(r.impressions for r in sized) - total.impressions) < 1
    assert abs(sum(r.revenue.amount for r in sized) - total.revenue.amount) < 0.01
    for unit in ("au-1001", "au-1003", "st-601"):
        parts = size_split(unit)
        assert abs(sum(p[1] for p in parts) - 1) < 1e-9
        assert abs(sum(p[2] for p in parts) - 1) < 1e-9


def test_weak_size_has_most_unfilled_share(gam: DemoConnector) -> None:
    rows = by(gam.report(q([D.AD_SIZE], format=["display"])).rows, D.AD_SIZE)
    weak = PLANTED["weak_size_fill"]["size"]
    fills = {k: r.fill_rate or 0 for k, r in rows.items()}
    assert min(fills, key=fills.__getitem__) == weak
    assert (rows[weak].unfilled_impressions or 0) > 0
    # Size as a filter and with another dimension, and at demand level.
    only = gam.report(q([D.AD_UNIT], ad_size=[weak])).rows
    assert {r.dimensions["ad_unit"] for r in only} == {
        "acme-news/mobile/article_top",
        "fabrikam-living/mobile/inline",
    }
    li = gam.report(q([D.DEMAND, D.AD_SIZE], demand=["li-5002"])).rows
    assert {r.dimensions["ad_size"] for r in li if r.impressions} <= {"300x250", "728x90", "320x50"}


def test_size_with_hourly_rows(gam: DemoConnector) -> None:
    rows = gam.report(q([D.HOUR, D.AD_SIZE], days=1, site=["fabrikam-living"])).rows
    assert len({r.dimensions["hour"] for r in rows}) == 24
    assert {r.dimensions["ad_size"] for r in rows} == {"300x250", "728x90", "320x50"}


def test_viewability(gam: DemoConnector, ss: DemoConnector) -> None:
    rows = by(gam.report(q([D.AD_UNIT])).rows, D.AD_UNIT)
    low = rows["acme-news/mobile/article_mid"]
    assert abs((low.viewability_rate or 0) - PLANTED["low_viewability_unit"]["viewability"]) < 0.01
    others = [r.viewability_rate or 0 for k, r in rows.items() if k != low.dimensions["ad_unit"]]
    assert min(others) > 0.55
    assert 0.85 < (low.measurability_rate or 0) < 1
    # Hourly rows keep viewable impressions in step with impressions.
    hourly = gam.report(q([D.HOUR], days=1, ad_unit=["au-1004"])).rows
    assert all(abs((r.viewability_rate or 0) - 0.38) < 0.01 for r in hourly)
    # CTV is not measured by Active View.
    ctv = ss.report(q([], format=["ctv"])).rows[0]
    assert ctv.measurable_impressions == 0 and ctv.viewability_rate is None


def _pace(e_attrs: dict[str, object], end: date = END) -> float:
    start = date.fromisoformat(str(e_attrs["start"])[:10])
    stop = date.fromisoformat(str(e_attrs["end"])[:10])
    elapsed = (end - start).days + 1
    expected = float(str(e_attrs["goal_impressions"])) * elapsed / ((stop - start).days + 1)
    return float(str(e_attrs["delivered_impressions"])) / expected


def test_pacing_scenarios(gam: DemoConnector) -> None:
    lis = {e.id: e for e in gam.entities(EntityType.LINE_ITEM)}
    over = lis[PLANTED["overpacing_gam"]["line_item"]]
    assert over.attributes["delivery_rate_type"] == "AS_FAST_AS_POSSIBLE"
    assert _pace(over.attributes) > 2.2
    assert over.attributes["delivered_impressions"] < over.attributes["goal_impressions"]
    under = lis[PLANTED["underpacing_competition"]["line_item"]]
    assert _pace(under.attributes) < 0.5
    assert date.fromisoformat(under.attributes["end"][:10]) - END == timedelta(days=2)
    assert _pace(lis["li-5001"].attributes) < 0.6  # existing under-delivery stays
    assert 0.9 < _pace(lis["li-5002"].attributes) < 1.1  # on pace control


def test_creative_approval_blocks_delivery(gam: DemoConnector) -> None:
    p = PLANTED["creative_not_approved"]
    li = next(e for e in gam.entities(EntityType.LINE_ITEM) if e.id == p["line_item"])
    assert li.attributes["delivered_impressions"] == 0
    creatives = {e.id: e for e in gam.entities(EntityType.CREATIVE)}
    for cid, status in p["creatives"].items():
        assert creatives[cid].status == status == creatives[cid].attributes["approval_status"]
        assert creatives[cid].attributes["policy_note"]
    assert any(
        c.entity_id == "cr-7601" and c.new_value == "disapproved"
        for c in gam.changes(*_window(gam, 3))
    )


def _window(gam: DemoConnector, days: int):  # type: ignore[no-untyped-def]
    from datetime import datetime, time

    from openads_core.connectors.demo.world import TZ

    return (
        datetime.combine(END - timedelta(days=days), time(0), tzinfo=TZ),
        datetime.combine(END, time(23, 59), tzinfo=TZ),
    )


def test_pricing_rules_and_yield_groups(gam: DemoConnector) -> None:
    rules = {e.id: e for e in gam.entities(EntityType.PRICING_RULE)}
    assert set(rules) == {"pr-401", "pr-402", "pr-403", "pr-404"}
    overlap = PLANTED["upr_overlap"]
    hits = [
        r
        for r in overlap["pricing_rules"]
        if overlap["ad_unit"] in rules[r].attributes["targeted_units"]
    ]
    assert hits == overlap["pricing_rules"]
    # pr-404's floor sits above where Fabrikam's programmatic demand clears, and fill suffers.
    floor = rules["pr-404"].attributes["floor"]["amount"]
    rows = by(
        gam.report(q([D.SITE], format=["display"], demand_channel=["ad exchange"])).rows, D.SITE
    )
    assert (rows["fabrikam-living"].ecpm or 0) < floor
    sites = by(gam.report(q([D.SITE], format=["display"])).rows, D.SITE)
    assert (sites["fabrikam-living"].fill_rate or 0) < (sites["acme-news"].fill_rate or 0) - 0.15
    ygs = gam.entities(EntityType.YIELD_GROUP)
    assert {e.id for e in ygs} == {"yg-9201", "yg-9202"}
    assert all(e.attributes["demand_channel"] == "Open Bidding" for e in ygs)
    assert "entity_type" not in ygs[0].attributes
    assert gam.platform == Platform.GAM


def test_creative_qa_traps(gam: DemoConnector) -> None:
    creatives = {e.id: e for e in gam.entities(EntityType.CREATIVE)}
    assert creatives["cr-7301"].attributes["click_url"].startswith("http://")
    assert "%%CACHEBUSTER%%" not in creatives["cr-7502"].attributes["trackers"][0]
    assert set(PLANTED["creative_qa"]) == {"cr-7301", "cr-7502"}
    clean = [c for k, c in creatives.items() if k not in PLANTED["creative_qa"]]
    assert all(c.attributes["click_url"].startswith("https://") for c in clean)

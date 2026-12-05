"""The demo world is deterministic, spans 90 days, and every planted scenario is visible."""

from datetime import timedelta

from conftest import END

from openads_core.connectors.demo.connector import DemoConnector
from openads_core.connectors.demo.world import DAYS, PLANTED, DemoWorld
from openads_core.model import Dimension as D
from openads_core.model import EntityType, ReportQuery


def q(start, end=None, dims=(), **filters):  # type: ignore[no-untyped-def]
    return ReportQuery(
        start_date=start,
        end_date=end or start,
        dimensions=list(dims),
        filters={D(k): v for k, v in filters.items()},
    )


def test_deterministic_and_complete() -> None:
    a, b = DemoWorld(END), DemoWorld(END)
    assert len(a.demand_facts) == len(b.demand_facts) > 10_000
    assert [f.revenue for f in a.demand_facts[:500]] == [f.revenue for f in b.demand_facts[:500]]
    days = {f.day for f in a.supply_facts}
    assert len(days) == DAYS and max(days) == END
    formats = {f.fmt for f in a.supply_facts}
    assert formats == {"display", "video", "ctv"}
    assert {f.platform.value for f in a.supply_facts} == {"gam", "springserve"}


def test_supply_equals_sum_of_demand(gam: DemoConnector) -> None:
    supply = gam.report(q(END))
    demand = gam.report(q(END, dims=[D.DEMAND]))
    assert abs(supply.rows[0].impressions - sum(r.impressions for r in demand.rows)) < 1
    assert supply.timezone == "America/New_York"


def test_planted_adx_drop_starts_at_11_on_acme_mobile(gam: DemoConnector) -> None:
    p = PLANTED["adx_mobile_fill_drop"]
    hourly = gam.report(q(END, dims=[D.HOUR], site=["acme-news"], device=["mobile"]))
    fills = [r.fill_rate for r in hourly.rows]
    assert all(f is not None for f in fills)
    before, after = fills[: p["start_hour"]], fills[p["start_hour"] :]
    assert min(before) > 0.7 and max(after) < 0.5  # type: ignore[type-var]
    # Desktop on the same site is untouched.
    desk = gam.report(
        q(END - timedelta(days=7), END, dims=[D.DATE], site=["acme-news"], device=["desktop"])
    )
    assert abs(desk.rows[-1].fill_rate - desk.rows[0].fill_rate) < 0.03  # type: ignore[operator]
    # Network revenue is down vs the same weekday last week.
    days = gam.report(q(END - timedelta(days=7), END, dims=[D.DATE])).rows
    assert days[-1].revenue.amount < days[0].revenue.amount * 0.96


def test_planted_floor_raise_ecpm_up_revenue_down(gam: DemoConnector) -> None:
    rows = gam.report(
        q(END - timedelta(days=20), END, dims=[D.DATE], site=["northwind-video"])
    ).rows
    before, after = rows[4], rows[13]  # same weekday, before / after day -10
    assert after.ecpm > before.ecpm * 1.15  # type: ignore[operator]
    assert after.fill_rate < before.fill_rate * 0.8  # type: ignore[operator]
    assert after.revenue.amount < before.revenue.amount * 0.9


def test_planted_vast_error_spike(ss: DemoConnector) -> None:
    rows = ss.report(q(END - timedelta(days=6), END, dims=[D.DATE], demand=["dt-8001"])).rows
    assert rows[0].error_rate < 0.05 and rows[-1].error_rate > 0.3  # type: ignore[operator]
    codes = ss.report(q(END, dims=[D.VAST_ERROR_CODE], demand=["Fabrikam CTV – PMP"])).rows
    top = sorted(codes, key=lambda r: -r.errors)[:2]
    assert {r.dimensions["vast_error_code"] for r in top} == {"402", "303"}


def test_pods_and_timeouts(ss: DemoConnector) -> None:
    rows = {
        r.dimensions["ad_unit"]: r
        for r in ss.report(q(END - timedelta(days=6), END, dims=[D.AD_UNIT])).rows
    }
    assert rows["Contoso – CTV Midroll"].pod_slot_fill_rate < 0.6  # type: ignore[operator]
    assert rows["Contoso – CTV Preroll"].pod_slot_fill_rate > 0.75  # type: ignore[operator]
    partners = {
        r.dimensions["demand_partner"]: r for r in ss.report(q(END, dims=[D.DEMAND_PARTNER])).rows
    }
    assert partners["Fourth Coffee DSP"].timeout_rate > 0.1  # type: ignore[operator]


def test_direct_line_items_pacing(gam: DemoConnector) -> None:
    li = {e.id: e for e in gam.entities(EntityType.LINE_ITEM)}
    woodgrove = li["li-5101"]
    assert woodgrove.attributes["delivered_impressions"] == 0
    creatives = {c.id: c for c in gam.entities(EntityType.CREATIVE)}
    sizes = {creatives[c].attributes["size"] for c in woodgrove.attributes["creatives"]}
    assert not sizes & set(woodgrove.attributes["sizes"])  # the planted size mismatch
    tailspin = li["li-5001"]
    expected_to_date = 2_000_000 * 31 / 46
    assert tailspin.attributes["delivered_impressions"] < expected_to_date * 0.65


def test_change_history_has_the_planted_causes(gam: DemoConnector, ss: DemoConnector) -> None:
    from datetime import datetime, time

    from openads_core.connectors.demo.world import TZ

    day = gam.changes(datetime.combine(END, time.min, TZ), datetime.combine(END, time.max, TZ))
    assert any(c.entity_id == "li-9001" and c.at.hour == 10 for c in day)
    ss_changes = ss.changes(
        datetime.combine(END - timedelta(days=3), time.min, TZ), datetime.combine(END, time.max, TZ)
    )
    assert any(c.entity_id == "dt-8001" and c.field == "vast_endpoint_url" for c in ss_changes)

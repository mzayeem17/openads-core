"""P0.6 Floor and Pricing Lab: break-even fill, bid landscape, floor simulation, test review.
All data is synthetic."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from conftest import PRODUCT

from openads_core.analysis import floors as F
from openads_core.connectors.base import ConnectorError
from openads_core.profiles import select_tools
from openads_core.runtime import Runtime
from openads_core.tools import all_tools
from openads_core.tools import floors as T

BID_REPORT = """Bid range,Bids,Winning bids,Revenue
0.00 - 2.00,400000,0,0
2.00 - 4.00,300000,0,0
4.00 - 6.00,200000,90000,450
6.00 - 8.00,150000,80000,560
8.00 - 10.00,60000,40000,360
10+,20000,15000,180
"""


@pytest.fixture
def tools(rt: Runtime) -> dict[str, Any]:
    return {s.name: s.fn for s in T.build(rt)}


# ---------------------------------------------------------------- maths


def test_break_even_fill_is_the_625_example() -> None:
    assert F.break_even_fill(0.75, 2.0, 2.4) == pytest.approx(0.625)
    assert F.break_even_fill(1.0, 5.0, 8.0) == pytest.approx(0.625)
    assert F.break_even_fill(0.8, 5.0, 8.0) == pytest.approx(0.5)
    assert F.break_even_fill(0.5, 4.0, 2.0) == pytest.approx(1.0)
    assert F.break_even_fill(1.0, 5.0, 0.0) is None


def test_estimate_keeps_totals_and_respects_the_floor() -> None:
    sources = [F.Source("a", 100_000, 500.0), F.Source("b", 50_000, 400.0), F.Source("idle", 0, 0)]
    bands = F.estimate_bands(sources, current_floor=2.0)
    assert sum(b.impressions for b in bands) == pytest.approx(150_000)
    assert sum(b.revenue for b in bands) == pytest.approx(900.0)
    assert all(b.impressions == 0 for b in bands if b.high <= 2.0), "nothing clears under the floor"
    assert sum(b.below for b in bands) > 0, "some impressions are held at the floor"
    assert F.estimate_bands([], 1.0) == [] and F.estimate_bands([F.Source("x", 0, 0)]) == []


def test_a_source_under_the_floor_is_not_bound_by_it() -> None:
    cheap, dear = F.Source("cheap", 10_000, 10.0), F.Source("dear", 10_000, 80.0)
    assert F.unbound_sources([cheap, dear], 2.0) == [cheap]
    assert F.unbound_sources([cheap, dear], 0.0) == []
    bands = F.estimate_bands([cheap], current_floor=2.0)
    assert sum(b.impressions for b in bands if b.high <= 2.0) > 5_000


def test_raising_a_floor_loses_the_cheap_impressions() -> None:
    bands = F.estimate_bands([F.Source("a", 100_000, 500.0)], current_floor=2.0)
    kw = {"current_floor": 2.0, "requests": 200_000.0}
    none = F.simulate(bands, new_floor=6.0, rebid_share=0.0, **kw)
    half = F.simulate(bands, new_floor=6.0, rebid_share=0.5, **kw)
    everyone = F.simulate(bands, new_floor=6.0, rebid_share=1.0, **kw)
    assert none.change < half.change < everyone.change and none.change < 0 < everyone.change
    assert none.new_ecpm and none.new_ecpm > 6.0 and none.new_fill and none.new_fill < 0.5
    assert 90_000 < everyone.new_impressions < 100_000, "all but the far-off ones rebid"
    near = F.simulate(bands, new_floor=3.0, rebid_share=1.0, **kw)
    assert near.new_impressions == pytest.approx(100_000), "within reach, all clear the floor"

    near_half = F.simulate(bands, new_floor=3.0, rebid_share=0.5, **kw)
    assert near_half.rebid_impressions == pytest.approx(near_half.lost_impressions / 2)
    be = none.break_even_fill
    assert be is not None and none.new_fill < be, "below break-even means it loses money"
    fallback = F.simulate(
        bands, new_floor=6.0, rebid_share=0.0, fallback_fill=0.5, fallback_ecpm=1.0, **kw
    )
    assert fallback.fallback_impressions == pytest.approx(none.lost_impressions / 2)
    assert fallback.new_revenue == pytest.approx(
        none.new_revenue + fallback.fallback_impressions / 1000
    )


def test_buyers_do_not_follow_a_floor_far_above_their_price() -> None:
    assert F.rebid_reach(2.0, 3.0) == 1.0
    assert F.rebid_reach(2.0, 4.0) == 1.0
    assert F.rebid_reach(2.0, 6.0) == pytest.approx(0.5)
    assert F.rebid_reach(2.0, 8.0) == 0.0
    assert F.rebid_reach(0.0, 1.0) == 0.0
    bands = F.estimate_bands([F.Source("a", 100_000, 500.0)], current_floor=0.0)
    absurd = F.simulate(bands, current_floor=0.0, new_floor=1e9, requests=200_000.0)
    assert absurd.new_revenue == pytest.approx(0.0, abs=1.0), "nobody pays a floor out of reach"
    assert absurd.change == pytest.approx(-500.0, abs=1.0)
    assert any("so far below" in n for n in absurd.notes)


def test_same_floor_changes_nothing_and_bad_input_is_refused() -> None:
    bands = F.estimate_bands([F.Source("a", 100_000, 500.0)], current_floor=2.0)
    same = F.simulate(bands, current_floor=2.0, new_floor=2.0, requests=200_000)
    assert same.change == 0 and same.new_impressions == same.impressions
    with pytest.raises(ValueError):
        F.simulate(bands, current_floor=2.0, new_floor=-1, requests=1)
    with pytest.raises(ValueError):
        F.simulate(bands, current_floor=2.0, new_floor=3, requests=1, rebid_share=1.5)


def test_lowering_a_floor_mirrors_a_raise() -> None:
    bands = F.estimate_bands([F.Source("a", 100_000, 500.0)], current_floor=4.0)
    kw = {"current_floor": 4.0, "new_floor": 2.0, "requests": 400_000.0}
    half = F.simulate(bands, rebid_share=0.5, **kw)
    assert half.gained_impressions > 0 and half.repriced_impressions > 0
    assert half.new_ecpm is not None and half.ecpm is not None and half.new_ecpm < half.ecpm
    everyone = F.simulate(bands, rebid_share=1.0, **kw)
    assert everyone.gained_impressions == 0 and everyone.change < 0, "only the price drop is left"
    tight = F.simulate(bands, rebid_share=0.25, **{**kw, "requests": 100_500.0})
    assert tight.gained_impressions == pytest.approx(500) and "capped" in tight.notes[0]


def test_bid_report_is_read_and_used() -> None:
    bands, notes = F.parse_bid_report(BID_REPORT)
    assert (bands[0].low, bands[0].high) == (0.0, 2.0) and bands[-1].low == 10.0
    assert sum(b.impressions for b in bands) == 225_000 and notes == []
    up = F.simulate(bands, current_floor=4.0, new_floor=6.0, requests=500_000, rebid_share=0.0)
    assert up.lost_impressions == pytest.approx(90_000) and up.lost_revenue == pytest.approx(450)
    down = F.simulate(bands, current_floor=4.0, new_floor=2.0, requests=500_000)
    assert down.gained_impressions == pytest.approx(300_000 * 275_000 / 500_000)
    partial = F.simulate(bands, current_floor=4.0, new_floor=5.0, requests=500_000, rebid_share=0)
    assert partial.lost_impressions == pytest.approx(45_000)


def test_bid_report_variants_and_errors() -> None:
    bands, notes = F.parse_bid_report("price band,bids\n$1-$2,100\n$2-$3,50\n\n")
    assert bands[0].impressions == 100 and bands[0].revenue == pytest.approx(0.15)
    assert len(notes) == 2
    for bad in ("", "a,b\n1,2\n", "bid range\n1-2\n", "bid range,bids\nlots,5\n"):
        with pytest.raises(ValueError):
            F.parse_bid_report(bad)


def test_regroup() -> None:
    bands = F.estimate_bands([F.Source("a", 100_000, 500.0)], current_floor=2.0)
    shown = F.regroup(bands, 1.0, top=10.0)
    assert len(shown) == 10 and sum(b.impressions for b in shown) == pytest.approx(100_000)
    assert F.regroup([], 1.0) == [] and F.regroup(bands, 0) == []


def test_test_result_takes_the_market_out() -> None:
    before, after = F.Window(1000, 500, 4.0, 7), F.Window(1000, 300, 3.2, 7)
    res = F.TestResult(before, after, F.Window(5000, 4000, 10.0, 7), F.Window(5000, 4000, 11.0, 7))
    assert res.rpm_change == pytest.approx(-0.2) and res.control_rpm_change == pytest.approx(0.1)
    assert res.effect == pytest.approx(0.8 / 1.1 - 1)
    assert res.revenue_per_day_effect is not None and res.revenue_per_day_effect < 0
    assert res.break_even_fill == pytest.approx(0.5 * 8.0 / (3.2 / 300 * 1000))
    alone = F.TestResult(before, after, None, None)
    assert alone.control_rpm_change is None and alone.effect == pytest.approx(-0.2)


# ---------------------------------------------------------------- tools


def test_breakeven_tool(tools: dict[str, Any]) -> None:
    r = tools["floor_breakeven"](5, 8)
    assert r["break_even_fill"] == 0.625 and r["verdict"].startswith("Break-even fill is 62.5%")
    r = tools["floor_breakeven"](5, 8, 0.8, 0.55)
    assert r["break_even_fill"] == 0.5 and r["revenue_change"] == pytest.approx(0.1)
    assert "even 100% fill earns less" in tools["floor_breakeven"](8, 5, 0.9)["verdict"]
    assert "pays off only if fill rises" in tools["floor_breakeven"](8, 5, 0.5)["verdict"]
    for bad in ((0, 8), (5, 8, 1.5), (5, 8, 0.8, 2)):
        with pytest.raises(ValueError):
            tools["floor_breakeven"](*bad)


def test_landscape_for_a_pricing_rule(tools: dict[str, Any]) -> None:
    r = tools["floor_landscape"](pricing_rule_id="pr-401")
    assert r["current_floor"] == {"amount": 9.0, "currency": "USD"} and r["estimated"] is True
    assert r["current_floor_source"] == "pricing rule pr-401" and r["platform"] == "gam"
    assert "The floor changed on" in r["assumptions"][0], "the window starts after the change"
    assert sum(b["impressions"] for b in r["bands"]) == pytest.approx(
        r["priced_demand"]["impressions"], abs=20
    )
    under = sum(
        b["impressions"] for b in r["bands"][:-1] if b["cut_by_a_floor_here"]["floor"] <= 8.0
    )
    assert under < 0.05 * r["priced_demand"]["impressions"], "almost nothing clears under 9.00"
    assert 0 < r["share_clearing_at_floor"] <= 1 and "cut_by_a_floor_here" not in r["bands"][-1]
    wide = tools["floor_landscape"](pricing_rule_id="pr-401", band_width=5.0, current_floor=0.0)
    assert wide["bands"][0]["band"] == "0.00–5.00" and wide["current_floor_source"] == "given"


def test_landscape_with_a_bid_report(tools: dict[str, Any], tmp_path: Path) -> None:
    path = tmp_path / "bids.csv"
    path.write_text(BID_REPORT)
    r = tools["floor_landscape"](ad_unit="st-602", bid_report=str(path), band_width=2.0)
    assert r["estimated"] is False and r["platform"] == "springserve"
    assert r["bands"][0]["bids"] == 400_000 and r["priced_demand"]["impressions"] == 225_000
    assert r["current_floor_source"] == "supply tag st-602"
    with pytest.raises(ValueError, match="neither CSV text nor a readable file"):
        tools["floor_landscape"](ad_unit="st-602", bid_report="missing.csv")


def test_simulate_a_raise_and_its_range(tools: dict[str, Any]) -> None:
    r = tools["floor_simulate"](12.0, pricing_rule_id="pr-401")
    assert r["verdict"].startswith("Raising the floor on Northwind Video – Video Floor (pr-401)")
    assert r["revenue_change"]["amount"] < 0 and "loses money" in r["verdict"]
    assert r["simulated"]["fill_rate"] < r["break_even_fill"] < r["current"]["fill_rate"]
    assert r["range"]["nobody_adapts"]["revenue_change"]["amount"] < r["revenue_change"]["amount"]
    assert r["range"]["everyone_adapts"]["revenue_change"]["amount"] > r["revenue_change"]["amount"]
    assert any("biggest unknown" in n for n in r["assumptions"])
    same = tools["floor_simulate"](9.0, pricing_rule_id="pr-401")
    assert "nothing to simulate" in same["verdict"] and same["range"] == {}


def test_simulation_matches_the_planted_floor_change(tools: dict[str, Any]) -> None:
    """pr-401 went 6 → 9 on day -10 and cost about a fifth of revenue per request. Replaying the
    two weeks before with a floor of 9 should land in the same region with the default settings."""
    r = tools["floor_simulate"](
        9.0,
        pricing_rule_id="pr-401",
        current_floor=6.0,
        start_date="2026-11-11",
        end_date="2026-11-24",
    )
    assert -0.30 < r["revenue_change_pct"] < -0.10
    assert 0.25 < r["simulated"]["fill_rate"] < 0.38


def test_simulate_on_springserve_and_a_floor_that_does_not_bind(tools: dict[str, Any]) -> None:
    r = tools["floor_simulate"](10.0, ad_unit="st-602")
    assert r["current_floor"]["amount"] == 8.0 and r["platform"] == "springserve"
    assert r["revenue_change"]["amount"] < 0
    low = tools["floor_simulate"](6.0, ad_unit="st-602", rebid_share=0.5)
    assert low["impressions_gained"] > 0 and any("least certain" in n for n in low["assumptions"])
    loose = tools["floor_simulate"](2.5, pricing_rule_id="pr-404")
    assert "cannot be simulated from delivery data" in loose["verdict"] and loose["range"] == {}
    none = tools["floor_simulate"](1.0, platform="gam", site="acme-news")
    assert none["current_floor"]["amount"] == 0.0 and "No floor was found" in none["assumptions"][0]


def test_scope_errors(tools: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="say which platform"):
        tools["floor_simulate"](5.0)
    with pytest.raises(ValueError, match="is not a pricing rule"):
        tools["floor_simulate"](5.0, pricing_rule_id="au-1001")
    with pytest.raises(ValueError, match="pass platform as well"):
        tools["floor_simulate"](5.0, ad_unit="nope")
    with pytest.raises(ValueError):
        tools["floor_simulate"](-1.0, platform="gam")
    with pytest.raises(ConnectorError, match="no requests"):
        tools["floor_simulate"](5.0, platform="gam", site="no-such-site")
    with pytest.raises(ValueError, match="price_spread"):
        tools["floor_simulate"](5.0, platform="gam", price_spread=3)


def test_review_finds_the_planted_floor_change(tools: dict[str, Any]) -> None:
    r = tools["floor_test_review"](pricing_rule_id="pr-401")
    assert r["decision"] == "roll_back" and r["changed_on"] == "2026-11-25"
    assert r["change"]["old"] == "6.00 USD" and r["change"]["new"] == "9.00 USD"
    assert r["change_in"]["ecpm"] > 0.15 > 0 > r["change_in"]["revenue_per_1000_requests"]
    assert r["effect_of_floor"] < -0.15 and r["revenue_per_day_effect"]["amount"] < 0
    assert r["before"]["days"] == r["after"]["days"] == 7 and r["control"] is not None
    assert "It cost revenue" in r["verdict"] and "Roll the floor back" in r["verdict"]
    by_account = tools["floor_test_review"](platform="gam")
    assert by_account["scope"] == r["scope"], "the change found sets the scope"


def test_review_windows_and_edge_cases(tools: dict[str, Any]) -> None:
    short = tools["floor_test_review"](pricing_rule_id="pr-401", days=3)
    assert short["after"]["days"] == 3 and short["before"]["start"] == "2026-11-19"
    assert any("same weekdays" in n for n in short["assumptions"])
    early = tools["floor_test_review"](change_date="2026-12-03", platform="gam", site="acme-news")
    assert early["decision"] == "too_early" and early["after"]["days"] == 2
    whole = tools["floor_test_review"](change_date="2026-11-20", platform="gam")
    assert whole["control"] is None and any("No control group" in n for n in whole["assumptions"])
    with pytest.raises(ConnectorError, match="no full day after"):
        tools["floor_test_review"](change_date="2026-12-05", platform="gam")
    with pytest.raises(ConnectorError, match="no floor change found"):
        tools["floor_test_review"](platform="springserve")
    with pytest.raises(ValueError):
        tools["floor_test_review"](change_date="soon", platform="gam")
    with pytest.raises(ValueError):
        tools["floor_test_review"](platform="gam", days=60)


def test_floor_tools_are_yield_tools(rt: Runtime) -> None:
    specs = all_tools(PRODUCT, rt)
    names = {"floor_breakeven", "floor_landscape", "floor_simulate", "floor_test_review"}
    assert names <= {s.name for s in specs}
    assert names <= {s.name for s in select_tools(specs, "yield")}
    assert not names & {s.name for s in select_tools(specs, "adops")}
    assert not any(s.write for s in specs if s.name in names)

"""The reconciler tools end to end on the planted demo samples, directly and over MCP."""

from __future__ import annotations

from typing import Any

import pytest
from conftest import PRODUCT
from mcp import Client

from openads_core.connectors.demo.samples import SAMPLES, sample, to_csv
from openads_core.runtime import Runtime
from openads_core.server import build_server
from openads_core.tools import reconcile as R


def tools(rt: Runtime) -> dict[str, Any]:
    return {s.name: s.fn for s in R.build(rt)}


def by_id(out: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {i["id"]: i for i in out["items"]}


def causes(item: dict[str, Any]) -> dict[str, str]:
    return {h["cause"]: h["confidence"] for h in item["likely_causes"]}


def test_dsp_report_finds_counting_and_time_zone(rt: Runtime) -> None:
    out = tools(rt)["reconcile_delivery"]("demo:dsp_report")
    items = by_id(out)
    assert items["li-5301"]["status"] == "partner lower"
    assert causes(items["li-5301"]).get("counting_method") == "high"
    assert items["li-5002"]["status"] == "daily gaps cancel"
    assert causes(items["li-5002"]).get("time_zone") == "high"
    others = [i for k, i in items.items() if k not in ("li-5301", "li-5002")]
    assert all(i["status"] == "within threshold" for i in others)
    assert "li-5301" in out["verdict"] and out["escalation_note"].startswith("Subject:")
    assert any("Demo sample" in a for a in out["assumptions"])


def test_ssp_report_finds_ivt_and_unmatched(rt: Runtime) -> None:
    out = tools(rt)["reconcile_delivery"]("demo:ssp_partner_report", partner_name="Bluefin")
    items = by_id(out)
    assert causes(items["dt-8002"]).get("ivt_filtering") == "high"
    assert any("BF-PMP-77" in u["partner_row"] for u in out["unmatched_partner_items"])
    assert "Bluefin" in out["escalation_note"]


def test_verification_report_finds_sudden_change(rt: Runtime) -> None:
    out = tools(rt)["reconcile_delivery"]("demo:verification_report")
    item = by_id(out)["dt-8004"]
    assert causes(item).get("sudden_change") == "high"
    m = next(m for m in out["matches"] if m["id"] == "dt-8004")
    assert m["method"] == "fuzzy_name" and m["confidence"] >= 0.8


def test_item_and_date_filters(rt: Runtime) -> None:
    out = tools(rt)["reconcile_delivery"](
        "demo:dsp_report", item="li-5301", start_date="2026-11-20", end_date="2026-11-30"
    )
    assert [i["id"] for i in out["items"]] == ["li-5301"]
    assert out["period"]["start"] == "2026-11-20"


def test_billing_clawback(rt: Runtime) -> None:
    fn = tools(rt)["reconcile_billing"]
    out = fn("demo:ssp_partner_report")
    assert out["clawback_risk"]["amount"] > 0
    assert "Bluefin Exchange" in out["verdict"]
    ours = fn("demo:ssp_partner_report", terms="ad_server")
    assert ours["clawback_risk"]["amount"] == 0


def test_bad_inputs(rt: Runtime) -> None:
    fn = tools(rt)["reconcile_delivery"]
    with pytest.raises(ValueError, match="unknown demo sample"):
        fn("demo:nope")
    with pytest.raises(ValueError):
        fn("demo:dsp_report", item="li-0000")


def test_offline_ad_server_export(rt: Runtime) -> None:
    gam = rt.select("gam")[0]
    world = gam.world  # type: ignore[attr-defined]
    partner = sample(world, "dsp_report")
    # an ad-server export that agrees with the partner exactly -> no discrepancies
    out = tools(rt)["reconcile_delivery"](partner, ad_server_report=partner)
    assert all(i["status"] == "within threshold" for i in out["items"])


def test_samples_are_synthetic_csv(rt: Runtime) -> None:
    world = rt.select("springserve")[0].world  # type: ignore[attr-defined]
    for name in SAMPLES:
        text = sample(world, name)
        assert text.count("\n") > 20
    assert to_csv([{"a": 1, "b": "x"}]).splitlines() == ["a,b", "1,x"]
    with pytest.raises(ValueError):
        sample(world, "missing.csv")


@pytest.mark.anyio
async def test_over_mcp(rt: Runtime) -> None:
    async with Client(build_server(PRODUCT, rt, "adops")) as client:
        res = await client.call_tool("reconcile_delivery", {"report": "demo:dsp_report"})
        assert not res.is_error
        assert res.structured_content["items"]
        bill = await client.call_tool("reconcile_billing", {"report": "demo:dsp_report"})
        assert not bill.is_error and bill.structured_content["lines"]

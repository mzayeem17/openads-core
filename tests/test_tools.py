from typing import Any

import pytest

from openads.connectors.base import ConnectorError
from openads.runtime import Runtime
from openads.tools import all_tools
from openads.tools.base import previous_period, resolve_range


def tools(rt: Runtime) -> dict[str, Any]:
    return {s.name: s.fn for s in all_tools(rt)}


def test_resolve_range_words(rt: Runtime) -> None:
    from datetime import date

    assert resolve_range(rt, "yesterday", None) == (date(2026, 12, 5), date(2026, 12, 5))
    assert resolve_range(rt, "today", None) == (date(2026, 12, 6), date(2026, 12, 6))
    assert resolve_range(rt, "last_7_days", None) == (date(2026, 11, 29), date(2026, 12, 5))
    assert resolve_range(rt, "this_month", None) == (date(2026, 12, 1), date(2026, 12, 5))
    assert resolve_range(rt, "last_month", None) == (date(2026, 11, 1), date(2026, 11, 30))
    assert resolve_range(rt, None, None) == (date(2026, 11, 29), date(2026, 12, 5))
    assert resolve_range(rt, "2026-12-01", None) == (date(2026, 12, 1), date(2026, 12, 1))
    assert resolve_range(rt, None, "2026-12-01") == (date(2026, 12, 1), date(2026, 12, 1))
    with pytest.raises(ValueError):
        resolve_range(rt, "soon", "later")
    with pytest.raises(ValueError):
        resolve_range(rt, "2026-12-02", "2026-12-01")
    assert previous_period(date(2026, 12, 5), date(2026, 12, 5), "previous_week")[0] == date(
        2026, 11, 28
    )
    assert previous_period(date(2026, 12, 1), date(2026, 12, 5)) == (
        date(2026, 11, 26),
        date(2026, 11, 30),
    )


def test_admin_tools(rt: Runtime) -> None:
    t = tools(rt)
    acc = t["list_accounts"]()
    assert "synthetic demo" in acc["verdict"] and len(acc["accounts"]) == 2
    inv = t["inventory_tree"]("springserve")
    names = [u["name"] for s in inv["accounts"][0]["sites"] for u in s["units"]]
    assert "Contoso – CTV Midroll" in names
    assert inv["accounts"][0]["supply_routers"][0]["id"] == "sr-901"
    tl = t["targeting_lookup"]()
    assert tl["key_values"] == {"genre": ["kids"]} and "US" in tl["countries"]
    with pytest.raises(ConnectorError):
        t["inventory_tree"]("magnite")


def test_find_campaign_is_typo_tolerant(rt: Runtime) -> None:
    t = tools(rt)
    hits = t["find_campaign"]("tailspn toys")["results"]
    assert {"li-5001", "li-5002"} <= {h["id"] for h in hits}
    assert t["find_campaign"]("dt-8001")["results"][0]["id"] == "dt-8001"
    assert t["find_campaign"]("zzzzqqq")["results"] == []
    adatum = t["find_campaign"]("adatum", platform="springserve")["results"]
    assert adatum and all(h["platform"] == "springserve" for h in adatum)


def test_get_entity_tools(rt: Runtime) -> None:
    t = tools(rt)
    li = t["get_line_item"]("li-5101")
    assert li["entity"]["attributes"]["sizes"] == ["300x250", "728x90"]
    assert li["creatives"][0]["attributes"]["size"] == "970x250"
    assert t["get_line_item"]("Woodgrove Bank")["entity"]["id"] == "li-5101"
    dt = t["ss_get_demand_tag"]("dt-8005")
    assert dt["entity"]["attributes"]["timeout_ms"] == 2500
    with pytest.raises(ConnectorError):
        t["get_line_item"]("dt-8001")


def test_revenue_summary_previous_week(rt: Runtime) -> None:
    out = tools(rt)["revenue_summary"]("yesterday", compare="previous_week")
    assert out["verdict"].startswith("Revenue 2026-12-05")
    assert out["comparison"]["start"] == "2026-11-28"
    assert out["total"]["change"]["revenue"] < -0.03
    gam = next(b for b in out["by_platform"] if b["platform"] == "gam")
    assert gam["change"]["fill_rate_points"] < 0
    assert gam["current"]["revenue"]["currency"] == "USD"
    only = tools(rt)["revenue_summary"]("last_7_days", platform="gam")
    assert "total" not in only and len(only["by_platform"]) == 1


def test_run_report(rt: Runtime) -> None:
    t = tools(rt)
    out = t["run_report"](
        "yesterday", dimensions=["demand_partner"], platform="gam", sort_by="revenue", limit=2
    )
    assert len(out["rows"]) == 2 and "top 2" in out["verdict"]
    revs = [r["revenue"]["amount"] for r in out["rows"]]
    assert revs == sorted(revs, reverse=True)
    hourly = t["run_report"](
        "yesterday",
        dimensions=["hour"],
        filters={"site": ["acme-news"]},
        platform="gam",
        sort_by="fill_rate",
        limit=24,
    )
    assert len(hourly["rows"]) == 24
    with pytest.raises(ValueError, match="unknown dimension"):
        t["run_report"]("yesterday", dimensions=["planet"])


def test_change_history(rt: Runtime) -> None:
    t = tools(rt)
    out = t["change_history"]("yesterday")
    assert out["changes"][0]["entity_id"] == "li-9001"  # newest first
    only = t["change_history"]("last_28_days", entity_id="dt-8001")
    assert [c["field"] for c in only["changes"]] == ["vast_endpoint_url"]


def test_write_tools_through_guard(rt: Runtime, rt_readonly: Runtime) -> None:
    t = tools(rt)
    with pytest.raises(ValueError):
        t["pause_or_resume"]("li-5001", "delete")
    dry = t["pause_or_resume"]("dt-8005", "pause")
    assert dry["diff"]["changes"][0]["after"] == "paused"
    done = t["pause_or_resume"](
        "dt-8005", "pause", dry_run=False, confirm_token=dry["confirm_token"]
    )
    assert done["verdict"].startswith("Applied")

    # Reorder: move Fourth Coffee above Coho on st-601; every other tag is kept.
    dry = t["ss_update_demand_priorities"](
        "st-601", [{"demand_tag_id": "dt-8005", "tier": 2, "priority": 1}]
    )
    after = dry["diff"]["changes"][0]["after"]
    assert len(after) == 5 and after[1]["demand_tag_id"] in ("dt-8002", "dt-8005")
    with pytest.raises(ConnectorError):
        t["ss_update_demand_priorities"]("st-999", [])

    ro = tools(rt_readonly)["pause_or_resume"]("li-5001", "pause")
    assert ro["writes_enabled"] is False and "OPENADS_ENABLE_WRITES" in ro["next_step"]

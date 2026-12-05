"""End to end over the MCP protocol with an in-process client."""

from typing import Any

import pytest
from mcp import Client

from openads.profiles import PROFILES, select_tools
from openads.runtime import Runtime
from openads.server import build_server
from openads.tools import all_tools

pytestmark = pytest.mark.anyio

EXPECTED = {
    "adops": {
        "list_accounts",
        "inventory_tree",
        "targeting_lookup",
        "find_campaign",
        "get_line_item",
        "ss_get_demand_tag",
        "pause_or_resume",
        "ss_update_demand_priorities",
        "ss_supply_demand_map",
    },
    "yield": {
        "list_accounts",
        "inventory_tree",
        "targeting_lookup",
        "run_report",
        "revenue_summary",
        "change_history",
        "ss_report",
        "ss_demand_scorecard",
        "ss_pod_performance",
        "diagnose_revenue_drop",
        "revenue_bridge",
        "detect_anomalies",
    },
    "troubleshoot": {
        "list_accounts",
        "inventory_tree",
        "targeting_lookup",
        "find_campaign",
        "get_line_item",
        "ss_get_demand_tag",
        "run_report",
        "revenue_summary",
        "change_history",
        "ss_report",
        "ss_supply_demand_map",
        "ss_demand_scorecard",
        "ss_pod_performance",
        "ss_vast_errors",
        "diagnose_revenue_drop",
        "revenue_bridge",
        "detect_anomalies",
    },
}


@pytest.mark.parametrize("profile", ["adops", "yield", "troubleshoot", "all"])
async def test_profiles_expose_only_their_tools(rt: Runtime, profile: str) -> None:
    async with Client(build_server(rt, profile)) as client:
        names = {t.name for t in (await client.list_tools()).tools}
    if profile == "all":
        assert names == {s.name for s in all_tools(rt)}
    else:
        assert names == EXPECTED[profile]


def test_unknown_profile(rt: Runtime) -> None:
    with pytest.raises(ValueError, match="unknown profile"):
        select_tools(all_tools(rt), "sales")
    assert set(PROFILES) == {"all", "adops", "yield", "troubleshoot"}


async def test_annotations_mark_writes(rt: Runtime) -> None:
    async with Client(build_server(rt)) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    assert tools["pause_or_resume"].annotations.destructive_hint is True  # type: ignore[union-attr]
    assert tools["revenue_summary"].annotations.read_only_hint is True  # type: ignore[union-attr]
    assert "priorities" in tools["ss_update_demand_priorities"].input_schema["properties"]


async def _call(client: Client, name: str, args: dict[str, Any]) -> Any:
    res = await client.call_tool(name, args)
    return res


async def test_revenue_question_over_mcp(rt: Runtime) -> None:
    async with Client(build_server(rt, "yield")) as client:
        res = await _call(
            client, "revenue_summary", {"start_date": "yesterday", "compare": "previous_week"}
        )
    assert not res.is_error
    assert res.structured_content["verdict"].startswith("Revenue 2026-12-05")



async def test_why_did_revenue_drop_over_mcp(rt: Runtime) -> None:
    async with Client(build_server(rt, "troubleshoot")) as client:
        res = await _call(client, "diagnose_revenue_drop", {"day": "yesterday"})
    assert not res.is_error
    out = res.structured_content
    assert out["platform"] == "gam" and out["started_at_hour"] == 11
    assert out["changes"][0]["entity_id"] == "li-9001"


async def test_guarded_write_over_mcp(rt: Runtime, rt_readonly: Runtime) -> None:
    async with Client(build_server(rt, "adops")) as client:
        dry = (
            await _call(client, "pause_or_resume", {"entity_id": "li-5001", "action": "pause"})
        ).structured_content
        refused = await _call(
            client, "pause_or_resume", {"entity_id": "li-5001", "action": "pause", "dry_run": False}
        )
        assert refused.is_error
        ok = await _call(
            client,
            "pause_or_resume",
            {
                "entity_id": "li-5001",
                "action": "pause",
                "dry_run": False,
                "confirm_token": dry["confirm_token"],
            },
        )
        assert not ok.is_error and ok.structured_content["verdict"].startswith("Applied")
    async with Client(build_server(rt_readonly, "adops")) as client:
        blocked = await _call(
            client,
            "pause_or_resume",
            {
                "entity_id": "li-5001",
                "action": "pause",
                "dry_run": False,
                "confirm_token": dry["confirm_token"],
            },
        )
        assert blocked.is_error

"""End to end over the MCP protocol with an in-process client."""

from typing import Any

import pytest
from conftest import PRODUCT
from mcp import Client

from openads_core.profiles import PROFILES, select_tools
from openads_core.runtime import Runtime
from openads_core.server import build_server
from openads_core.tools import all_tools

pytestmark = pytest.mark.anyio

EXPECTED = {
    "adops": {
        "list_accounts",
        "inventory_tree",
        "targeting_lookup",
        "find_campaign",
        "pause_or_resume",
        "reconcile_delivery",
        "reconcile_billing",
        "morning_summary",
    },
    "yield": {
        "list_accounts",
        "inventory_tree",
        "targeting_lookup",
        "run_report",
        "revenue_summary",
        "change_history",
        "diagnose_revenue_drop",
        "revenue_bridge",
        "detect_anomalies",
        "reconcile_delivery",
        "reconcile_billing",
        "morning_summary",
        "weekly_partner_review",
        "publisher_scorecard",
        "run_alerts",
        "refresh_impact",
        "floor_breakeven",
        "floor_landscape",
        "floor_simulate",
        "floor_test_review",
    },
    "troubleshoot": {
        "list_accounts",
        "inventory_tree",
        "targeting_lookup",
        "find_campaign",
        "run_report",
        "revenue_summary",
        "change_history",
        "diagnose_revenue_drop",
        "revenue_bridge",
        "detect_anomalies",
        "reconcile_delivery",
        "morning_summary",
        "run_alerts",
    },
}


@pytest.mark.parametrize("profile", ["adops", "yield", "troubleshoot", "all"])
async def test_profiles_expose_only_their_tools(rt: Runtime, profile: str) -> None:
    async with Client(build_server(PRODUCT, rt, profile)) as client:
        names = {t.name for t in (await client.list_tools()).tools}
    if profile == "all":
        assert names == {s.name for s in all_tools(PRODUCT, rt)}
    else:
        assert names == EXPECTED[profile]


def test_unknown_profile(rt: Runtime) -> None:
    with pytest.raises(ValueError, match="unknown profile"):
        select_tools(all_tools(PRODUCT, rt), "sales")
    assert set(PROFILES) == {"all", "adops", "yield", "troubleshoot"}


async def test_annotations_mark_writes(rt: Runtime) -> None:
    async with Client(build_server(PRODUCT, rt)) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    assert tools["pause_or_resume"].annotations.destructive_hint is True  # type: ignore[union-attr]
    assert tools["revenue_summary"].annotations.read_only_hint is True  # type: ignore[union-attr]


async def _call(client: Client, name: str, args: dict[str, Any]) -> Any:
    res = await client.call_tool(name, args)
    return res


async def test_revenue_question_over_mcp(rt: Runtime) -> None:
    async with Client(build_server(PRODUCT, rt, "yield")) as client:
        res = await _call(
            client, "revenue_summary", {"start_date": "yesterday", "compare": "previous_week"}
        )
    assert not res.is_error
    assert res.structured_content["verdict"].startswith("Revenue 2026-12-05")


async def test_why_did_revenue_drop_over_mcp(rt: Runtime) -> None:
    async with Client(build_server(PRODUCT, rt, "troubleshoot")) as client:
        res = await _call(client, "diagnose_revenue_drop", {"day": "yesterday"})
    assert not res.is_error
    out = res.structured_content
    assert out["platform"] == "gam" and out["started_at_hour"] == 11
    assert out["changes"][0]["entity_id"] == "li-9001"


async def test_guarded_write_over_mcp(rt: Runtime, rt_readonly: Runtime) -> None:
    async with Client(build_server(PRODUCT, rt, "adops")) as client:
        dry = (
            await _call(client, "pause_or_resume", {"entity_id": "li-5001", "action": "pause"})
        ).structured_content
        refused = await _call(
            client, "pause_or_resume", {"entity_id": "li-5001", "action": "pause", "dry_run": False}
        )
        assert refused.is_error
        assert (
            "Write refused" in refused.content[0].text
            and "confirm_token" in refused.content[0].text
        )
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
    async with Client(build_server(PRODUCT, rt_readonly, "adops")) as client:
        names = {t.name for t in (await client.list_tools()).tools}
        assert "pause_or_resume" not in names and "find_campaign" in names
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


async def test_bad_argument_reaches_the_model(rt: Runtime) -> None:
    async with Client(build_server(PRODUCT, rt, "yield")) as client:
        res = await _call(client, "floor_simulate", {"new_floor": -1})
    assert res.is_error and "cannot be negative" in res.content[0].text

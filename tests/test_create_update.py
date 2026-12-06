"""Generic create / update writes on the demo connector, always through the guard."""

from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from openads_core.connectors.base import ConnectorError
from openads_core.connectors.demo.connector import DemoConnector
from openads_core.guard import WriteBlocked, WriteGuard
from openads_core.model import Platform, WriteAction


def guard(tmp_path: Path, enabled: bool = True) -> WriteGuard:
    return WriteGuard(enabled=enabled, secret=b"s" * 32, audit_path=tmp_path / "audit.jsonl")


def order(oid: str = "ord-new-1", **extra: Any) -> dict[str, Any]:
    return {
        "id": oid,
        "platform": "gam",
        "type": "order",
        "name": "Northwind Traders – Spring",
        "attributes": {"advertiser": "Northwind Traders"},
        **extra,
    }


def create(gam: DemoConnector, entities: list[dict[str, Any]]) -> WriteAction:
    return WriteAction(
        platform=Platform.GAM,
        account_id=gam.account_id,
        kind="create",
        entity_id="new",
        params={"entities": entities, "label": "Northwind Traders – Spring", "warnings": ["w"]},
    )


def test_create_dry_run_then_apply(gam: DemoConnector, tmp_path: Path) -> None:
    g = guard(tmp_path)
    li = {
        "id": "li-new-1",
        "platform": "gam",
        "type": "line_item",
        "name": "Northwind – Spring – Display",
        "parent_id": "ord-new-1",
        "status": "paused",
        "attributes": {"goal_impressions": 1000},
    }
    action = create(gam, [order(), li])
    dry = g.run(gam, action)
    assert gam.entity("ord-new-1") is None
    assert dry["diff"]["warnings"] == ["w"]
    assert [c["field"] for c in dry["diff"]["changes"]] == [
        "create order ord-new-1",
        "create line_item li-new-1",
    ]
    assert "create order ord-new-1" in dry["verdict"]
    out = g.run(gam, action, dry_run=False, confirm_token=dry["confirm_token"])
    assert out["verdict"].startswith("Applied")
    made = gam.entity("li-new-1")
    assert made is not None and made.parent_id == "ord-new-1" and made.status == "paused"
    evs = gam.changes(*_window())
    assert {e.entity_id for e in evs if e.user == "openads (demo write)"} == {
        "ord-new-1",
        "li-new-1",
    }
    # Applying again is refused: the ids exist now.
    with pytest.raises(ConnectorError, match="already exist"):
        g.run(gam, action)


def _window():  # type: ignore[no-untyped-def]
    from datetime import datetime

    from openads_core.connectors.demo.world import TZ

    now = datetime.now(TZ)
    return now - timedelta(days=1), now + timedelta(days=1)


def test_create_validation(gam: DemoConnector, tmp_path: Path) -> None:
    g = guard(tmp_path)
    with pytest.raises(ConnectorError, match="at least one"):
        g.run(gam, create(gam, []))
    with pytest.raises(ConnectorError, match="already exist"):
        g.run(gam, create(gam, [order("li-5001")]))
    with pytest.raises(ConnectorError, match="already exist or repeat"):
        g.run(gam, create(gam, [order(), order()]))
    with pytest.raises(ConnectorError, match="unknown parent"):
        g.run(gam, create(gam, [order(parent_id="ord-missing")]))
    with pytest.raises(ConnectorError, match="another platform"):
        g.run(gam, create(gam, [order(platform="springserve")]))
    with pytest.raises(ConnectorError, match="invalid entity"):
        g.run(gam, create(gam, [{"id": "x"}]))


def test_bulk_update(gam: DemoConnector, tmp_path: Path) -> None:
    g = guard(tmp_path)
    updates = [
        {"entity_id": "li-5001", "field": "attributes.frequency_cap", "value": "3 per day"},
        {"entity_id": "li-5002", "field": "status", "value": "active"},  # already active
        {"entity_id": "li-5002", "field": "name", "value": "Tailspin – Display"},
    ]
    action = WriteAction(
        platform=Platform.GAM,
        account_id=gam.account_id,
        kind="update",
        entity_id="bulk",
        params={"updates": updates},
    )
    dry = g.run(gam, action)
    assert dry["diff"]["entity_name"] == "3 change(s)"
    assert dry["diff"]["changes"][0] == {
        "field": "li-5001.attributes.frequency_cap",
        "before": "1 per day",
        "after": "3 per day",
    }
    assert any("already in place" in w for w in dry["diff"]["warnings"])
    g.run(gam, action, dry_run=False, confirm_token=dry["confirm_token"])
    li = gam.entity("li-5001")
    assert li is not None and li.attributes["frequency_cap"] == "3 per day"
    assert gam.entity("li-5002").name == "Tailspin – Display"  # type: ignore[union-attr]
    ev = [e for e in gam.changes(*_window()) if e.entity_id == "li-5001"]
    assert ev[-1].field == "frequency_cap" and ev[-1].old_value == "1 per day"
    bad = action.model_copy(
        update={"params": {"updates": [{"entity_id": "li-5001", "field": "rate", "value": 1}]}}
    )
    with pytest.raises(ConnectorError, match="cannot update"):
        g.run(gam, bad)
    with pytest.raises(ConnectorError, match="at least one"):
        g.run(gam, action.model_copy(update={"params": {"updates": []}}))


def test_writes_disabled_and_long_summary(gam: DemoConnector, tmp_path: Path) -> None:
    off = guard(tmp_path, enabled=False)
    many = [order(f"ord-n-{i}") for i in range(8)]
    dry = off.run(gam, create(gam, many))
    assert dry["writes_enabled"] is False and "confirm_token" not in dry
    assert "and 5 more" in dry["verdict"]
    with pytest.raises(WriteBlocked, match="disabled"):
        off.run(gam, create(gam, many), dry_run=False, confirm_token="x.y")
    assert gam.entity("ord-n-0") is None

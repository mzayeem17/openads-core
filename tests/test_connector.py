from datetime import timedelta

import pytest
from conftest import END

from openads_core.connectors.base import Connector, ConnectorError, UnsupportedError, group_rows
from openads_core.connectors.demo.connector import DemoConnector
from openads_core.model import Dimension as D
from openads_core.model import EntityType, MetricRow, Money, Platform, ReportQuery, WriteAction


def test_filters_match_ids_and_names(gam: DemoConnector) -> None:
    by_id = gam.report(ReportQuery(start_date=END, end_date=END, filters={D.DEMAND: ["li-9001"]}))
    by_name = gam.report(
        ReportQuery(start_date=END, end_date=END, filters={D.DEMAND: ["adx backfill — display"]})
    )
    assert by_id.rows[0].revenue == by_name.rows[0].revenue
    assert any("demand requests" in n for n in by_id.notes)


def test_range_clipping_and_errors(gam: DemoConnector) -> None:
    rep = gam.report(ReportQuery(start_date=END - timedelta(days=200), end_date=END))
    assert any("clipped" in n for n in rep.notes)
    with pytest.raises(ConnectorError):
        gam.report(
            ReportQuery(start_date=END + timedelta(days=1), end_date=END + timedelta(days=2))
        )
    with pytest.raises(ConnectorError, match="hourly"):
        gam.report(
            ReportQuery(start_date=END - timedelta(days=10), end_date=END, dimensions=[D.HOUR])
        )


def test_hourly_sums_to_daily(gam: DemoConnector, ss: DemoConnector) -> None:
    for c, flt in ((gam, {D.SITE: ["acme-news"]}), (ss, {D.DEMAND: ["dt-8001"]})):
        daily = c.report(ReportQuery(start_date=END, end_date=END, filters=flt)).rows[0]
        hourly = c.report(
            ReportQuery(start_date=END, end_date=END, dimensions=[D.HOUR], filters=flt)
        ).rows
        assert len(hourly) == 24
        assert sum(r.impressions for r in hourly) == pytest.approx(daily.impressions, rel=1e-6)
        assert sum(r.requests for r in hourly) == pytest.approx(daily.requests, rel=1e-6)
        assert sum(r.revenue.amount for r in hourly) == pytest.approx(
            daily.revenue.amount, rel=1e-6
        )
    codes = ss.report(
        ReportQuery(start_date=END, end_date=END, dimensions=[D.HOUR, D.VAST_ERROR_CODE])
    ).rows
    assert codes and all(r.impressions == 0 for r in codes)


def test_ctv_hourly_pods(ss: DemoConnector) -> None:
    rows = ss.report(
        ReportQuery(
            start_date=END, end_date=END, dimensions=[D.HOUR], filters={D.AD_UNIT: ["st-602"]}
        )
    ).rows
    assert all(0 < r.pod_slot_fill_rate < 1 for r in rows)  # type: ignore[operator]


def test_entities_and_search(gam: DemoConnector, ss: DemoConnector) -> None:
    assert gam.entity("li-5001") is not None
    assert gam.entity("nope") is None
    assert [e.id for e in gam.entities(search="woodgrove") if e.type == EntityType.LINE_ITEM] == [
        "li-5101"
    ]
    st = ss.entity("st-601")
    assert st is not None
    tiers = [p["tier"] for p in st.attributes["demand_tag_priorities"]]
    assert tiers == sorted(tiers)
    assert gam.describe()["demo"] is True


def test_writes_preview_and_apply(gam: DemoConnector, ss: DemoConnector) -> None:
    pause = WriteAction(
        platform=Platform.GAM,
        account_id=gam.account_id,
        kind="set_status",
        entity_id="li-5001",
        params={"status": "paused"},
    )
    diff = gam.preview_write(pause)
    assert diff.changes[0].before == "active" and diff.changes[0].after == "paused"
    assert gam.entity("li-5001").status == "active"  # type: ignore[union-attr]
    gam.apply_write(pause)
    assert gam.entity("li-5001").status == "paused"  # type: ignore[union-attr]
    assert gam.preview_write(pause).warnings  # already paused
    # A fresh connector over the same world is unaffected.
    assert DemoConnector(Platform.GAM, END).entity("li-5001").status == "active"  # type: ignore[union-attr]

    with pytest.raises(ConnectorError):
        gam.preview_write(pause.model_copy(update={"params": {"status": "deleted"}}))
    with pytest.raises(UnsupportedError):
        gam.preview_write(pause.model_copy(update={"entity_id": "au-1001"}))
    with pytest.raises(UnsupportedError):
        gam.preview_write(pause.model_copy(update={"kind": "delete"}))

    st = ss.entity("st-601")
    assert st is not None
    current = st.attributes["demand_tag_priorities"]
    dropped = WriteAction(
        platform=Platform.SPRINGSERVE,
        account_id=ss.account_id,
        kind="set_priorities",
        entity_id="st-601",
        params={"priorities": current[:1]},
    )
    with pytest.raises(ConnectorError, match="replaces the whole priority list"):
        ss.preview_write(dropped)
    allowed = dropped.model_copy(
        update={"params": {"priorities": current[:1], "allow_removal": True}}
    )
    assert ss.preview_write(allowed).warnings
    bogus = dropped.model_copy(
        update={
            "params": {
                "priorities": [*current, {"demand_tag_id": "dt-x", "tier": 1, "priority": 1}]
            }
        }
    )
    with pytest.raises(ConnectorError, match="unknown"):
        ss.preview_write(bogus)
    with pytest.raises(UnsupportedError):
        ss.preview_write(dropped.model_copy(update={"entity_id": "dt-8001"}))


def test_base_connector_defaults() -> None:
    class Minimal(Connector):
        platform = Platform.GAM
        account_id = "m"
        account_name = "Minimal"

        def report(self, query):  # type: ignore[no-untyped-def]
            raise NotImplementedError

        def entities(self, entity_type=None, search=None):  # type: ignore[no-untyped-def]
            return []

        def changes(self, start, end):  # type: ignore[no-untyped-def]
            return []

    m = Minimal()
    a = WriteAction(platform=Platform.GAM, account_id="m", kind="x", entity_id="y")
    with pytest.raises(UnsupportedError):
        m.preview_write(a)
    with pytest.raises(UnsupportedError):
        m.apply_write(a)
    assert m.entity("y") is None


def test_group_rows() -> None:
    rows = [
        MetricRow(dimensions={"a": "1", "b": "x"}, impressions=1, revenue=Money(amount=1)),
        MetricRow(dimensions={"a": "1", "b": "y"}, impressions=2, revenue=Money(amount=2)),
        MetricRow(dimensions={"a": "2", "b": "y"}, impressions=4, revenue=Money(amount=4)),
    ]
    out = group_rows(rows, ["a"])
    assert [(r.dimensions["a"], r.impressions) for r in out] == [("1", 3), ("2", 4)]

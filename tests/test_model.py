from datetime import date

import pytest
from pydantic import ValidationError

from openads_core.model import (
    Dimension,
    MetricRow,
    Money,
    Platform,
    ReportQuery,
    WriteAction,
    sum_rows,
)


def test_money_arithmetic_and_currency_rules() -> None:
    a = Money(amount=1.5, currency="usd")
    assert a.currency == "USD"
    assert (a + Money(amount=2)).amount == 3.5
    assert (a - Money(amount=0.5)).amount == 1.0
    assert str(Money(amount=1234.5)) == "1,234.50 USD"
    with pytest.raises(ValueError):
        _ = a + Money(amount=1, currency="EUR")
    with pytest.raises(ValidationError):
        Money(amount=1, currency="US")


def test_derived_rates_are_fractions_and_none_safe() -> None:
    r = MetricRow(
        requests=1000,
        impressions=250,
        revenue=Money(amount=1.0),
        bids=500,
        wins=200,
        errors=10,
        timeouts=5,
        pod_time_requested=120,
        pod_time_filled=60,
        pod_slots_requested=4,
        pod_slots_filled=3,
    )
    assert r.fill_rate == 0.25
    assert r.ecpm == pytest.approx(4.0)
    assert r.rpm == pytest.approx(1.0)
    assert r.win_rate == 0.4
    assert r.bid_rate == 0.5
    assert r.error_rate == 0.01
    assert r.timeout_rate == 0.005
    assert r.pod_time_fill_rate == 0.5
    assert r.pod_slot_fill_rate == 0.75
    empty = MetricRow()
    assert empty.fill_rate is None and empty.ecpm is None
    assert empty.measure("fill_rate") == 0.0
    assert r.measure("revenue") == 1.0
    d = r.to_dict()
    assert d["revenue"] == {"amount": 1.0, "currency": "USD"}
    assert d["fill_rate"] == 0.25


def test_sum_rows_adds_measures_not_rates() -> None:
    a = MetricRow(requests=100, impressions=50, revenue=Money(amount=1))
    b = MetricRow(requests=300, impressions=50, revenue=Money(amount=3))
    s = sum_rows([a, b], {"site": "x"})
    assert s.requests == 400 and s.impressions == 100 and s.revenue.amount == 4
    assert s.fill_rate == 0.25  # not the average of 0.5 and 0.1667
    assert s.dimensions == {"site": "x"}
    assert sum_rows([]).requests == 0
    with pytest.raises(ValueError):
        sum_rows([a, MetricRow(revenue=Money(amount=1, currency="EUR"))])


def test_report_query_validates_dates() -> None:
    q = ReportQuery(
        start_date=date(2026, 1, 1), end_date=date(2026, 1, 2), dimensions=[Dimension.DATE]
    )
    assert q.timezone == "UTC"
    with pytest.raises(ValidationError):
        ReportQuery(start_date=date(2026, 1, 2), end_date=date(2026, 1, 1))


def test_write_action_fingerprint_is_stable_and_specific() -> None:
    a = WriteAction(
        platform=Platform.GAM,
        account_id="x",
        kind="set_status",
        entity_id="li-1",
        params={"status": "paused", "b": 1},
    )
    b = WriteAction(
        platform=Platform.GAM,
        account_id="x",
        kind="set_status",
        entity_id="li-1",
        params={"b": 1, "status": "paused"},
    )
    c = WriteAction(
        platform=Platform.GAM,
        account_id="x",
        kind="set_status",
        entity_id="li-2",
        params={"status": "paused", "b": 1},
    )
    assert a.fingerprint() == b.fingerprint() != c.fingerprint()

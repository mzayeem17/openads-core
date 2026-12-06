"""Unified data model shared by every connector and tool.

Conventions (from docs/02-design.md):

* Money is always ``{amount, currency}``.
* Rates are fractions (0.25, never 25).
* Dates are ISO 8601; every report states its time zone.
"""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

DEFAULT_CURRENCY = "USD"


class Money(BaseModel):
    """An amount of money in one currency."""

    model_config = ConfigDict(frozen=True)

    amount: float
    currency: str = DEFAULT_CURRENCY

    @field_validator("currency")
    @classmethod
    def _upper(cls, v: str) -> str:
        if len(v) != 3 or not v.isalpha():
            raise ValueError(f"currency must be a 3-letter ISO 4217 code, got {v!r}")
        return v.upper()

    def __add__(self, other: Money) -> Money:
        self._same(other)
        return Money(amount=round(self.amount + other.amount, 6), currency=self.currency)

    def __sub__(self, other: Money) -> Money:
        self._same(other)
        return Money(amount=round(self.amount - other.amount, 6), currency=self.currency)

    def _same(self, other: Money) -> None:
        if self.currency != other.currency:
            raise ValueError(f"cannot combine {self.currency} and {other.currency}")

    @classmethod
    def zero(cls, currency: str = DEFAULT_CURRENCY) -> Money:
        return cls(amount=0.0, currency=currency)

    def __str__(self) -> str:
        return f"{self.amount:,.2f} {self.currency}"


class Platform(StrEnum):
    GAM = "gam"
    SPRINGSERVE = "springserve"


class EntityType(StrEnum):
    # GAM
    ADVERTISER = "advertiser"
    ORDER = "order"
    LINE_ITEM = "line_item"
    CREATIVE = "creative"
    AD_UNIT = "ad_unit"
    PRICING_RULE = "pricing_rule"
    YIELD_GROUP = "yield_group"  # Open Bidding / mediation yield group
    # SpringServe
    SUPPLY_TAG = "supply_tag"
    DEMAND_TAG = "demand_tag"
    SUPPLY_ROUTER = "supply_router"
    CAMPAIGN = "campaign"
    # Shared
    DEMAND_PARTNER = "demand_partner"
    SUPPLY_PARTNER = "supply_partner"
    SITE = "site"
    DEAL = "deal"
    KEY_VALUE = "key_value"


class Entity(BaseModel):
    """Anything that can be trafficked or reported on."""

    id: str
    platform: Platform
    type: EntityType
    name: str
    status: str = "active"
    parent_id: str | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)


class Dimension(StrEnum):
    """Unified report dimensions. Connectors map these to platform names."""

    DATE = "date"
    HOUR = "hour"
    PLATFORM = "platform"
    SITE = "site"
    AD_UNIT = "ad_unit"  # GAM ad unit / SpringServe supply tag
    DEMAND_PARTNER = "demand_partner"
    DEMAND = "demand"  # GAM line item / SpringServe demand tag
    ORDER = "order"
    ADVERTISER = "advertiser"
    COUNTRY = "country"
    DEVICE = "device"
    FORMAT = "format"  # display / video / ctv
    VAST_ERROR_CODE = "vast_error_code"
    DEMAND_CHANNEL = "demand_channel"  # GAM: Ad server / Ad Exchange / Open Bidding / …
    AD_SIZE = "ad_size"  # creative size, e.g. 300x250 or 640x480v


# Dimensions that split by demand: rows at this level count demand requests, not supply requests.
DEMAND_DIMENSIONS = frozenset(
    {
        Dimension.DEMAND,
        Dimension.DEMAND_PARTNER,
        Dimension.ORDER,
        Dimension.ADVERTISER,
        Dimension.DEMAND_CHANNEL,
    }
)


class Measure(StrEnum):
    """Additive measures stored on every row. Rates are derived, never stored."""

    REQUESTS = "requests"
    IMPRESSIONS = "impressions"
    REVENUE = "revenue"
    BIDS = "bids"
    WINS = "wins"
    ERRORS = "errors"
    TIMEOUTS = "timeouts"
    CLICKS = "clicks"
    POD_TIME_REQUESTED = "pod_time_requested"
    POD_TIME_FILLED = "pod_time_filled"
    POD_SLOTS_REQUESTED = "pod_slots_requested"
    POD_SLOTS_FILLED = "pod_slots_filled"
    MEASURABLE_IMPRESSIONS = "measurable_impressions"  # Active View eligible + measured
    VIEWABLE_IMPRESSIONS = "viewable_impressions"


ADDITIVE_MEASURES: tuple[str, ...] = tuple(m.value for m in Measure)


def _ratio(num: float, den: float) -> float | None:
    return num / den if den else None


class MetricRow(BaseModel):
    """One row of a unified report: dimension values plus additive measures.

    Derived rates (fill, eCPM, RPM, …) are computed, so aggregating rows never averages rates.
    """

    dimensions: dict[str, str] = Field(default_factory=dict)
    requests: float = 0
    impressions: float = 0
    revenue: Money = Field(default_factory=Money.zero)
    bids: float = 0
    wins: float = 0
    errors: float = 0
    timeouts: float = 0
    clicks: float = 0
    pod_time_requested: float = 0
    pod_time_filled: float = 0
    pod_slots_requested: float = 0
    pod_slots_filled: float = 0
    measurable_impressions: float = 0
    viewable_impressions: float = 0

    @property
    def fill_rate(self) -> float | None:
        return _ratio(self.impressions, self.requests)

    @property
    def ecpm(self) -> float | None:
        r = _ratio(self.revenue.amount, self.impressions)
        return None if r is None else r * 1000

    @property
    def rpm(self) -> float | None:
        """Revenue per 1,000 requests."""
        r = _ratio(self.revenue.amount, self.requests)
        return None if r is None else r * 1000

    @property
    def win_rate(self) -> float | None:
        return _ratio(self.wins, self.bids)

    @property
    def bid_rate(self) -> float | None:
        return _ratio(self.bids, self.requests)

    @property
    def error_rate(self) -> float | None:
        return _ratio(self.errors, self.requests)

    @property
    def timeout_rate(self) -> float | None:
        return _ratio(self.timeouts, self.requests)

    @property
    def pod_time_fill_rate(self) -> float | None:
        return _ratio(self.pod_time_filled, self.pod_time_requested)

    @property
    def pod_slot_fill_rate(self) -> float | None:
        return _ratio(self.pod_slots_filled, self.pod_slots_requested)

    @property
    def unfilled_impressions(self) -> float | None:
        """Requests that served nothing (supply-level rows only make sense here)."""
        return max(self.requests - self.impressions, 0.0) if self.requests else None

    @property
    def viewability_rate(self) -> float | None:
        """Viewable / measurable impressions (Active View viewable %)."""
        return _ratio(self.viewable_impressions, self.measurable_impressions)

    @property
    def measurability_rate(self) -> float | None:
        return _ratio(self.measurable_impressions, self.impressions)

    def measure(self, name: str) -> float:
        """Read any additive measure or derived rate by name (None-safe: missing → 0)."""
        if name == "revenue":
            return self.revenue.amount
        if name in DERIVED_METRICS:
            v = getattr(self, name)
            return float(v) if v is not None else 0.0
        return float(getattr(self, name))

    def to_dict(self, rates: bool = True) -> dict[str, Any]:
        out: dict[str, Any] = dict(self.dimensions)
        for m in ADDITIVE_MEASURES:
            v = getattr(self, m)
            if m == "revenue":
                out[m] = {"amount": round(v.amount, 2), "currency": v.currency}
            elif v:
                out[m] = round(v, 2)
        if rates:
            for r in DERIVED_METRICS:
                v = getattr(self, r)
                if v is not None:
                    out[r] = round(v, 4)
        return out


DERIVED_METRICS: tuple[str, ...] = (
    "fill_rate",
    "ecpm",
    "rpm",
    "win_rate",
    "bid_rate",
    "error_rate",
    "timeout_rate",
    "pod_time_fill_rate",
    "pod_slot_fill_rate",
    "unfilled_impressions",
    "viewability_rate",
    "measurability_rate",
)


def sum_rows(rows: list[MetricRow], dimensions: dict[str, str] | None = None) -> MetricRow:
    """Add rows together. All rows must share one currency."""
    out = MetricRow(dimensions=dict(dimensions or {}))
    if not rows:
        return out
    currency = rows[0].revenue.currency
    totals = dict.fromkeys(ADDITIVE_MEASURES, 0.0)
    for r in rows:
        if r.revenue.currency != currency:
            raise ValueError("cannot sum rows with different currencies")
        for m in ADDITIVE_MEASURES:
            totals[m] += r.revenue.amount if m == "revenue" else getattr(r, m)
    fields: dict[str, Any] = {m: totals[m] for m in ADDITIVE_MEASURES if m != "revenue"}
    return MetricRow(
        dimensions=out.dimensions,
        revenue=Money(amount=totals["revenue"], currency=currency),
        **fields,
    )


class ReportQuery(BaseModel):
    """A platform-neutral report request."""

    start_date: date
    end_date: date
    dimensions: list[Dimension] = Field(default_factory=list)
    filters: dict[Dimension, list[str]] = Field(default_factory=dict)
    timezone: str = "UTC"

    @field_validator("end_date")
    @classmethod
    def _order(cls, v: date, info: Any) -> date:
        start = info.data.get("start_date")
        if start and v < start:
            raise ValueError("end_date is before start_date")
        return v


class Report(BaseModel):
    """Rows plus the context needed to read them correctly."""

    platform: Platform
    account_id: str
    query: ReportQuery
    rows: list[MetricRow]
    currency: str = DEFAULT_CURRENCY
    timezone: str = "UTC"
    cached: bool = False
    notes: list[str] = Field(default_factory=list)


class ChangeEvent(BaseModel):
    """One entry from GAM change history or the SpringServe changelog."""

    at: datetime
    platform: Platform
    account_id: str
    entity_type: EntityType
    entity_id: str
    entity_name: str
    user: str
    action: str
    field: str | None = None
    old_value: str | None = None
    new_value: str | None = None


class WriteAction(BaseModel):
    """A requested change to an ad server. Applied only through the write guard."""

    model_config = ConfigDict(frozen=True)

    platform: Platform
    account_id: str
    kind: str  # set_status, set_priorities, create, update
    entity_id: str
    params: dict[str, Any] = Field(default_factory=dict)

    def fingerprint(self) -> str:
        import json

        return json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))


class FieldChange(BaseModel):
    field: str
    before: Any
    after: Any


class WriteDiff(BaseModel):
    action: WriteAction
    entity_name: str
    changes: list[FieldChange]
    warnings: list[str] = Field(default_factory=list)

"""SpringServe's own report vocabulary, mapped to the unified model.

Used by the live connector (unified query → SpringServe request, and back) and by the demo
connector to answer ``ss_report`` calls written in SpringServe's names.
"""

from __future__ import annotations

from collections.abc import Callable

from openads.model import Dimension, MetricRow

# Unified dimension → SpringServe report dimension.
DIM_TO_SS: dict[Dimension, str] = {
    Dimension.AD_UNIT: "supply_tag_id",
    Dimension.DEMAND: "demand_tag_id",
    Dimension.DEMAND_PARTNER: "demand_partner_id",
    # SpringServe has no site object; the supply partner stands in for the publisher.
    Dimension.SITE: "supply_partner_id",
    Dimension.COUNTRY: "country",
    Dimension.DEVICE: "device_id",
    Dimension.VAST_ERROR_CODE: "vast_error_code",
    Dimension.ORDER: "campaign_id",
}
SS_TO_DIM: dict[str, Dimension] = {v: k for k, v in DIM_TO_SS.items()}
SS_TO_DIM["campaign_name"] = Dimension.ORDER

# Unified filter → SpringServe filter parameter.
FILTER_TO_SS: dict[Dimension, str] = {
    Dimension.AD_UNIT: "supply_tag_ids",
    Dimension.DEMAND: "demand_tag_ids",
    Dimension.DEMAND_PARTNER: "demand_partner_ids",
    Dimension.SITE: "supply_partner_ids",
    Dimension.COUNTRY: "country_codes",
    Dimension.DEVICE: "device_ids",
    Dimension.VAST_ERROR_CODE: "vast_error_codes",
    Dimension.ORDER: "campaign_ids",
}

# SpringServe device_id values (Reporting API) → unified device names.
DEVICE_IDS: dict[int, str] = {
    0: "other",
    1: "desktop",
    2: "mobile",
    3: "tablet",
    4: "ctv",
    5: "ctv",
    6: "other",
    7: "ctv",
}
DEVICE_NAME_TO_IDS: dict[str, list[int]] = {}
for _id, _name in DEVICE_IDS.items():
    DEVICE_NAME_TO_IDS.setdefault(_name, []).append(_id)

# Dimensions whose reports are capped at 3/min and only work for Today/Yesterday/Last 7 Days.
DOMAIN_DIMS = {"declared_domain", "detected_domain", "app_bundle", "app_name"}
DOMAIN_DATE_RANGES = ("Today", "Yesterday", "Last 7 Days")

# Counts the live connector requests to build unified rows.
UNIFIED_METRICS = [
    "revenue",
    "total_requests",
    "demand_requests",
    "impressions",
    "bids",
    "wins",
    "errors",
    "timeouts",
    "clicks",
    "pod_time_requested",
    "pod_time_filled",
    "pod_slot_requests",
    "pod_slot_request_fill_rate",
]

RATE_METRICS = {
    "fill_rate",
    "opportunity_fill_rate",
    "bid_rate",
    "win_rate",
    "error_rate",
    "timeout_rate",
    "click_through_rate",
    "pod_slot_request_fill_rate",
    "pod_time_request_fill_rate",
    "pod_slot_return_rate",
    "usable_request_rate",
    "opportunity_rate",
    "use_rate",
    "efficiency_rate",
    "win_fill_rate",
    "ias_ivt_rate",
    "blocked_request_rate",
}


def normalise_rate(name: str, value: float | None) -> float | None:
    """SpringServe has returned rates as percents (13.66) and as fractions (0.1366)."""
    if value is None or name not in RATE_METRICS:
        return value
    return value / 100 if value > 1.0 else value


def _r(x: float | None, scale: float = 1.0) -> float | None:
    return None if x is None else x * scale


# SpringServe metric name → how to compute it from a unified row (demo mode).
METRIC_FROM_ROW: dict[str, Callable[[MetricRow], float | None]] = {
    "revenue": lambda r: r.revenue.amount,
    "total_requests": lambda r: r.requests,
    "demand_requests": lambda r: r.requests,
    "opportunities": lambda r: r.requests,
    "impressions": lambda r: r.impressions,
    "total_impressions": lambda r: r.impressions,
    "fill_rate": lambda r: r.fill_rate,
    "opportunity_fill_rate": lambda r: r.fill_rate,
    "cpm": lambda r: r.ecpm,
    "rpm": lambda r: r.rpm,
    "bids": lambda r: r.bids,
    "wins": lambda r: r.wins,
    "bid_rate": lambda r: r.bid_rate,
    "win_rate": lambda r: r.win_rate,
    "errors": lambda r: r.errors,
    "error_rate": lambda r: r.error_rate,
    "timeouts": lambda r: r.timeouts,
    "timeout_rate": lambda r: r.timeout_rate,
    "clicks": lambda r: r.clicks,
    "click_through_rate": lambda r: r.clicks / r.impressions if r.impressions else None,
    "pod_time_requested": lambda r: r.pod_time_requested,
    "pod_time_filled": lambda r: r.pod_time_filled,
    "pod_slot_requests": lambda r: r.pod_slots_requested,
    "pod_slots_returned": lambda r: r.pod_slots_filled + r.errors if r.pod_slots_requested else 0,
    "pod_time_request_fill_rate": lambda r: r.pod_time_fill_rate,
    "pod_slot_request_fill_rate": lambda r: r.pod_slot_fill_rate,
    "pod_slot_return_rate": lambda r: (
        (r.pod_slots_filled + r.errors) / r.pod_slots_requested if r.pod_slots_requested else None
    ),
}

DEFAULT_NATIVE_METRICS = ["total_requests", "impressions", "fill_rate", "revenue", "cpm", "rpm"]

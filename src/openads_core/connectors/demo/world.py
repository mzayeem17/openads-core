"""A deterministic synthetic ad-ops world for demo mode and tests.

Every name here is fictional. The world covers one GAM network (display + web video) and one
SpringServe account (web video + CTV), 90 days ending on ``end_date`` (the last full day,
"yesterday" by default). Planted scenarios are listed in ``docs/demo-dataset.md`` and in
``PLANTED`` below so tests can assert the tools find them.

Grain:
  * ``DemandFact`` – day × ad unit/supply tag × demand (line item / demand tag) × country × device.
    ``requests`` here are demand requests (calls that reached that demand).
  * ``SupplyFact`` – day × ad unit/supply tag × country × device, with supply requests and the
    sum of all demand delivery. For CTV pods, requests are slot requests.
  * ``ErrorFact`` – VAST errors split by error code (video and CTV demand only).
"""

from __future__ import annotations

import zlib
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from openads_core.model import ChangeEvent, Entity, EntityType, Platform

DAYS = 90
GAM_ACCOUNT = "demo-gam-10000001"
SS_ACCOUNT = "demo-ss-20000001"
TZ_NAME = "America/New_York"
TZ = ZoneInfo(TZ_NAME)

COUNTRIES: dict[str, tuple[float, float]] = {
    # country: (traffic share, eCPM multiplier)
    "US": (0.62, 1.00),
    "GB": (0.14, 0.80),
    "CA": (0.12, 0.78),
    "IN": (0.12, 0.18),
}
DEVICE_ECPM = {"desktop": 1.0, "mobile": 0.82, "tablet": 0.9, "ctv": 1.0}

# Relative traffic by hour of day (network time zone), per format.
HOUR_CURVES: dict[str, list[float]] = {
    "display": [
        2,
        1.5,
        1,
        1,
        1,
        1.5,
        3,
        5,
        6,
        6.5,
        6.5,
        6.5,
        7,
        7,
        6.5,
        6,
        6,
        6,
        6,
        6,
        5.5,
        5,
        4,
        3,
    ],
    "video": [
        2,
        1.5,
        1,
        1,
        1,
        1.5,
        2.5,
        4,
        5,
        5.5,
        5.5,
        6,
        6,
        6,
        6,
        6,
        6.5,
        7,
        7.5,
        7.5,
        7,
        6,
        4.5,
        3,
    ],
    "ctv": [
        3,
        2,
        1.5,
        1,
        1,
        1,
        1.5,
        2,
        2.5,
        3,
        3.5,
        4,
        4,
        4,
        4,
        4.5,
        5,
        6,
        8,
        9.5,
        10,
        9.5,
        7.5,
        5,
    ],
}


def _norm(curve: list[float]) -> list[float]:
    s = sum(curve)
    return [c / s for c in curve]


HOUR_WEIGHTS = {k: _norm(v) for k, v in HOUR_CURVES.items()}


def _noise(*key: object, spread: float = 0.06) -> float:
    """Stable pseudo-random multiplier in [1 - spread, 1 + spread] for a key."""
    h = zlib.crc32("|".join(str(k) for k in key).encode())
    return 1 + spread * ((h % 20001) / 10000 - 1)


# --------------------------------------------------------------------------- inventory


@dataclass(frozen=True)
class Unit:
    id: str
    name: str
    platform: Platform
    site: str
    fmt: str  # display / video / ctv
    devices: dict[str, float]  # device → share of the unit's traffic
    base_requests: float  # per day, before country split
    fill: float  # target share of requests filled
    sizes: tuple[str, ...] = ()
    pod_seconds: int = 0  # CTV / video pods: requested pod length
    slots: int = 1  # ad slots per pod request
    ad_seconds: int = 0


SITES: dict[str, dict[str, str]] = {
    "acme-news": {"name": "Acme Media", "domain": "acme-news.example", "platform": "gam"},
    "fabrikam-living": {
        "name": "Fabrikam Living",
        "domain": "fabrikam-living.example",
        "platform": "gam",
    },
    "northwind-video": {
        "name": "Northwind Video",
        "domain": "northwind-video.example",
        "platform": "gam,springserve",
    },
    "contoso-tv": {
        "name": "Contoso Streaming",
        "domain": "com.contoso.streaming",
        "platform": "springserve",
    },
    "litware-fast": {
        "name": "Litware FAST Channels",
        "domain": "com.litware.fast",
        "platform": "springserve",
    },
}

G, S = Platform.GAM, Platform.SPRINGSERVE
UNITS: list[Unit] = [
    Unit(
        "au-1001",
        "acme-news/desktop/leaderboard",
        G,
        "acme-news",
        "display",
        {"desktop": 0.8, "tablet": 0.2},
        900_000,
        0.82,
        ("728x90", "970x250"),
    ),
    Unit(
        "au-1002",
        "acme-news/desktop/mpu",
        G,
        "acme-news",
        "display",
        {"desktop": 0.8, "tablet": 0.2},
        1_100_000,
        0.78,
        ("300x250", "300x600"),
    ),
    Unit(
        "au-1003",
        "acme-news/mobile/article_top",
        G,
        "acme-news",
        "display",
        {"mobile": 1.0},
        2_400_000,
        0.80,
        ("320x50", "300x250"),
    ),
    Unit(
        "au-1004",
        "acme-news/mobile/article_mid",
        G,
        "acme-news",
        "display",
        {"mobile": 1.0},
        2_000_000,
        0.74,
        ("300x250",),
    ),
    Unit(
        "au-2001",
        "fabrikam-living/desktop/mpu",
        G,
        "fabrikam-living",
        "display",
        {"desktop": 0.85, "tablet": 0.15},
        500_000,
        0.72,
        ("300x250", "728x90"),
    ),
    Unit(
        "au-2002",
        "fabrikam-living/mobile/inline",
        G,
        "fabrikam-living",
        "display",
        {"mobile": 1.0},
        800_000,
        0.70,
        ("300x250", "320x50"),
    ),
    Unit(
        "au-3001",
        "northwind-video/video/preroll",
        G,
        "northwind-video",
        "video",
        {"desktop": 0.55, "mobile": 0.45},
        420_000,
        0.52,
        ("640x480v",),
    ),
    Unit(
        "au-3002",
        "northwind-video/video/midroll",
        G,
        "northwind-video",
        "video",
        {"desktop": 0.6, "mobile": 0.4},
        260_000,
        0.45,
        ("640x480v",),
    ),
    Unit(
        "st-501",
        "Northwind – Web Preroll",
        S,
        "northwind-video",
        "video",
        {"desktop": 0.5, "mobile": 0.5},
        300_000,
        0.48,
        ("640x480v",),
    ),
    Unit(
        "st-601",
        "Contoso – CTV Preroll",
        S,
        "contoso-tv",
        "ctv",
        {"ctv": 1.0},
        2 * 160_000,
        0.85,
        ("1920x1080v",),
        pod_seconds=30,
        slots=2,
        ad_seconds=15,
    ),
    Unit(
        "st-602",
        "Contoso – CTV Midroll",
        S,
        "contoso-tv",
        "ctv",
        {"ctv": 1.0},
        4 * 210_000,
        0.55,
        ("1920x1080v",),
        pod_seconds=120,
        slots=4,
        ad_seconds=30,
    ),
    Unit(
        "st-701",
        "Litware FAST – Midroll",
        S,
        "litware-fast",
        "ctv",
        {"ctv": 1.0},
        4 * 140_000,
        0.70,
        ("1920x1080v",),
        pod_seconds=120,
        slots=4,
        ad_seconds=30,
    ),
]
UNIT_BY_ID = {u.id: u for u in UNITS}

# Active View: share of impressions measured, and share of measured that were viewable.
# CTV is not measured by Active View.
MEASURABILITY = {"display": 0.93, "video": 0.88, "ctv": 0.0}
VIEWABILITY = {"display": 0.66, "video": 0.74, "ctv": 0.0}
VIEWABILITY_BY_UNIT = {
    "au-1001": 0.72,
    "au-1002": 0.70,
    "au-1004": 0.38,  # planted: below-the-fold mid-article slot
    "au-2002": 0.58,
}

# How readily each size fills, relative to 300x250. Requests split evenly over a unit's sizes;
# impressions split by request share x this weight, so weak sizes show more unfilled.
SIZE_FILL_WEIGHT = {
    "300x250": 1.0,
    "300x600": 1.05,
    "728x90": 0.9,
    "970x250": 0.8,
    "320x50": 0.5,  # planted: mobile banner demand is thin
    "640x480v": 1.0,
    "1920x1080v": 1.0,
}


def unit_viewability(unit_id: str) -> float:
    u = UNIT_BY_ID[unit_id]
    return VIEWABILITY_BY_UNIT.get(unit_id, VIEWABILITY[u.fmt])


def size_split(unit_id: str, demand_id: str | None = None) -> list[tuple[str, float, float]]:
    """(size, request share, impression share) for a unit, optionally limited to a line's sizes."""
    u = UNIT_BY_ID[unit_id]
    sizes = list(u.sizes) or ["(unknown)"]
    req = 1 / len(sizes)
    allowed = sizes
    if demand_id:
        wanted = DEMAND_BY_ID[demand_id].attrs.get("sizes")
        if wanted:
            allowed = [z for z in sizes if z in wanted] or sizes
    weights = {z: SIZE_FILL_WEIGHT.get(z, 1.0) if z in allowed else 0.0 for z in sizes}
    total = sum(weights.values())
    return [(z, req, weights[z] / total) for z in sizes]


@dataclass(frozen=True)
class Demand:
    id: str
    name: str
    platform: Platform
    partner: str
    kind: str  # programmatic / direct / house
    units: tuple[str, ...]
    ecpm: float  # base eCPM (programmatic) or booked CPM (direct)
    weight: float = 1.0  # share of remaining capacity among programmatic demand
    bid_rate: float = 0.0
    error_rate: float = 0.0
    timeout_rate: float = 0.0
    countries: tuple[str, ...] = ()  # empty → all
    order: str = ""
    advertiser: str = ""
    # direct only
    goal: int = 0
    start: int = -DAYS  # offsets from end_date
    end: int = 30
    pacing: float = 1.0
    attrs: dict[str, Any] = field(default_factory=dict, hash=False, compare=False)
    channel: str = ""  # GAM demand channel; derived from kind when empty

    @property
    def demand_channel(self) -> str:
        if self.channel:
            return self.channel
        if self.platform == Platform.GAM:
            return {"direct": "Ad server", "house": "House"}.get(self.kind, "Ad Exchange")
        return {"direct": "Direct", "house": "House"}.get(self.kind, "Programmatic")


SS_MACROS = (
    "w={{WIDTH}}&h={{HEIGHT}}&cb={{CACHEBUSTER}}&app_bundle={{APP_BUNDLE}}"
    "&ifa={{DEVICE_ID}}&ip={{IP}}&ua={{USER_AGENT}}"
)
# SpringServe supply tag floors. Planted: st-701's floor is above dt-8005's rate (9.00).
SS_FLOORS = {"st-501": 4.0, "st-601": 8.0, "st-602": 8.0, "st-701": 10.0}

DISPLAY_GAM = ("au-1001", "au-1002", "au-1003", "au-1004", "au-2001", "au-2002")
VIDEO_GAM = ("au-3001", "au-3002")

DEMANDS: list[Demand] = [
    # ---- GAM programmatic
    Demand(
        "li-9001",
        "AdX Backfill — Display",
        G,
        "Google Ad Exchange",
        "programmatic",
        DISPLAY_GAM,
        2.60,
        weight=4.8,
        bid_rate=0.72,
        order="Programmatic — AdX",
        advertiser="Google Ad Exchange",
        attrs={"line_item_type": "AD_EXCHANGE", "priority": 12},
        channel="Ad Exchange",
    ),
    Demand(
        "li-9002",
        "AdX Backfill — Video",
        G,
        "Google Ad Exchange",
        "programmatic",
        VIDEO_GAM,
        9.50,
        weight=2.0,
        bid_rate=0.55,
        error_rate=0.02,
        timeout_rate=0.015,
        order="Programmatic — AdX",
        advertiser="Google Ad Exchange",
        attrs={"line_item_type": "AD_EXCHANGE", "priority": 12},
        channel="Ad Exchange",
    ),
    Demand(
        "li-9101",
        "Prebid — Bluefin Exchange",
        G,
        "Bluefin Exchange",
        "programmatic",
        DISPLAY_GAM,
        2.10,
        weight=1.6,
        bid_rate=0.48,
        order="Header Bidding",
        advertiser="Bluefin Exchange",
        attrs={"line_item_type": "PRICE_PRIORITY", "priority": 12},
        channel="Header bidding",
    ),
    Demand(
        "li-9102",
        "Prebid — Coho SSP",
        G,
        "Coho SSP",
        "programmatic",
        DISPLAY_GAM,
        1.80,
        weight=1.2,
        bid_rate=0.41,
        order="Header Bidding",
        advertiser="Coho SSP",
        attrs={"line_item_type": "PRICE_PRIORITY", "priority": 12},
        channel="Header bidding",
    ),
    Demand(
        "li-9103",
        "Prebid — Lamna Bidder",
        G,
        "Lamna Bidder",
        "programmatic",
        DISPLAY_GAM,
        1.40,
        weight=0.8,
        bid_rate=0.36,
        order="Header Bidding",
        advertiser="Lamna Bidder",
        attrs={"line_item_type": "PRICE_PRIORITY", "priority": 12},
        channel="Header bidding",
    ),
    Demand(
        "li-9003",
        "AdSense Backfill — Display",
        G,
        "Google AdSense",
        "programmatic",
        DISPLAY_GAM,
        0.95,
        weight=0.5,
        order="Programmatic — AdSense",
        advertiser="Google AdSense",
        attrs={"line_item_type": "ADSENSE", "priority": 12},
        channel="AdSense",
    ),
    Demand(
        "yg-9201",
        "Open Bidding — Kestrel Exchange",
        G,
        "Kestrel Exchange",
        "programmatic",
        DISPLAY_GAM,
        2.30,
        weight=1.1,
        bid_rate=0.44,
        timeout_rate=0.02,
        attrs={"entity_type": "yield_group", "yield_partner": "Kestrel Exchange"},
        channel="Open Bidding",
    ),
    Demand(
        "yg-9202",
        "Open Bidding — Osprey Ads",
        G,
        "Osprey Ads",
        "programmatic",
        DISPLAY_GAM,
        1.20,
        weight=0.35,
        bid_rate=0.22,
        timeout_rate=0.09,
        attrs={"entity_type": "yield_group", "yield_partner": "Osprey Ads"},
        channel="Open Bidding",
    ),
    Demand(
        "li-9301",
        "PD — Margie's Travel — Desktop Display",
        G,
        "Google Ad Exchange",
        "programmatic",
        ("au-1001", "au-1002"),
        11.0,
        weight=0.35,
        bid_rate=0.3,
        countries=("US",),
        order="Programmatic Deals",
        advertiser="Margie's Travel",
        attrs={"line_item_type": "PREFERRED_DEAL", "priority": 12, "deal_id": "pd-10001"},
        channel="Preferred Deals",
    ),
    Demand(
        "li-9901",
        "House — Acme Subscriptions Promo",
        G,
        "House",
        "house",
        ("au-1001", "au-1002", "au-1003", "au-1004"),
        0.0,
        weight=0.15,
        order="House Ads",
        advertiser="Acme Media (house)",
        attrs={"line_item_type": "HOUSE", "priority": 16, "creatives": ["cr-7901"]},
        channel="House",
    ),
    # ---- GAM direct
    Demand(
        "li-5001",
        "Tailspin Toys – Q4 Holiday – Video",
        G,
        "Direct",
        "direct",
        VIDEO_GAM,
        16.0,
        countries=("US",),
        order="Tailspin Toys – Q4 Holiday",
        advertiser="Tailspin Toys",
        goal=2_000_000,
        start=-30,
        end=15,
        pacing=0.55,
        attrs={
            "line_item_type": "STANDARD",
            "priority": 8,
            "sizes": ["640x480v"],
            "frequency_cap": "1 per day",
            "delivery_rate_type": "EVENLY",
            "key_values": {"genre": ["kids"]},
            "creatives": ["cr-7001"],
        },
    ),
    Demand(
        "li-5002",
        "Tailspin Toys – Q4 Holiday – Display",
        G,
        "Direct",
        "direct",
        ("au-1001", "au-1002", "au-1003"),
        9.0,
        countries=("US", "CA"),
        order="Tailspin Toys – Q4 Holiday",
        advertiser="Tailspin Toys",
        goal=3_000_000,
        start=-30,
        end=15,
        pacing=1.0,
        attrs={
            "line_item_type": "STANDARD",
            "priority": 8,
            "sizes": ["300x250", "728x90", "320x50"],
            "frequency_cap": "3 per day",
            "creatives": ["cr-7002", "cr-7003", "cr-7004"],
        },
    ),
    Demand(
        "li-5101",
        "Woodgrove Bank – Always On – Display",
        G,
        "Direct",
        "direct",
        ("au-2001", "au-2002"),
        7.0,
        order="Woodgrove Bank – Always On",
        advertiser="Woodgrove Bank",
        goal=1_000_000,
        start=-5,
        end=25,
        pacing=0.0,
        attrs={
            "line_item_type": "STANDARD",
            "priority": 8,
            "sizes": ["300x250", "728x90"],
            "creatives": ["cr-7101"],
        },
    ),
    Demand(
        "li-5201",
        "Proseware – Homepage Sponsorship",
        G,
        "Direct",
        "direct",
        ("au-1001",),
        20.0,
        countries=("US",),
        order="Proseware – Homepage Sponsorship",
        advertiser="Proseware",
        goal=0,
        start=-60,
        end=5,
        pacing=1.0,
        attrs={
            "line_item_type": "SPONSORSHIP",
            "priority": 4,
            "goal_percent": 100,
            "sizes": ["728x90", "970x250"],
            "creatives": ["cr-7201", "cr-7202"],
        },
    ),
    Demand(
        "li-5301",
        "Wide World Importers – Fall Brand – Display",
        G,
        "Direct",
        "direct",
        ("au-1002", "au-1004", "au-2001", "au-2002"),
        6.0,
        order="Wide World Importers – Fall Brand",
        advertiser="Wide World Importers",
        goal=4_000_000,
        start=-40,
        end=10,
        pacing=1.02,
        attrs={
            "line_item_type": "STANDARD",
            "priority": 8,
            "sizes": ["300x250"],
            "creatives": ["cr-7301"],
        },
    ),
    Demand(
        "li-5401",
        "Margie's Travel – Winter Sale – Display",
        G,
        "Direct",
        "direct",
        ("au-1002", "au-2001"),
        8.5,
        countries=("US", "CA"),
        order="Margie's Travel – Winter Sale",
        advertiser="Margie's Travel",
        goal=1_200_000,
        start=-8,
        end=21,
        pacing=2.6,
        attrs={
            "line_item_type": "STANDARD",
            "priority": 8,
            "sizes": ["300x250", "300x600"],
            "delivery_rate_type": "AS_FAST_AS_POSSIBLE",
            "creatives": ["cr-7401", "cr-7402"],
        },
    ),
    Demand(
        "li-5501",
        "Alpine Ski House – Weekend Push – Display",
        G,
        "Direct",
        "direct",
        ("au-1001",),
        10.0,
        countries=("US",),
        order="Alpine Ski House – Winter",
        advertiser="Alpine Ski House",
        goal=800_000,
        start=-12,
        end=2,
        pacing=1.0,
        attrs={
            "line_item_type": "STANDARD",
            "priority": 8,
            "sizes": ["728x90", "970x250"],
            "delivery_rate_type": "EVENLY",
            "creatives": ["cr-7501", "cr-7502"],
        },
    ),
    Demand(
        "li-5601",
        "Trey Research – Clinical Awareness – Display",
        G,
        "Direct",
        "direct",
        ("au-1002", "au-2001"),
        12.0,
        countries=("US",),
        order="Trey Research – Awareness",
        advertiser="Trey Research",
        goal=400_000,
        start=-2,
        end=27,
        pacing=0.0,
        attrs={
            "line_item_type": "STANDARD",
            "priority": 8,
            "sizes": ["300x250", "728x90"],
            "delivery_rate_type": "EVENLY",
            "creatives": ["cr-7601", "cr-7602"],
        },
    ),
    # ---- SpringServe
    Demand(
        "dt-8001",
        "Fabrikam CTV – PMP",
        S,
        "Fabrikam CTV",
        "programmatic",
        ("st-601", "st-602"),
        24.0,
        weight=2.2,
        bid_rate=0.6,
        error_rate=0.03,
        timeout_rate=0.02,
        attrs={
            "tier": 1,
            "priority": 1,
            "timeout_ms": 1500,
            "vast_endpoint_url": "https://ads.fabrikam-ctv.example/vast?v=3",
        },
    ),
    Demand(
        "dt-8002",
        "Bluefin Exchange – CTV",
        S,
        "Bluefin Exchange",
        "programmatic",
        ("st-601", "st-602", "st-701"),
        17.0,
        weight=2.0,
        bid_rate=0.52,
        error_rate=0.04,
        timeout_rate=0.03,
        attrs={
            "tier": 2,
            "priority": 1,
            "timeout_ms": 1200,
            "vast_endpoint_url": "https://rtb.bluefin-exchange.example/vast?" + SS_MACROS,
        },
    ),
    Demand(
        "dt-8003",
        "Coho SSP – Video",
        S,
        "Coho SSP",
        "programmatic",
        ("st-501", "st-601", "st-602", "st-701"),
        11.0,
        weight=1.6,
        bid_rate=0.45,
        error_rate=0.05,
        timeout_rate=0.03,
        attrs={
            "tier": 2,
            "priority": 2,
            "timeout_ms": 1200,
            # Planted: the endpoint is plain http.
            "vast_endpoint_url": "http://ads.coho-ssp.example/vast?" + SS_MACROS,
        },
    ),
    Demand(
        "dt-8004",
        "Adatum Video – Direct",
        S,
        "Adatum Video",
        "direct",
        ("st-501", "st-601"),
        28.0,
        error_rate=0.02,
        timeout_rate=0.01,
        advertiser="Adatum Video",
        order="Adatum Video – Holiday CTV",
        goal=600_000,
        start=-20,
        end=10,
        pacing=0.6,
        attrs={
            "tier": 3,
            "priority": 1,
            "timeout_ms": 1000,
            "campaign_id": "cmp-301",
            "vast_endpoint_url": "https://serve.adatum-video.example/vast?" + SS_MACROS,
        },
    ),
    Demand(
        "dt-8005",
        "Fourth Coffee DSP – Open",
        S,
        "Fourth Coffee DSP",
        "programmatic",
        ("st-501", "st-601", "st-602", "st-701"),
        9.0,
        weight=1.0,
        bid_rate=0.3,
        error_rate=0.07,
        timeout_rate=0.12,
        attrs={
            "tier": 3,
            "priority": 2,
            "timeout_ms": 2500,
            # Planted: no cache-buster and no app or device macros.
            "vast_endpoint_url": "https://bid.fourthcoffee-dsp.example/vast?w={{WIDTH}}&h={{HEIGHT}}",
        },
    ),
    Demand(
        "dt-8006",
        "Litware House Ads",
        S,
        "House",
        "house",
        ("st-701",),
        0.0,
        weight=0.6,
        attrs={"tier": 4, "priority": 1, "timeout_ms": 800},
    ),
]
DEMAND_BY_ID = {d.id: d for d in DEMANDS}

BASE_ERROR_CODES = {"400": 0.15, "301": 0.20, "303": 0.25, "402": 0.20, "405": 0.20}
SPIKE_ERROR_CODES = {"402": 0.55, "303": 0.45}

# --------------------------------------------------------------------------- planted effects


@dataclass(frozen=True)
class Effect:
    """A planted change in behaviour from (start_day, start_hour) onwards."""

    key: str
    platform: Platform
    start: int  # offset from end_date (0 = end_date)
    start_hour: int
    mult: dict[str, float]
    site: str | None = None
    device: str | None = None
    partner: str | None = None
    demand: str | None = None
    fmt: str | None = None
    kinds: tuple[str, ...] = ("programmatic",)
    end: int | None = None

    def matches(self, f: DemandFact) -> bool:
        return (
            f.platform == self.platform
            and (self.site is None or f.site == self.site)
            and (self.device is None or f.device == self.device)
            and (self.partner is None or f.partner == self.partner)
            and (self.demand is None or f.demand == self.demand)
            and (self.fmt is None or f.fmt == self.fmt)
            and DEMAND_BY_ID[f.demand].kind in self.kinds
        )


EFFECTS: list[Effect] = [
    # S1: yesterday from 11:00, AdX fill on acme-news mobile collapses (targeting change 10:40).
    Effect(
        "adx_mobile_fill_drop",
        G,
        start=0,
        start_hour=11,
        site="acme-news",
        device="mobile",
        partner="Google Ad Exchange",
        mult={"impressions": 0.12, "revenue": 0.12 * 0.97, "wins": 0.12, "clicks": 0.12},
    ),
    # S3: floor raised on Northwind Video GAM video 10 days ago: eCPM up, fill and revenue down.
    Effect(
        "video_floor_raise",
        G,
        start=-10,
        start_hour=10,
        site="northwind-video",
        fmt="video",
        mult={"impressions": 0.60, "revenue": 0.75, "wins": 0.60, "bids": 0.70, "clicks": 0.6},
    ),
    # S6: Fabrikam Living has a display floor (pr-404) above where its demand clears, for the
    # whole window: programmatic fill is held down, eCPM is propped up.
    Effect(
        "fabrikam_upr_floor",
        G,
        start=-DAYS,
        start_hour=0,
        site="fabrikam-living",
        fmt="display",
        mult={"impressions": 0.72, "revenue": 0.86, "wins": 0.72, "clicks": 0.72, "bids": 0.8},
    ),
    # S2: Fabrikam CTV endpoint change 3 days ago at 18:00: VAST errors spike, fill drops.
    Effect(
        "fabrikam_vast_errors",
        S,
        start=-3,
        start_hour=18,
        demand="dt-8001",
        mult={"errors": 12.5, "impressions": 0.6, "revenue": 0.6, "wins": 0.6, "clicks": 0.6},
    ),
]

# Planted trafficking mistakes on creatives (for trafficking QA).
CREATIVE_QA: dict[str, dict[str, Any]] = {
    "cr-7301": {"click_url": "http://advertiser.example/landing?utm_source=demo"},
    "cr-7502": {"trackers": ["https://tracker.example/imp?cb=12345"]},
}

PLANTED: dict[str, dict[str, Any]] = {
    "adx_mobile_fill_drop": {
        "day_offset": 0,
        "start_hour": 11,
        "platform": "gam",
        "site": "acme-news",
        "device": "mobile",
        "demand_partner": "Google Ad Exchange",
        "driver": "fill",
        "change": "li-9001 targeting excluded AMP pages at 10:40",
    },
    "video_floor_raise": {
        "day_offset": -10,
        "platform": "gam",
        "site": "northwind-video",
        "change": "pr-401 floor 6.00 → 9.00 USD",
    },
    "fabrikam_vast_errors": {
        "day_offset": -3,
        "start_hour": 18,
        "platform": "springserve",
        "demand": "dt-8001",
        "codes": ["402", "303"],
        "change": "dt-8001 vast_endpoint_url changed",
    },
    "underdelivery_gam": {"line_item": "li-5001", "cause": "narrow targeting + frequency cap"},
    "creative_size_mismatch": {"line_item": "li-5101", "cause": "creative 970x250 only"},
    "underdelivery_springserve": {"demand_tag": "dt-8004", "cause": "tier 3 behind timeouts"},
    "high_timeouts": {"demand_tag": "dt-8005", "timeout_rate": 0.12},
    "low_midroll_pod_fill": {"supply_tag": "st-602", "slot_fill": 0.55},
    # GAM G2 scenarios
    "overpacing_gam": {
        "line_item": "li-5401",
        "cause": "delivery_rate_type AS_FAST_AS_POSSIBLE; ~260% of even pace, goal early",
    },
    "underpacing_competition": {
        "line_item": "li-5501",
        "cause": "shares au-1001 with li-5201 sponsorship (priority 4); flight ends in 2 days",
    },
    "creative_not_approved": {
        "line_item": "li-5601",
        "creatives": {"cr-7601": "disapproved", "cr-7602": "pending_review"},
    },
    "low_viewability_unit": {"ad_unit": "au-1004", "viewability": 0.38},
    "weak_size_fill": {"size": "320x50", "relative_fill": 0.5},
    "upr_floor_above_clearing": {"pricing_rule": "pr-404", "site": "fabrikam-living"},
    "upr_overlap": {"ad_unit": "au-2002", "pricing_rules": ["pr-403", "pr-404"]},
    "weak_open_bidding_partner": {"demand": "yg-9202", "timeout_rate": 0.09},
    "ss_rate_under_floor": {"supply_tag": "st-701", "demand_tag": "dt-8005", "floor": 10.0},
    "ss_tag_qa": {
        "dt-8003": "VAST endpoint is not HTTPS",
        "dt-8005": "VAST endpoint has no cache-buster macro",
    },
    "creative_qa": {
        "cr-7301": "click URL is not HTTPS",
        "cr-7502": "impression tracker has a fixed cache-buster",
    },
}


# --------------------------------------------------------------------------- facts


@dataclass(slots=True)
class DemandFact:
    platform: Platform
    day: date
    site: str
    unit: str
    demand: str
    partner: str
    order: str
    advertiser: str
    country: str
    device: str
    fmt: str
    requests: float
    impressions: float
    revenue: float
    bids: float
    wins: float
    errors: float
    timeouts: float
    clicks: float
    measurable_impressions: float = 0
    viewable_impressions: float = 0


@dataclass(slots=True)
class SupplyFact:
    platform: Platform
    day: date
    site: str
    unit: str
    country: str
    device: str
    fmt: str
    requests: float
    impressions: float = 0
    revenue: float = 0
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


@dataclass(slots=True)
class ErrorFact:
    platform: Platform
    day: date
    site: str
    unit: str
    demand: str
    partner: str
    country: str
    device: str
    fmt: str
    code: str
    errors: float


def _weekday_factor(fmt: str, d: date) -> float:
    weekend = d.weekday() >= 5
    if fmt == "ctv":
        return 1.18 if weekend else 1.0
    return 0.84 if weekend else 1.0


def effect_hour_factor(effects: list[Effect], measure: str, offset: int, hour: int) -> float:
    f = 1.0
    for e in effects:
        if offset < e.start or (offset == e.start and hour < e.start_hour):
            continue
        if e.end is not None and offset > e.end:
            continue
        f *= e.mult.get(measure, 1.0)
    return f


def effect_day_factor(effects: list[Effect], measure: str, offset: int, fmt: str) -> float:
    w = HOUR_WEIGHTS[fmt]
    return sum(w[h] * effect_hour_factor(effects, measure, offset, h) for h in range(24))


MEASURES = ("requests", "impressions", "revenue", "bids", "wins", "errors", "timeouts", "clicks")
VIEW_MEASURES = ("measurable_impressions", "viewable_impressions")


class DemoWorld:
    """Builds and holds every fact, entity and change for one ``end_date``."""

    def __init__(self, end_date: date) -> None:
        self.end_date = end_date
        self.start_date = end_date - timedelta(days=DAYS - 1)
        self.demand_facts: list[DemandFact] = []
        self.supply_facts: list[SupplyFact] = []
        self.error_facts: list[ErrorFact] = []
        self._build_facts()
        self.entities: dict[Platform, list[Entity]] = {G: [], S: []}
        self._build_entities()
        self.changes: list[ChangeEvent] = []
        self._build_changes()

    # ----------------------------------------------------------------- helpers
    def offset(self, d: date) -> int:
        return (d - self.end_date).days

    def day(self, offset: int) -> date:
        return self.end_date + timedelta(days=offset)

    def at(self, offset: int, hh: int, mm: int = 0) -> datetime:
        return datetime.combine(self.day(offset), time(hh, mm), tzinfo=TZ)

    def effects_for(self, f: DemandFact) -> list[Effect]:
        return [e for e in EFFECTS if e.matches(f)]

    # ----------------------------------------------------------------- facts
    def _supply_requests(self) -> dict[tuple[str, date, str, str], float]:
        out: dict[tuple[str, date, str, str], float] = {}
        for i in range(DAYS):
            d = self.start_date + timedelta(days=i)
            trend = 0.93 + 0.14 * i / (DAYS - 1)
            for u in UNITS:
                wk = _weekday_factor(u.fmt, d)
                for c, (cshare, _) in COUNTRIES.items():
                    for dev, dshare in u.devices.items():
                        r = u.base_requests * cshare * dshare * wk * trend
                        out[(u.id, d, c, dev)] = r * _noise("req", u.id, d, c, dev)
        return out

    def _direct_daily(self, dm: Demand, d: date) -> float:
        off = self.offset(d)
        if off < dm.start or off > dm.end or off > 0:
            return 0.0
        if dm.goal:
            flight = dm.end - dm.start + 1
            return dm.goal / flight * dm.pacing * _noise("dir", dm.id, d, spread=0.08)
        return -1.0  # sponsorship: share-based

    def _build_facts(self) -> None:
        reqs = self._supply_requests()
        # Denominators for spreading each direct line's daily target over eligible traffic.
        elig: dict[tuple[str, date], float] = defaultdict(float)
        for (uid, d, c, _dev), r in reqs.items():
            for dm in DEMANDS:
                if (
                    dm.kind == "direct"
                    and uid in dm.units
                    and (not dm.countries or c in dm.countries)
                ):
                    elig[(dm.id, d)] += r

        supply: dict[tuple[str, date, str, str], SupplyFact] = {}
        for (uid, d, c, dev), r in reqs.items():
            u = UNIT_BY_ID[uid]
            off = self.offset(d)
            trend_ecpm = 0.94 + 0.12 * (off + DAYS - 1) / (DAYS - 1)
            sf = SupplyFact(u.platform, d, u.site, uid, c, dev, u.fmt, requests=r)
            if u.pod_seconds:
                pods = r / u.slots
                sf.pod_time_requested = pods * u.pod_seconds
                sf.pod_slots_requested = r
            supply[(uid, d, c, dev)] = sf
            capacity = r * u.fill
            facts: list[DemandFact] = []

            # Direct demand first (higher priority).
            for dm in DEMANDS:
                if dm.kind != "direct" or uid not in dm.units:
                    continue
                if dm.countries and c not in dm.countries:
                    continue
                daily = self._direct_daily(dm, d)
                if daily == 0.0 and not (dm.start <= off <= min(dm.end, 0)):
                    continue
                if daily < 0:  # sponsorship takes its share of eligible traffic
                    imps = r * 0.92
                else:
                    imps = daily * r / elig[(dm.id, d)] if elig[(dm.id, d)] else 0.0
                imps = min(imps, capacity * 0.95)
                capacity -= imps
                facts.append(self._fact(u, dm, d, c, dev, r, imps, dm.ecpm))

            # Programmatic and house demand share what is left.
            prog = [dm for dm in DEMANDS if dm.kind != "direct" and uid in dm.units]
            wsum = sum(dm.weight for dm in prog)
            country_mult = COUNTRIES[c][1]
            for dm in prog:
                imps = max(capacity, 0) * dm.weight / wsum * _noise("imp", dm.id, uid, d, c, dev)
                ecpm = dm.ecpm * country_mult * DEVICE_ECPM[dev] * trend_ecpm
                ecpm *= _noise("cpm", dm.id, uid, d, c, dev, spread=0.05)
                facts.append(self._fact(u, dm, d, c, dev, r, imps, ecpm))

            for f in facts:
                self._apply_effects(f)
                f.measurable_impressions = f.impressions * MEASURABILITY[u.fmt]
                f.viewable_impressions = f.measurable_impressions * unit_viewability(uid)
                self.demand_facts.append(f)
                for m in MEASURES[1:] + VIEW_MEASURES:
                    setattr(sf, m, getattr(sf, m) + getattr(f, m))
            if u.pod_seconds:
                sf.pod_slots_filled = sf.impressions
                sf.pod_time_filled = sf.impressions * u.ad_seconds
        self.supply_facts = list(supply.values())

    def _fact(
        self, u: Unit, dm: Demand, d: date, c: str, dev: str, r: float, imps: float, ecpm: float
    ) -> DemandFact:
        dreq = r * (0.95 if dm.kind != "direct" else 1.0)
        video = u.fmt in ("video", "ctv")
        return DemandFact(
            platform=u.platform,
            day=d,
            site=u.site,
            unit=u.id,
            demand=dm.id,
            partner=dm.partner,
            order=dm.order,
            advertiser=dm.advertiser or dm.partner,
            country=c,
            device=dev,
            fmt=u.fmt,
            requests=dreq,
            impressions=imps,
            revenue=imps * ecpm / 1000,
            bids=dreq * dm.bid_rate,
            wins=imps * 1.04 if dm.bid_rate else 0.0,
            errors=dreq * dm.error_rate if video else 0.0,
            timeouts=dreq * dm.timeout_rate,
            clicks=imps * (0.0012 if u.fmt == "display" else 0.004),
        )

    def _apply_effects(self, f: DemandFact) -> None:
        effects = self.effects_for(f)
        off = self.offset(f.day)
        base_errors = f.errors
        for m in MEASURES:
            factor = effect_day_factor(effects, m, off, f.fmt) if effects else 1.0
            if factor != 1.0:
                setattr(f, m, getattr(f, m) * factor)
        if f.errors:
            for code, share in BASE_ERROR_CODES.items():
                self._err(f, code, base_errors * share)
            extra = f.errors - base_errors
            if extra > 0:
                for code, share in SPIKE_ERROR_CODES.items():
                    self._err(f, code, extra * share)

    def _err(self, f: DemandFact, code: str, n: float) -> None:
        self.error_facts.append(
            ErrorFact(
                f.platform,
                f.day,
                f.site,
                f.unit,
                f.demand,
                f.partner,
                f.country,
                f.device,
                f.fmt,
                code,
                n,
            )
        )

    # ----------------------------------------------------------------- entities
    def delivered(self, demand_id: str) -> float:
        return sum(f.impressions for f in self.demand_facts if f.demand == demand_id)

    def _build_entities(self) -> None:
        for p in (G, S):
            for key, site in SITES.items():
                if p.value in site["platform"]:
                    self.entities[p].append(
                        Entity(
                            id=f"site-{key}",
                            platform=p,
                            type=EntityType.SITE,
                            name=site["name"],
                            attributes={"key": key, "domain": site["domain"]},
                        )
                    )
        for u in UNITS:
            et = EntityType.AD_UNIT if u.platform == G else EntityType.SUPPLY_TAG
            attrs: dict[str, Any] = {
                "site": u.site,
                "format": u.fmt,
                "devices": sorted(u.devices),
                "sizes": list(u.sizes),
            }
            if u.pod_seconds:
                attrs["pod"] = {"max_duration_s": u.pod_seconds, "max_slots": u.slots}
            if u.platform == S:
                prios = [
                    {
                        "demand_tag_id": dm.id,
                        "tier": dm.attrs["tier"],
                        "priority": dm.attrs["priority"],
                    }
                    for dm in DEMANDS
                    if dm.platform == S and u.id in dm.units
                ]
                attrs["demand_tag_priorities"] = sorted(
                    prios, key=lambda x: (x["tier"], x["priority"])
                )
                attrs["floor"] = {"amount": SS_FLOORS[u.id], "currency": "USD"}
            self.entities[u.platform].append(
                Entity(
                    id=u.id,
                    platform=u.platform,
                    type=et,
                    name=u.name,
                    parent_id=f"site-{u.site}",
                    attributes=attrs,
                )
            )

        partners: dict[Platform, set[str]] = {G: set(), S: set()}
        orders: dict[str, tuple[str, str]] = {}
        for dm in DEMANDS:
            partners[dm.platform].add(dm.partner)
            attrs = dict(dm.attrs)
            attrs.update(
                {
                    "demand_partner": dm.partner,
                    "kind": dm.kind,
                    "targeted_units": list(dm.units),
                    "countries": list(dm.countries) or ["ALL"],
                    "demand_channel": dm.demand_channel,
                    "rate": {"amount": dm.ecpm, "currency": "USD", "type": "CPM"},
                    "delivered_impressions": round(self.delivered(dm.id)),
                }
            )
            if dm.kind == "direct":
                attrs.update(
                    {
                        "start": self.at(dm.start, 0).isoformat(),
                        "end": self.at(dm.end, 23, 59).isoformat(),
                        "goal_impressions": dm.goal or None,
                    }
                )
            et = EntityType.LINE_ITEM if dm.platform == G else EntityType.DEMAND_TAG
            if attrs.pop("entity_type", None) == "yield_group":
                et = EntityType.YIELD_GROUP
            parent = None
            if dm.order:
                parent = "ord-" + str(zlib.crc32(dm.order.encode()) % 100000)
                orders[parent] = (dm.order, dm.advertiser or dm.partner)
            self.entities[dm.platform].append(
                Entity(
                    id=dm.id,
                    platform=dm.platform,
                    type=et,
                    name=dm.name,
                    parent_id=parent,
                    attributes=attrs,
                )
            )
        for oid, (oname, adv) in sorted(orders.items()):
            plat = next(dm.platform for dm in DEMANDS if dm.order == oname)
            et = EntityType.ORDER if plat == G else EntityType.CAMPAIGN
            self.entities[plat].append(
                Entity(id=oid, platform=plat, type=et, name=oname, attributes={"advertiser": adv})
            )
        for p, names in partners.items():
            for n in sorted(names):
                self.entities[p].append(
                    Entity(
                        id="dp-" + n.lower().replace(" ", "-"),
                        platform=p,
                        type=EntityType.DEMAND_PARTNER,
                        name=n,
                    )
                )

        creatives = [
            ("cr-7001", "Tailspin – Holiday 15s", "640x480v", "approved"),
            ("cr-7002", "Tailspin – 300x250", "300x250", "approved"),
            ("cr-7003", "Tailspin – 728x90", "728x90", "approved"),
            ("cr-7004", "Tailspin – 320x50", "320x50", "approved"),
            ("cr-7101", "Woodgrove – 970x250", "970x250", "approved"),
            ("cr-7201", "Proseware – 728x90", "728x90", "approved"),
            ("cr-7202", "Proseware – 970x250", "970x250", "approved"),
            ("cr-7301", "Wide World – 300x250", "300x250", "approved"),
            ("cr-7401", "Margie's Travel – 300x250", "300x250", "approved"),
            ("cr-7402", "Margie's Travel – 300x600", "300x600", "approved"),
            ("cr-7501", "Alpine Ski House – 728x90", "728x90", "approved"),
            ("cr-7502", "Alpine Ski House – 970x250", "970x250", "approved"),
            ("cr-7601", "Trey Research – 300x250", "300x250", "disapproved"),
            ("cr-7602", "Trey Research – 728x90", "728x90", "pending_review"),
            ("cr-7901", "Acme Subscriptions – House 300x250", "300x250", "approved"),
        ]
        policy = {
            "cr-7601": "Healthcare and medicines: unapproved claim in ad text",
            "cr-7602": "Awaiting Google review",
        }
        for cid, name, size, status in creatives:
            self.entities[G].append(
                Entity(
                    id=cid,
                    platform=G,
                    type=EntityType.CREATIVE,
                    name=name,
                    status=status,
                    attributes={
                        "size": size,
                        "approval_status": status,
                        "policy_note": policy.get(cid),
                        "click_url": CREATIVE_QA.get(cid, {}).get(
                            "click_url", "https://advertiser.example/landing?utm_source=demo"
                        ),
                        "trackers": CREATIVE_QA.get(cid, {}).get(
                            "trackers", ["https://tracker.example/imp?cb=%%CACHEBUSTER%%"]
                        ),
                    },
                )
            )
        upr = [
            ("pr-401", "Northwind Video – Video Floor", list(VIDEO_GAM), 9.0, ["all"]),
            (
                "pr-402",
                "Acme News – Desktop Display",
                ["au-1001", "au-1002"],
                1.80,
                ["Ad Exchange", "Open Bidding", "Header bidding"],
            ),
            (
                "pr-403",
                "Network – Mobile Display",
                ["au-1003", "au-1004", "au-2002"],
                0.80,
                ["all"],
            ),
            ("pr-404", "Fabrikam Living – Display", ["au-2001", "au-2002"], 3.50, ["all"]),
        ]
        for i, (rid, name, units, floor, channels) in enumerate(upr, start=1):
            self.entities[G].append(
                Entity(
                    id=rid,
                    platform=G,
                    type=EntityType.PRICING_RULE,
                    name=name,
                    attributes={
                        "targeted_units": units,
                        "floor": {"amount": floor, "currency": "USD"},
                        "pricing_type": "FLOOR",
                        "applies_to_channels": channels,
                        "priority": i,
                    },
                )
            )
        self.entities[S].append(
            Entity(
                id="sr-901",
                platform=S,
                type=EntityType.SUPPLY_ROUTER,
                name="Contoso – CTV Router",
                attributes={"supply_tags": ["st-601", "st-602"]},
            )
        )
        for p in (G, S):
            self.entities[p].sort(key=lambda e: (e.type.value, e.id))

    # ----------------------------------------------------------------- change history
    def _build_changes(self) -> None:
        def ev(
            p: Platform,
            at: datetime,
            et: EntityType,
            eid: str,
            name: str,
            user: str,
            action: str,
            fld: str | None = None,
            old: str | None = None,
            new: str | None = None,
        ) -> None:
            self.changes.append(
                ChangeEvent(
                    at=at,
                    platform=p,
                    account_id=GAM_ACCOUNT if p == G else SS_ACCOUNT,
                    entity_type=et,
                    entity_id=eid,
                    entity_name=name,
                    user=user,
                    action=action,
                    field=fld,
                    old_value=old,
                    new_value=new,
                )
            )

        li, dt = EntityType.LINE_ITEM, EntityType.DEMAND_TAG
        ops, yld = "trafficker@acme-publishing.example", "yield.ops@acme-publishing.example"
        ev(
            G,
            self.at(0, 10, 40),
            li,
            "li-9001",
            "AdX Backfill — Display",
            yld,
            "update",
            "targeting.custom",
            "",
            "NOT page_template = 'amp'",
        )
        ev(
            G,
            self.at(0, 9, 5),
            EntityType.CREATIVE,
            "cr-7202",
            "Proseware – 970x250",
            ops,
            "update",
            "click_url",
            "https://advertiser.example/a",
            "https://advertiser.example/b",
        )
        ev(
            G,
            self.at(-1, 16, 20),
            li,
            "li-5002",
            "Tailspin Toys – Q4 Holiday – Display",
            ops,
            "update",
            "frequency_cap",
            "2 per day",
            "3 per day",
        )
        ev(
            G,
            self.at(-10, 9, 15),
            EntityType.PRICING_RULE,
            "pr-401",
            "Northwind Video – Video Floor",
            yld,
            "update",
            "floor",
            "6.00 USD",
            "9.00 USD",
        )
        ev(
            G,
            self.at(-5, 10, 0),
            li,
            "li-5101",
            "Woodgrove Bank – Always On – Display",
            ops,
            "create",
        )
        ev(
            G,
            self.at(-5, 10, 20),
            EntityType.CREATIVE,
            "cr-7101",
            "Woodgrove – 970x250",
            ops,
            "create",
        )
        ev(
            G,
            self.at(-30, 11, 0),
            li,
            "li-5001",
            "Tailspin Toys – Q4 Holiday – Video",
            ops,
            "create",
        )
        ev(
            G,
            self.at(-30, 11, 5),
            li,
            "li-5002",
            "Tailspin Toys – Q4 Holiday – Display",
            ops,
            "create",
        )
        ev(
            G,
            self.at(-22, 15, 0),
            li,
            "li-5301",
            "Wide World Importers – Fall Brand – Display",
            ops,
            "update",
            "end",
            self.day(5).isoformat(),
            self.day(10).isoformat(),
        )
        ev(G, self.at(-45, 10, 30), li, "li-9103", "Prebid — Lamna Bidder", yld, "create")
        ev(
            G,
            self.at(-8, 9, 30),
            li,
            "li-5401",
            "Margie's Travel – Winter Sale – Display",
            ops,
            "create",
            "delivery_rate_type",
            None,
            "AS_FAST_AS_POSSIBLE",
        )
        ev(
            G,
            self.at(-12, 14, 0),
            li,
            "li-5501",
            "Alpine Ski House – Weekend Push – Display",
            ops,
            "create",
        )
        ev(
            G,
            self.at(-2, 9, 0),
            li,
            "li-5601",
            "Trey Research – Clinical Awareness – Display",
            ops,
            "create",
        )
        ev(
            G,
            self.at(-2, 13, 10),
            EntityType.CREATIVE,
            "cr-7601",
            "Trey Research – 300x250",
            "policy-review@ads.example",
            "update",
            "approval_status",
            "pending_review",
            "disapproved",
        )
        ev(
            G,
            self.at(-120, 11, 0),
            EntityType.PRICING_RULE,
            "pr-404",
            "Fabrikam Living – Display",
            yld,
            "create",
            "floor",
            None,
            "3.50 USD",
        )
        ss_ops = "partner.ops@contoso-streaming.example"
        ev(
            S,
            self.at(-3, 18, 0),
            dt,
            "dt-8001",
            "Fabrikam CTV – PMP",
            ss_ops,
            "update",
            "vast_endpoint_url",
            "https://ads.fabrikam-ctv.example/vast?v=3",
            "https://ads.fabrikam-ctv.example/vast?v=4&wrapper=2",
        )
        ev(S, self.at(-20, 12, 0), dt, "dt-8004", "Adatum Video – Direct", ss_ops, "create")
        ev(
            S,
            self.at(-14, 14, 30),
            EntityType.SUPPLY_TAG,
            "st-602",
            "Contoso – CTV Midroll",
            ss_ops,
            "update",
            "pod.max_slots",
            "3",
            "4",
        )
        ev(
            S,
            self.at(-2, 11, 0),
            dt,
            "dt-8005",
            "Fourth Coffee DSP – Open",
            ss_ops,
            "update",
            "timeout_ms",
            "2000",
            "2500",
        )
        ev(S, self.at(-60, 9, 0), dt, "dt-8002", "Bluefin Exchange – CTV", ss_ops, "create")
        self.changes.sort(key=lambda c: c.at)

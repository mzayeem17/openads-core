"""Everything a tool needs at call time: connectors, guard, cache, clock."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from openads_core.cache import ReportCache
from openads_core.config import Settings
from openads_core.connectors.base import Connector, ConnectorError
from openads_core.guard import WriteGuard, load_secret
from openads_core.model import Platform
from openads_core.product import Product


@dataclass
class Runtime:
    connectors: list[Connector]
    guard: WriteGuard
    cache: ReportCache = field(default_factory=ReportCache)
    today_override: date | None = None
    home: Path | None = None  # OPENADS_HOME: alert state lives here (None = keep in memory)

    def select(self, platform: str = "all") -> list[Connector]:
        p = (platform or "all").lower()
        if p == "all":
            return list(self.connectors)
        out = [c for c in self.connectors if c.platform.value == p]
        if not out:
            have = sorted({c.platform.value for c in self.connectors})
            raise ConnectorError(f"no {p!r} connector loaded (available: {have})")
        return out

    def one(self, platform: str) -> Connector:
        return self.select(platform)[0]

    def find_entity_owner(self, entity_id: str) -> Connector:
        for c in self.connectors:
            if c.entity(entity_id) is not None:
                return c
        raise ConnectorError(f"no entity with id {entity_id!r} in any connected account")

    def today(self, platform: Platform | None = None) -> date:
        """'Today' in the account's time zone (pinned in demo mode for reproducible output)."""
        if self.today_override:
            return self.today_override
        tz = self.connectors[0].timezone if self.connectors else "UTC"
        if platform:
            tz = next((c.timezone for c in self.connectors if c.platform == platform), tz)
        return datetime.now(ZoneInfo(tz)).date()

    def yesterday(self) -> date:
        return self.today() - timedelta(days=1)


def build_connectors(
    product: Product, settings: Settings, cache: ReportCache | None = None
) -> list[Connector]:
    factory = product.connectors.get(settings.mode)
    if factory is None:
        raise ConnectorError(
            f"unknown mode {settings.mode!r} for {product.title}; set {product.mode_env} to one "
            f"of: {', '.join(product.connectors)}"
        )
    return factory(settings, cache or ReportCache())


def build_runtime(product: Product, settings: Settings) -> Runtime:
    cache = ReportCache(settings.home / "cache.sqlite")
    connectors = build_connectors(product, settings, cache)
    guard = WriteGuard(
        enabled=settings.enable_writes,
        secret=load_secret(settings.home),
        audit_path=settings.home / "audit.jsonl",
        used_db=settings.home / "guard.sqlite",
    )
    today = None
    demo = [c for c in connectors if c.is_demo]
    if demo and len(demo) == len(connectors):
        end = getattr(demo[0], "end_date", None)
        today = end + timedelta(days=1) if end else None
    return Runtime(
        connectors=connectors, guard=guard, cache=cache, today_override=today, home=settings.home
    )

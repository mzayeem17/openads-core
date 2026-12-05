"""Everything a tool needs at call time: connectors, guard, cache, clock."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from openads.cache import ReportCache
from openads.config import Settings
from openads.connectors.base import Connector, ConnectorError
from openads.guard import WriteGuard, load_secret
from openads.model import Platform


@dataclass
class Runtime:
    connectors: list[Connector]
    guard: WriteGuard
    cache: ReportCache = field(default_factory=ReportCache)
    today_override: date | None = None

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


def build_connectors(settings: Settings, cache: ReportCache | None = None) -> list[Connector]:
    from openads.connectors.demo.connector import DemoConnector

    out: list[Connector] = []
    for name in settings.connectors:
        if name == "demo":
            out.append(DemoConnector(Platform.GAM, settings.demo_end_date))
            out.append(DemoConnector(Platform.SPRINGSERVE, settings.demo_end_date))
        elif name == "springserve":
            from openads.connectors.springserve.connector import (
                DEFAULT_BASE_URL,
                SpringServeConnector,
            )

            out.append(
                SpringServeConnector(
                    email=os.environ.get("SPRINGSERVE_EMAIL", ""),
                    password=os.environ.get("SPRINGSERVE_PASSWORD", ""),
                    base_url=os.environ.get("SPRINGSERVE_BASE_URL") or DEFAULT_BASE_URL,
                    account_name=os.environ.get("SPRINGSERVE_ACCOUNT_NAME") or "SpringServe",
                    timezone=os.environ.get("SPRINGSERVE_TIMEZONE") or "America/New_York",
                    cache=cache,
                )
            )
        elif name == "gam":
            raise ConnectorError(
                "The live GAM connector is not built yet. "
                "Use OPENADS_CONNECTORS=demo or springserve."
            )
        else:
            raise ConnectorError(f"unknown connector {name!r}; use demo, gam or springserve")
    return out


def build_runtime(settings: Settings) -> Runtime:
    cache = ReportCache(settings.home / "cache.sqlite")
    connectors = build_connectors(settings, cache)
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
    return Runtime(connectors=connectors, guard=guard, cache=cache, today_override=today)

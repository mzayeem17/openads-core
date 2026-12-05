"""The connector interface. Tools never call an ad server directly; they call this."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections import defaultdict
from collections.abc import Iterable
from datetime import date, datetime
from typing import Any

from openads_core.model import (
    ChangeEvent,
    Entity,
    EntityType,
    MetricRow,
    Platform,
    Report,
    ReportQuery,
    WriteAction,
    WriteDiff,
    sum_rows,
)


class ConnectorError(RuntimeError):
    """Raised when a platform call fails in a way the user should see."""


class UnsupportedError(ConnectorError):
    """The platform (or this connector) cannot do what was asked."""


class Connector(ABC):
    """One account on one ad platform."""

    platform: Platform
    account_id: str
    account_name: str
    currency: str = "USD"
    timezone: str = "UTC"
    is_demo: bool = False

    @abstractmethod
    def report(self, query: ReportQuery) -> Report:
        """Run a report and return unified rows grouped by ``query.dimensions``."""

    @abstractmethod
    def entities(
        self, entity_type: EntityType | None = None, search: str | None = None
    ) -> list[Entity]:
        """List entities, optionally of one type and matching a search string."""

    def entity(self, entity_id: str) -> Entity | None:
        for e in self.entities():
            if e.id == entity_id:
                return e
        return None

    @abstractmethod
    def changes(self, start: datetime, end: datetime) -> list[ChangeEvent]:
        """Change history between two instants (inclusive)."""

    def native_report(
        self,
        start: date,
        end: date,
        dimensions: list[str],
        metrics: list[str],
        filters: dict[str, list[str]] | None = None,
        interval: str = "day",
    ) -> dict[str, Any]:
        """A report in the platform's own dimension and metric names.

        Returns ``{"rows": [...], "timezone": str, "notes": [...], "cached": bool}``.
        """
        raise UnsupportedError(f"{self.platform} connector has no native report")

    def preview_write(self, action: WriteAction) -> WriteDiff:
        """Describe what ``action`` would change, without changing anything."""
        raise UnsupportedError(f"{self.platform} connector does not support {action.kind}")

    def apply_write(self, action: WriteAction) -> WriteDiff:
        """Apply ``action``. Only ``openads.guard.WriteGuard`` may call this."""
        raise UnsupportedError(f"{self.platform} connector does not support {action.kind}")

    def describe(self) -> dict[str, str | bool]:
        return {
            "platform": self.platform.value,
            "account_id": self.account_id,
            "account_name": self.account_name,
            "currency": self.currency,
            "timezone": self.timezone,
            "demo": self.is_demo,
        }


def group_rows(rows: Iterable[MetricRow], dimensions: list[str]) -> list[MetricRow]:
    """Aggregate fine-grained rows to the requested dimensions (sorted by key)."""
    buckets: dict[tuple[str, ...], list[MetricRow]] = defaultdict(list)
    for r in rows:
        key = tuple(r.dimensions.get(d, "") for d in dimensions)
        buckets[key].append(r)
    return [sum_rows(buckets[k], dict(zip(dimensions, k, strict=True))) for k in sorted(buckets)]

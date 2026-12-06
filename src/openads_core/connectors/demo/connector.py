"""Demo connectors: GAM and SpringServe views over the synthetic ``DemoWorld``."""

from __future__ import annotations

import copy
from collections import defaultdict
from collections.abc import Iterator
from datetime import date, datetime, timedelta
from functools import lru_cache
from typing import Any

from openads_core.cache import ReportCache
from openads_core.config import Settings
from openads_core.connectors.base import Connector, ConnectorError, UnsupportedError
from openads_core.connectors.demo.world import (
    DEMAND_BY_ID,
    GAM_ACCOUNT,
    HOUR_WEIGHTS,
    SS_ACCOUNT,
    TZ_NAME,
    UNIT_BY_ID,
    VIEW_MEASURES,
    DemandFact,
    DemoWorld,
    effect_hour_factor,
    size_split,
)
from openads_core.model import (
    ADDITIVE_MEASURES,
    DEMAND_DIMENSIONS,
    ChangeEvent,
    Dimension,
    Entity,
    EntityType,
    FieldChange,
    MetricRow,
    Money,
    Platform,
    Report,
    ReportQuery,
    WriteAction,
    WriteDiff,
)
from openads_core.product import ConnectorFactory

MAX_HOURLY_DAYS = 7
DEMAND_DIMS = DEMAND_DIMENSIONS
DELIVERY = (
    "impressions",
    "revenue",
    "bids",
    "wins",
    "errors",
    "timeouts",
    "clicks",
    *VIEW_MEASURES,
)
# Measures that follow requests (not impressions) when a row is split by ad size.
REQUEST_SIDE = frozenset(
    {"requests", "bids", "timeouts", "errors", "pod_time_requested", "pod_slots_requested"}
)


@lru_cache(maxsize=4)
def get_world(end_date: date) -> DemoWorld:
    return DemoWorld(end_date)


def default_end_date() -> date:
    """Yesterday in the demo network's time zone."""
    from zoneinfo import ZoneInfo

    return datetime.now(ZoneInfo(TZ_NAME)).date() - timedelta(days=1)


def _dim_value(dim: Dimension, f: Any) -> str:
    match dim:
        case Dimension.DATE:
            return str(f.day.isoformat())
        case Dimension.PLATFORM:
            return str(f.platform.value)
        case Dimension.SITE:
            return str(f.site)
        case Dimension.AD_UNIT:
            return UNIT_BY_ID[f.unit].name
        case Dimension.DEMAND:
            return DEMAND_BY_ID[f.demand].name
        case Dimension.DEMAND_PARTNER:
            return str(f.partner)
        case Dimension.ORDER:
            return str(f.order) or "(none)"
        case Dimension.ADVERTISER:
            return str(f.advertiser)
        case Dimension.COUNTRY:
            return str(f.country)
        case Dimension.DEVICE:
            return str(f.device)
        case Dimension.FORMAT:
            return str(f.fmt)
        case Dimension.VAST_ERROR_CODE:
            return str(f.code)
        case Dimension.DEMAND_CHANNEL:
            return DEMAND_BY_ID[f.demand].demand_channel
    raise ConnectorError(f"dimension {dim} not supported here")


def _filter_keys(dim: Dimension, f: Any) -> set[str]:
    """Values a filter on ``dim`` may match: display value plus the raw id."""
    vals = {_dim_value(dim, f).lower()}
    if dim == Dimension.AD_UNIT:
        vals.add(f.unit)
    elif dim == Dimension.DEMAND:
        vals.add(f.demand)
    return vals


class DemoConnector(Connector):
    is_demo = True
    timezone = TZ_NAME

    def __init__(self, platform: Platform, end_date: date | None = None) -> None:
        self.platform = platform
        self.end_date = end_date or default_end_date()
        self.world = get_world(self.end_date)
        if platform == Platform.GAM:
            self.account_id, self.account_name = GAM_ACCOUNT, "Acme Publishing Group (demo GAM)"
        else:
            self.account_id, self.account_name = (
                SS_ACCOUNT,
                "Northwind & Contoso Video (demo SpringServe)",
            )
        # Writes change only this connector's copy, never the shared world.
        self._entities = copy.deepcopy(self.world.entities[platform])
        self._changes: list[ChangeEvent] = []

    # ------------------------------------------------------------------ reads
    def entities(
        self, entity_type: EntityType | None = None, search: str | None = None
    ) -> list[Entity]:
        out = self._entities
        if entity_type:
            out = [e for e in out if e.type == entity_type]
        if search:
            s = search.lower()
            out = [e for e in out if s in e.name.lower() or s == e.id.lower()]
        return list(out)

    def changes(self, start: datetime, end: datetime) -> list[ChangeEvent]:
        return [
            c
            for c in [*self.world.changes, *self._changes]
            if c.platform == self.platform and start <= c.at <= end
        ]

    def report(self, query: ReportQuery) -> Report:
        dims = list(query.dimensions)
        used = set(dims) | set(query.filters)
        notes: list[str] = []
        if query.start_date > self.end_date:
            raise ConnectorError(
                f"no data after {self.end_date.isoformat()} (demo data ends there)"
            )
        start = max(query.start_date, self.world.start_date)
        end = min(query.end_date, self.end_date)
        if start != query.start_date or end != query.end_date:
            notes.append(
                f"demo data covers {self.world.start_date} to {self.end_date}; range clipped"
            )
        if Dimension.HOUR in dims and (end - start).days + 1 > MAX_HOURLY_DAYS:
            raise ConnectorError(f"hourly reports are limited to {MAX_HOURLY_DAYS} days")

        if Dimension.VAST_ERROR_CODE in used:
            facts: list[Any] = self.world.error_facts
            notes.append("VAST error breakdown: only the errors measure is populated")
        elif used & DEMAND_DIMS:
            facts = self.world.demand_facts
            notes.append("demand-level rows: requests are demand requests (calls that reached it)")
        else:
            facts = self.world.supply_facts

        filters = {d: {v.lower() for v in vals} for d, vals in query.filters.items()}
        size_filter = filters.pop(Dimension.AD_SIZE, None)
        selected = [
            f
            for f in facts
            if f.platform == self.platform
            and start <= f.day <= end
            and all(_filter_keys(d, f) & vals for d, vals in filters.items())
        ]

        sums: dict[tuple[str, ...], dict[str, float]] = defaultdict(lambda: defaultdict(float))
        by_size = Dimension.AD_SIZE in used
        size_pos = dims.index(Dimension.AD_SIZE) if Dimension.AD_SIZE in dims else -1
        plain: list[Dimension] = [d for d in dims if d != Dimension.AD_SIZE]
        if by_size:
            notes.append("ad size split is modelled from each unit's sizes and size fill rates")
        for f, key, measures in self._emit(selected, plain, facts is self.world.supply_facts):
            if not by_size:
                parts = [(key, measures)]
            else:
                parts = []
                demand = getattr(f, "demand", None)
                for size, req_share, imp_share in size_split(f.unit, demand):
                    if size_filter and size.lower() not in size_filter:
                        continue
                    k = key if size_pos < 0 else (*key[:size_pos], size, *key[size_pos:])
                    parts.append(
                        (
                            k,
                            {
                                m: v * (req_share if m in REQUEST_SIDE else imp_share)
                                for m, v in measures.items()
                            },
                        )
                    )
            for k, ms in parts:
                bucket = sums[k]
                for m, v in ms.items():
                    bucket[m] += v

        rows = []
        for key in sorted(sums):
            totals = sums[key]
            fields: dict[str, Any] = {
                k: totals.get(k, 0.0) for k in ADDITIVE_MEASURES if k != "revenue"
            }
            rows.append(
                MetricRow(
                    dimensions={d.value: v for d, v in zip(dims, key, strict=True)},
                    revenue=Money(amount=totals.get("revenue", 0.0), currency=self.currency),
                    **fields,
                )
            )
        return Report(
            platform=self.platform,
            account_id=self.account_id,
            query=query,
            rows=rows,
            currency=self.currency,
            timezone=self.timezone,
            notes=notes,
        )

    def _emit(
        self, facts: list[Any], dims: list[Dimension], supply: bool
    ) -> Iterator[tuple[Any, tuple[str, ...], dict[str, float]]]:
        hourly = Dimension.HOUR in dims
        plain = [d for d in dims if d != Dimension.HOUR]

        def key(f: Any, hour: int | None = None) -> tuple[str, ...]:
            return (
                tuple(f"{hour:02d}" if d == Dimension.HOUR else _dim_value(d, f) for d in dims)
                if hour is not None
                else tuple(_dim_value(d, f) for d in plain)
            )

        if not hourly:
            for f in facts:
                if hasattr(f, "code"):
                    yield f, key(f), {"errors": f.errors}
                else:
                    yield f, key(f), {m: getattr(f, m) for m in ADDITIVE_MEASURES if hasattr(f, m)}
            return

        # Hourly: split each day using the format's hour curve, honouring planted effects.
        if supply:
            for f in facts:  # supply-side request measures
                w = HOUR_WEIGHTS[f.fmt]
                for h in range(24):
                    yield (
                        f,
                        key(f, h),
                        {
                            "requests": f.requests * w[h],
                            "pod_time_requested": f.pod_time_requested * w[h],
                            "pod_slots_requested": f.pod_slots_requested * w[h],
                        },
                    )
            wanted = {(f.unit, f.day, f.country, f.device) for f in facts}
            demand = [
                d for d in self.world.demand_facts if (d.unit, d.day, d.country, d.device) in wanted
            ]
            for d in demand:
                unit = UNIT_BY_ID[d.unit]
                for h, vals in self._hour_split(d):
                    if unit.pod_seconds:
                        vals["pod_slots_filled"] = vals["impressions"]
                        vals["pod_time_filled"] = vals["impressions"] * unit.ad_seconds
                    yield d, key(d, h), vals
            return
        for f in facts:
            if hasattr(f, "code"):
                w = HOUR_WEIGHTS[f.fmt]
                for h in range(24):
                    yield f, key(f, h), {"errors": f.errors * w[h]}
            else:
                for h, vals in self._hour_split(f):
                    vals["requests"] = f.requests * HOUR_WEIGHTS[f.fmt][h]
                    yield f, key(f, h), vals

    def _hour_split(self, f: DemandFact) -> Iterator[tuple[int, dict[str, float]]]:
        effects = self.world.effects_for(f)
        off = self.world.offset(f.day)
        w = HOUR_WEIGHTS[f.fmt]
        shares: dict[str, list[float]] = {}
        for m in DELIVERY:
            src = "impressions" if m in VIEW_MEASURES else m
            raw = [w[h] * effect_hour_factor(effects, src, off, h) for h in range(24)]
            total = sum(raw)
            shares[m] = [r / total for r in raw]
        for h in range(24):
            yield h, {m: getattr(f, m) * shares[m][h] for m in DELIVERY}

    # ------------------------------------------------------------------ writes
    def _find(self, entity_id: str) -> Entity:
        for e in self._entities:
            if e.id == entity_id:
                return e
        raise ConnectorError(f"no entity {entity_id!r} on {self.platform.value}")

    def _preview_create(self, action: WriteAction) -> WriteDiff:
        try:
            new = [Entity.model_validate(x) for x in action.params.get("entities", [])]
        except ValueError as exc:
            raise ConnectorError(f"invalid entity in create: {exc}") from exc
        if not new:
            raise ConnectorError("create needs at least one entity")
        existing = {e.id for e in self._entities}
        ids = [e.id for e in new]
        dupes = sorted({i for i in ids if ids.count(i) > 1} | (set(ids) & existing))
        if dupes:
            raise ConnectorError(f"entities already exist or repeat: {dupes[:10]}")
        known = existing | set(ids)
        orphans = sorted({e.parent_id for e in new if e.parent_id and e.parent_id not in known})
        if orphans:
            raise ConnectorError(f"unknown parent entities: {orphans}")
        wrong = [e.id for e in new if e.platform != self.platform]
        if wrong:
            raise ConnectorError(f"entities for another platform: {wrong[:10]}")
        return WriteDiff(
            action=action,
            entity_name=str(action.params.get("label") or f"{len(new)} new entities"),
            changes=[
                FieldChange(
                    field=f"create {e.type.value} {e.id}",
                    before=None,
                    after={"name": e.name, "status": e.status, "parent_id": e.parent_id}
                    | e.attributes,
                )
                for e in new
            ],
            warnings=list(action.params.get("warnings") or []),
        )

    def _preview_update(self, action: WriteAction) -> WriteDiff:
        updates = action.params.get("updates") or []
        if not updates:
            raise ConnectorError("update needs at least one change")
        changes = []
        for u in updates:
            e = self._find(str(u["entity_id"]))
            field_name = str(u["field"])
            if field_name in ("status", "name"):
                before = getattr(e, field_name)
            elif field_name.startswith("attributes."):
                before = e.attributes.get(field_name.split(".", 1)[1])
            else:
                raise ConnectorError(f"cannot update field {field_name!r}")
            changes.append(
                FieldChange(field=f"{e.id}.{field_name}", before=before, after=u["value"])
            )
        unchanged = [c.field for c in changes if c.before == c.after]
        warnings = list(action.params.get("warnings") or [])
        if unchanged:
            warnings.append(f"{len(unchanged)} change(s) already in place: {unchanged[:5]}")
        return WriteDiff(
            action=action,
            entity_name=str(action.params.get("label") or f"{len(changes)} change(s)"),
            changes=changes,
            warnings=warnings,
        )

    def preview_write(self, action: WriteAction) -> WriteDiff:
        if action.kind == "create":
            return self._preview_create(action)
        if action.kind == "update":
            return self._preview_update(action)
        e = self._find(action.entity_id)
        if action.kind == "set_status":
            target = action.params.get("status")
            if target not in ("active", "paused"):
                raise ConnectorError("status must be 'active' or 'paused'")
            if e.type not in (EntityType.LINE_ITEM, EntityType.DEMAND_TAG):
                raise UnsupportedError(f"cannot pause or resume a {e.type.value}")
            warnings = [] if e.status != target else [f"already {target}; no change"]
            return WriteDiff(
                action=action,
                entity_name=e.name,
                changes=[FieldChange(field="status", before=e.status, after=target)],
                warnings=warnings,
            )
        if action.kind == "set_priorities":
            if e.type != EntityType.SUPPLY_TAG:
                raise UnsupportedError("demand tag priorities live on a supply tag")
            before = e.attributes.get("demand_tag_priorities", [])
            after = action.params.get("priorities", [])
            before_ids = {p["demand_tag_id"] for p in before}
            after_ids = {p["demand_tag_id"] for p in after}
            warnings = []
            dropped = before_ids - after_ids
            if dropped and not action.params.get("allow_removal"):
                raise ConnectorError(
                    "SpringServe replaces the whole priority list; these demand tags would be "
                    f"removed: {sorted(dropped)}. Include them, or pass allow_removal=true."
                )
            if dropped:
                warnings.append(f"removes demand tags {sorted(dropped)} from this supply tag")
            unknown = after_ids - {d.id for d in self._entities if d.type == EntityType.DEMAND_TAG}
            if unknown:
                raise ConnectorError(f"unknown demand tags: {sorted(unknown)}")
            return WriteDiff(
                action=action,
                entity_name=e.name,
                warnings=warnings,
                changes=[FieldChange(field="demand_tag_priorities", before=before, after=after)],
            )
        raise UnsupportedError(f"demo connector does not support {action.kind}")

    def _record(self, e: Entity, act: str, fld: str | None, old: Any, new: Any) -> None:
        from zoneinfo import ZoneInfo

        self._changes.append(
            ChangeEvent(
                at=datetime.now(ZoneInfo(self.timezone)),
                platform=self.platform,
                account_id=self.account_id,
                entity_type=e.type,
                entity_id=e.id,
                entity_name=e.name,
                user="openads (demo write)",
                action=act,
                field=fld,
                old_value=None if old is None else str(old),
                new_value=None if new is None else str(new),
            )
        )

    def apply_write(self, action: WriteAction) -> WriteDiff:
        diff = self.preview_write(action)
        if action.kind == "create":
            for x in action.params["entities"]:
                ent = Entity.model_validate(x)
                self._entities.append(ent)
                self._record(ent, "create", None, None, None)
            return diff
        if action.kind == "update":
            for u in action.params["updates"]:
                ent = self._find(str(u["entity_id"]))
                fld = str(u["field"])
                if fld in ("status", "name"):
                    old = getattr(ent, fld)
                    setattr(ent, fld, u["value"])
                else:
                    key = fld.split(".", 1)[1]
                    old = ent.attributes.get(key)
                    ent.attributes[key] = u["value"]
                self._record(ent, "update", fld.removeprefix("attributes."), old, u["value"])
            return diff
        e = self._find(action.entity_id)
        if action.kind == "set_status":
            e.status = action.params["status"]
        elif action.kind == "set_priorities":
            e.attributes["demand_tag_priorities"] = action.params["priorities"]
        return diff


def demo_connectors(*platforms: Platform) -> ConnectorFactory:
    """A connector factory for a product's ``demo`` mode."""

    def make(settings: Settings, cache: ReportCache) -> list[Connector]:
        return [DemoConnector(p, settings.demo_end_date) for p in platforms]

    return make

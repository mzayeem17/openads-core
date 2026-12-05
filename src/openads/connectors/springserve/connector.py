"""Live SpringServe connector (REST API v0, changelog v1). Read-only.

* Auth: ``POST /api/v0/auth`` → token (2 h); refreshed 5 minutes before expiry or on a 401.
* Limits: 240 requests/min per account, 10/min to reporting, 3/min for domain/app-bundle reports.
  Every call goes through a ``RateLimiter``; report results are cached in SQLite.
* Reports: async with polling every 5 s, pages of 20,000 rows until an empty page.
* Time zone is always sent explicitly (SpringServe defaults to America/New_York).
* Rates are normalised to fractions; ids are mapped to names from the object endpoints.

Writes are deliberately not implemented yet: ``preview_write`` / ``apply_write`` raise.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any

import httpx

from openads.cache import SPRINGSERVE_LIMITS, RateLimiter, ReportCache
from openads.connectors.base import Connector, ConnectorError
from openads.connectors.springserve.vocab import (
    DEVICE_IDS,
    DEVICE_NAME_TO_IDS,
    DIM_TO_SS,
    DOMAIN_DATE_RANGES,
    DOMAIN_DIMS,
    FILTER_TO_SS,
    UNIFIED_METRICS,
    normalise_rate,
)
from openads.model import (
    ChangeEvent,
    Dimension,
    Entity,
    EntityType,
    MetricRow,
    Money,
    Platform,
    Report,
    ReportQuery,
)

DEFAULT_BASE_URL = "https://console.springserve.com"
LIMITS = {**SPRINGSERVE_LIMITS, "springserve:report_domain": (3, 60.0)}
POLL_SECONDS = 5.0
MAX_POLLS = 120
PAGE_ROWS = 20_000
OBJECT_TTL = 600.0

OBJECTS: dict[EntityType, str] = {
    EntityType.SUPPLY_TAG: "supply_tags",
    EntityType.DEMAND_TAG: "demand_tags",
    EntityType.DEMAND_PARTNER: "demand_partners",
    EntityType.SUPPLY_PARTNER: "supply_partners",
    EntityType.SUPPLY_ROUTER: "supply_routers",
    EntityType.CAMPAIGN: "campaigns",
}
VERSIONED_TYPES: dict[str, EntityType] = {
    "SupplyTag": EntityType.SUPPLY_TAG,
    "Pod": EntityType.SUPPLY_TAG,
    "DemandTag": EntityType.DEMAND_TAG,
    "DemandPartner": EntityType.DEMAND_PARTNER,
    "SupplyPartner": EntityType.SUPPLY_PARTNER,
    "SupplyRouter": EntityType.SUPPLY_ROUTER,
    "Campaign": EntityType.CAMPAIGN,
    "Deal": EntityType.DEAL,
    "Key": EntityType.KEY_VALUE,
}


def _end(d: date) -> str:
    """Last hour of the last day. SpringServe ignores minutes; whether ``end_date`` is
    inclusive is not documented, so we send the final hour explicitly (verify with live tests).
    """
    return f"{d.isoformat()} 23:00:00"


def _f(v: Any) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


class SpringServeConnector(Connector):
    platform = Platform.SPRINGSERVE

    def __init__(
        self,
        email: str,
        password: str,
        base_url: str = DEFAULT_BASE_URL,
        account_name: str = "SpringServe",
        timezone: str = "America/New_York",
        cache: ReportCache | None = None,
        limiter: RateLimiter | None = None,
        client: httpx.Client | None = None,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not email or not password:
            raise ConnectorError("SpringServe needs SPRINGSERVE_EMAIL and SPRINGSERVE_PASSWORD")
        self._email, self._password = email, password
        self.base_url = base_url.rstrip("/")
        self.account_id = email.split("@")[-1]  # replaced by the real id after login if known
        self.account_name = account_name
        self.timezone = timezone
        self.cache = cache or ReportCache()
        self.limiter = limiter or RateLimiter(LIMITS)
        self._http = client or httpx.Client(timeout=60.0)
        self._clock, self._sleep = clock, sleep
        self._token: str | None = None
        self._token_expires = 0.0
        self._objects: dict[EntityType, list[Entity]] = {}
        self._objects_at = 0.0

    # ------------------------------------------------------------------ http
    def _auth(self) -> str:
        if self._token and self._clock() < self._token_expires - 300:
            return self._token
        self.limiter.acquire("springserve:api")
        resp = self._http.post(
            f"{self.base_url}/api/v0/auth", json={"email": self._email, "password": self._password}
        )
        if resp.status_code != 200:
            raise ConnectorError(f"SpringServe login failed (HTTP {resp.status_code})")
        body = resp.json()
        self._token = str(body["token"])
        expires = 7200.0
        if body.get("expiration"):
            try:
                exp = datetime.fromisoformat(str(body["expiration"]).replace("Z", "+00:00"))
                expires = max(exp.timestamp() - self._clock(), 600.0)
            except ValueError:
                pass
        self._token_expires = self._clock() + expires
        return self._token

    def _request(
        self, method: str, path: str, *, buckets: tuple[str, ...] = (), **kwargs: Any
    ) -> Any:
        for attempt in (1, 2):
            self.limiter.acquire("springserve:api", *buckets)
            resp = self._http.request(
                method,
                f"{self.base_url}{path}",
                headers={"Authorization": self._auth(), "Content-Type": "application/json"},
                **kwargs,
            )
            if resp.status_code == 401 and attempt == 1:
                self._token = None  # expired early: log in again once
                continue
            if resp.status_code == 429 and attempt == 1:
                self._sleep(float(resp.headers.get("Retry-After", "60")))
                continue
            if resp.status_code >= 400:
                raise ConnectorError(
                    f"SpringServe {method} {path} failed: HTTP {resp.status_code} {resp.text[:200]}"
                )
            return resp.json()
        raise ConnectorError(f"SpringServe {method} {path} failed after a retry")

    def _get_all(self, path: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        page, per = 1, 100
        while True:
            body = self._request("GET", path, params={**(params or {}), "per": per, "page": page})
            items = body.get("results", []) if isinstance(body, dict) else body
            out.extend(items)
            if isinstance(body, dict) and "total_pages" in body:
                if page >= int(body["total_pages"] or 1):
                    break
            elif len(items) < per:
                break
            page += 1
        return out

    # ------------------------------------------------------------------ objects
    def _load_objects(self) -> dict[EntityType, list[Entity]]:
        if self._objects and self._clock() - self._objects_at < OBJECT_TTL:
            return self._objects
        objs: dict[EntityType, list[Entity]] = {}
        for et, path in OBJECTS.items():
            objs[et] = [self._to_entity(et, raw) for raw in self._get_all(f"/api/v0/{path}")]
        self._objects, self._objects_at = objs, self._clock()
        return objs

    def _to_entity(self, et: EntityType, raw: dict[str, Any]) -> Entity:
        attrs: dict[str, Any] = {}
        if et == EntityType.SUPPLY_TAG:
            attrs = {
                "demand_tag_priorities": [
                    {
                        "demand_tag_id": str(p.get("demand_tag_id")),
                        "tier": int(p.get("tier") or 1),
                        "priority": int(p.get("priority") or 1),
                    }
                    for p in raw.get("demand_tag_priorities") or []
                ],
                "pod": raw.get("pod"),
                "rate": {"amount": _f(raw.get("rate")), "currency": "USD"},
                "supply_partner_id": str(raw.get("supply_partner_id") or ""),
            }
        elif et == EntityType.DEMAND_TAG:
            attrs = {
                "demand_partner_id": str(raw.get("demand_partner_id") or ""),
                "rate": {"amount": _f(raw.get("rate")), "currency": "USD", "type": "CPM"},
                "timeout_ms": raw.get("timeout"),
                "format": raw.get("format"),
                "vast_endpoint_url": raw.get("vast_endpoint_url"),
                "campaign_id": raw.get("campaign_id"),
                "start": raw.get("start_date"),
                "end": raw.get("end_date"),
                "budget": {
                    k: raw.get(f"budget_{k}") for k in ("metric", "value", "period", "pacing")
                },
            }
        elif et == EntityType.SUPPLY_ROUTER:
            attrs = {"supply_tags": [str(x) for x in raw.get("supply_tag_ids") or []]}
        parent = None
        if et == EntityType.SUPPLY_TAG and raw.get("supply_partner_id"):
            parent = str(raw["supply_partner_id"])
        if et == EntityType.DEMAND_TAG and raw.get("demand_partner_id"):
            parent = str(raw["demand_partner_id"])
        return Entity(
            id=str(raw["id"]),
            platform=self.platform,
            type=et,
            name=str(raw.get("name") or raw["id"]),
            status="active" if raw.get("active", True) else "paused",
            parent_id=parent,
            attributes=attrs,
        )

    def entities(
        self, entity_type: EntityType | None = None, search: str | None = None
    ) -> list[Entity]:
        objs = self._load_objects()
        out = [e for et, es in objs.items() if entity_type in (None, et) for e in es]
        if search:
            s = search.lower()
            out = [e for e in out if s in e.name.lower() or s == e.id]
        return out

    def _names(self) -> dict[str, dict[str, str]]:
        objs = self._load_objects()
        return {
            "supply_tag_id": {e.id: e.name for e in objs.get(EntityType.SUPPLY_TAG, [])},
            "demand_tag_id": {e.id: e.name for e in objs.get(EntityType.DEMAND_TAG, [])},
            "demand_partner_id": {e.id: e.name for e in objs.get(EntityType.DEMAND_PARTNER, [])},
            "supply_partner_id": {e.id: e.name for e in objs.get(EntityType.SUPPLY_PARTNER, [])},
            "campaign_id": {e.id: e.name for e in objs.get(EntityType.CAMPAIGN, [])},
        }

    # ------------------------------------------------------------------ changelog
    def changes(self, start: datetime, end: datetime) -> list[ChangeEvent]:
        age = (datetime.now(UTC) - start.astimezone(UTC)).days
        window = next(
            (
                w
                for d, w in (
                    (0, "today"),
                    (1, "yesterday"),
                    (7, "last_7_days"),
                    (30, "last_30_days"),
                )
                if age <= d
            ),
            "last_year",
        )
        raw = self._get_all(
            "/api/v1/changelogs", {"time": window, "user": "exclude_system_updates"}
        )
        out = []
        for r in raw:
            at = datetime.fromisoformat(str(r["updated_at"]).replace("Z", "+00:00"))
            if not start <= at <= end:
                continue
            user = r.get("user") or {}
            out.append(
                ChangeEvent(
                    at=at,
                    platform=self.platform,
                    account_id=self.account_id,
                    entity_type=VERSIONED_TYPES.get(
                        str(r.get("versioned_type")), EntityType.KEY_VALUE
                    ),
                    entity_id=str(r.get("versioned_id")),
                    entity_name=str(r.get("versioned_type")),
                    user=str(user.get("email") or user.get("name") or "unknown"),
                    action=str(r.get("change_type") or "updated"),
                    new_value=r.get("description"),
                )
            )
        names = {e.id: e.name for e in self.entities()}
        for ev in out:
            ev.entity_name = names.get(ev.entity_id, f"{ev.entity_name} {ev.entity_id}")
        return sorted(out, key=lambda e: e.at)

    # ------------------------------------------------------------------ reports
    def _run_report(self, body: dict[str, Any]) -> tuple[list[dict[str, Any]], bool]:
        """POST a report, poll if async, read every page; cached by request body."""
        key = "ss:report:" + hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
        hit = self.cache.get(key)
        if hit is not None:
            return list(hit), True
        domain = bool(DOMAIN_DIMS & set(body.get("dimensions", [])))
        buckets = (
            ("springserve:report", "springserve:report_domain")
            if domain
            else ("springserve:report",)
        )
        rows: list[dict[str, Any]] = []
        page = 1
        while True:
            req = {**body, "async": "true", "page": page}
            resp = self._request("POST", "/api/v0/report", buckets=buckets, json=req)
            polls = 0
            while isinstance(resp, dict) and resp.get("status") not in (None, "COMPLETE"):
                if resp.get("status") in ("FAILED", "ERROR"):
                    raise ConnectorError(f"SpringServe report failed: {resp}")
                polls += 1
                if polls > MAX_POLLS:
                    raise ConnectorError("SpringServe report did not finish in 10 minutes")
                self._sleep(POLL_SECONDS)
                req["report_id"] = resp["report_id"]
                resp = self._request("POST", "/api/v0/report", buckets=buckets, json=req)
            data = resp.get("data", []) if isinstance(resp, dict) else resp
            rows.extend(data)
            if len(data) < PAGE_ROWS:
                break
            page += 1
        recent = str(body.get("end_date", ""))[:10] >= date.today().isoformat() or bool(
            body.get("date_range")
        )
        self.cache.set(key, rows, ttl_seconds=900 if recent else 6 * 3600)
        return rows, False

    def _resolve_filter(self, dim: Dimension, values: list[str]) -> list[Any]:
        if dim == Dimension.DEVICE:
            return [i for v in values for i in DEVICE_NAME_TO_IDS.get(v.lower(), [v])]
        if dim in (Dimension.COUNTRY, Dimension.VAST_ERROR_CODE):
            return values
        native = DIM_TO_SS[dim]
        by_name = {n.lower(): i for i, n in self._names().get(native, {}).items()}
        return [by_name.get(v.lower(), v) for v in values]

    def report(self, query: ReportQuery) -> Report:
        interval = "cumulative"
        dims: list[str] = []
        for d in query.dimensions:
            if d == Dimension.DATE:
                interval = "day"
            elif d == Dimension.HOUR:
                interval = "hour"
            elif d in DIM_TO_SS:
                dims.append(DIM_TO_SS[d])
            else:
                raise ConnectorError(f"dimension {d.value!r} is not available from SpringServe")
        body: dict[str, Any] = {
            "start_date": query.start_date.isoformat(),
            "end_date": _end(query.end_date),
            "interval": interval,
            "timezone": self.timezone,
            "dimensions": dims,
            "metrics": UNIFIED_METRICS,
        }
        for d, vals in query.filters.items():
            if d not in FILTER_TO_SS:
                raise ConnectorError(f"cannot filter SpringServe by {d.value!r}")
            body[FILTER_TO_SS[d]] = self._resolve_filter(d, vals)
        raw, cached = self._run_report(body)
        names = self._names()
        demand_level = bool({"demand_tag_id", "demand_partner_id", "campaign_id"} & set(dims))
        rows = []
        for r in raw:
            dvals: dict[str, str] = {}
            for d in query.dimensions:
                if d == Dimension.DATE:
                    dvals["date"] = str(r.get("date", ""))[:10]
                elif d == Dimension.HOUR:
                    dvals["hour"] = str(r.get("date", ""))[11:13]
                else:
                    native = DIM_TO_SS[d]
                    v = str(r.get(native, ""))
                    if d == Dimension.DEVICE and v.isdigit():
                        v = DEVICE_IDS.get(int(v), "other")
                    dvals[d.value] = names.get(native, {}).get(v, v)
            slots = _f(r.get("pod_slot_requests"))
            slot_fill = normalise_rate(
                "pod_slot_request_fill_rate", _f(r.get("pod_slot_request_fill_rate"))
            )
            rows.append(
                MetricRow(
                    dimensions=dvals,
                    requests=_f(r.get("demand_requests" if demand_level else "total_requests")),
                    impressions=_f(r.get("impressions")),
                    revenue=Money(amount=_f(r.get("revenue"))),
                    bids=_f(r.get("bids")),
                    wins=_f(r.get("wins")),
                    errors=_f(r.get("errors")),
                    timeouts=_f(r.get("timeouts")),
                    clicks=_f(r.get("clicks")),
                    pod_time_requested=_f(r.get("pod_time_requested")),
                    pod_time_filled=_f(r.get("pod_time_filled")),
                    pod_slots_requested=slots,
                    pod_slots_filled=slots * (slot_fill or 0.0),
                )
            )
        notes = (
            ["SpringServe supply partner is shown as 'site'."]
            if Dimension.SITE in (set(query.dimensions) | set(query.filters))
            else []
        )
        return Report(
            platform=self.platform,
            account_id=self.account_id,
            query=query,
            rows=rows,
            timezone=self.timezone,
            cached=cached,
            notes=notes,
        )

    def native_report(
        self,
        start: date,
        end: date,
        dimensions: list[str],
        metrics: list[str],
        filters: dict[str, list[str]] | None = None,
        interval: str = "day",
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "interval": interval,
            "timezone": self.timezone,
            "dimensions": dimensions,
            "metrics": metrics,
            **(filters or {}),
        }
        notes: list[str] = []
        if DOMAIN_DIMS & set(dimensions):
            days = (date.today() - start).days
            dr = "Today" if days <= 0 else "Yesterday" if days == 1 else "Last 7 Days"
            if days > 7:
                raise ConnectorError(
                    f"SpringServe only reports {sorted(DOMAIN_DIMS & set(dimensions))} for "
                    f"{', '.join(DOMAIN_DATE_RANGES)}"
                )
            body["date_range"] = dr
            notes.append(f"domain/app reports use date_range={dr!r} and are limited to 3/min")
        else:
            body["start_date"] = start.isoformat()
            body["end_date"] = _end(end)
        raw, cached = self._run_report(body)
        names = self._names()
        rows = []
        for r in raw:
            out = dict(r)
            for m in metrics:
                if m in out and out[m] is not None:
                    out[m] = normalise_rate(m, _f(out[m]))
            for d in dimensions:
                if d in names and str(r.get(d)) in names[d]:
                    out[d.removesuffix("_id") + "_name"] = names[d][str(r.get(d))]
            rows.append(out)
        return {"rows": rows, "timezone": self.timezone, "notes": notes, "cached": cached}

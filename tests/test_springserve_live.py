"""Live SpringServe connector against a mock SpringServe API (no network, no credentials)."""

from __future__ import annotations

import json
import os
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
import pytest

from openads.cache import RateLimiter, RateLimitExceeded, ReportCache
from openads.connectors.base import ConnectorError
from openads.connectors.springserve.connector import LIMITS, SpringServeConnector
from openads.model import Dimension as D
from openads.model import EntityType, ReportQuery


class FakeSpringServe:
    """Just enough of SpringServe's API to exercise the connector."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self.auth_count = 0
        self.fail_next_401 = False
        self.report_status_sequence = ["BUILDING", "COMPLETE"]

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body = json.loads(request.content) if request.content else {}
        self.calls.append((request.method, path, body))
        if path == "/api/v0/auth":
            self.auth_count += 1
            assert body == {"email": "api@example.com", "password": "pw"}
            exp = (datetime.now(UTC) + timedelta(hours=2)).isoformat().replace("+00:00", "Z")
            return httpx.Response(200, json={"token": f"tok{self.auth_count}", "expiration": exp})
        assert request.headers["Authorization"].startswith("tok")
        if self.fail_next_401:
            self.fail_next_401 = False
            return httpx.Response(401, json={"error": "expired"})
        page = int(request.url.params.get("page", 1))
        if path == "/api/v0/supply_tags":
            tags = [
                {
                    "id": 100 + i,
                    "name": f"Tag {i}",
                    "active": True,
                    "supply_partner_id": 9,
                    "rate": "2.5",
                    "pod": {"max_duration": 120},
                    "demand_tag_priorities": [{"demand_tag_id": 500, "tier": 1, "priority": 1}],
                }
                for i in range(150)
            ]
            per = int(request.url.params["per"])
            return httpx.Response(200, json=tags[(page - 1) * per : page * per])
        if path == "/api/v0/demand_tags":
            return httpx.Response(
                200,
                json=[
                    {
                        "id": 500,
                        "name": "Partner Tag",
                        "active": False,
                        "demand_partner_id": 7,
                        "rate": "12.0",
                        "timeout": 1500,
                    }
                ],
            )
        if path == "/api/v0/demand_partners":
            return httpx.Response(200, json=[{"id": 7, "name": "Partner Seven"}])
        if path == "/api/v0/supply_partners":
            return httpx.Response(200, json=[{"id": 9, "name": "Publisher Nine"}])
        if path in ("/api/v0/supply_routers", "/api/v0/campaigns"):
            return httpx.Response(200, json=[])
        if path == "/api/v1/changelogs":
            assert request.url.params["user"] == "exclude_system_updates"
            now = datetime.now(UTC)
            res = [
                {
                    "id": 1,
                    "versioned_type": "DemandTag",
                    "versioned_id": 500,
                    "description": "Changed timeout",
                    "change_type": "updated",
                    "updated_at": (now - timedelta(hours=3)).isoformat().replace("+00:00", "Z"),
                    "user": {"email": "ops@example.com"},
                },
                {
                    "id": 2,
                    "versioned_type": "Pod",
                    "versioned_id": 101,
                    "description": "Changed max_duration",
                    "change_type": "updated",
                    "updated_at": (now - timedelta(days=20)).isoformat().replace("+00:00", "Z"),
                    "user": {"name": "Someone"},
                },
            ]
            return httpx.Response(200, json={"results": res, "total_pages": 1})
        if path == "/api/v0/report":
            if "report_id" not in body:
                return httpx.Response(
                    200,
                    json={"status": self.report_status_sequence[0], "report_id": "r1", "data": []},
                )
            status = self.report_status_sequence[1]
            if status != "COMPLETE":
                return httpx.Response(200, json={"status": status, "report_id": "r1"})
            data = [
                {
                    "date": "2026-12-05 00:00:00",
                    "demand_tag_id": 500,
                    "device_id": 7,
                    "revenue": 120.5,
                    "demand_requests": 10000,
                    "total_requests": 99999,
                    "impressions": 4000,
                    "errors": 300,
                    "timeouts": 50,
                    "bids": 6000,
                    "wins": 4200,
                    "pod_slot_requests": 8000,
                    "pod_slot_request_fill_rate": 50.0,
                    "fill_rate": 40.0,
                },
            ]
            return httpx.Response(
                200,
                json={
                    "status": "COMPLETE",
                    "report_id": "r1",
                    "data": data if body.get("page", 1) == 1 else [],
                },
            )
        return httpx.Response(404, json={"error": "not found"})


class Clock:
    def __init__(self) -> None:
        self.t = datetime.now(UTC).timestamp()
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.slept.append(s)
        self.t += s


@pytest.fixture
def fake() -> FakeSpringServe:
    return FakeSpringServe()


def make(fake: FakeSpringServe, clock: Clock | None = None) -> SpringServeConnector:
    clock = clock or Clock()
    return SpringServeConnector(
        "api@example.com",
        "pw",
        base_url="https://ss.test",
        client=httpx.Client(transport=httpx.MockTransport(fake.handler)),
        cache=ReportCache(clock=clock),
        limiter=RateLimiter(LIMITS, clock=clock, sleep=clock.sleep),
        clock=clock,
        sleep=clock.sleep,
    )


def test_needs_credentials() -> None:
    with pytest.raises(ConnectorError, match="SPRINGSERVE_EMAIL"):
        SpringServeConnector("", "")


def test_objects_paginate_and_map(fake: FakeSpringServe) -> None:
    c = make(fake)
    tags = c.entities(EntityType.SUPPLY_TAG)
    assert len(tags) == 150  # two pages of 100
    assert tags[0].attributes["demand_tag_priorities"] == [
        {"demand_tag_id": "500", "tier": 1, "priority": 1}
    ]
    dt = c.entity("500")
    assert dt is not None and dt.status == "paused" and dt.attributes["timeout_ms"] == 1500
    assert c.entities(search="partner tag")[0].id == "500"
    n_calls = len(fake.calls)
    c.entities()  # object cache: no new calls
    assert len(fake.calls) == n_calls
    assert fake.auth_count == 1


def test_report_async_polls_maps_and_caches(fake: FakeSpringServe) -> None:
    clock = Clock()
    c = make(fake, clock)
    q = ReportQuery(
        start_date=date(2026, 12, 5),
        end_date=date(2026, 12, 5),
        dimensions=[D.DATE, D.DEMAND, D.DEVICE],
        filters={D.DEVICE: ["ctv"], D.DEMAND: ["Partner Tag"]},
    )
    rep = c.report(q)
    assert not rep.cached and rep.timezone == "America/New_York"
    r = rep.rows[0]
    assert r.dimensions == {"date": "2026-12-05", "demand": "Partner Tag", "device": "ctv"}
    assert r.requests == 10000  # demand-level → demand_requests
    assert r.fill_rate == 0.4 and r.pod_slot_fill_rate == 0.5  # percent normalised
    assert 5.0 in clock.slept  # polled once
    sent = next(b for _, p, b in fake.calls if p == "/api/v0/report")
    assert sent["timezone"] == "America/New_York" and sent["interval"] == "day"
    assert sent["device_ids"] == [4, 5, 7] and sent["demand_tag_ids"] == ["500"]
    assert sent["end_date"] == "2026-12-05 23:00:00"
    n = len(fake.calls)
    assert c.report(q).cached and len(fake.calls) == n  # second time from cache


def test_report_errors(fake: FakeSpringServe) -> None:
    c = make(fake)
    with pytest.raises(ConnectorError, match="not available"):
        c.report(
            ReportQuery(
                start_date=date(2026, 12, 5), end_date=date(2026, 12, 5), dimensions=[D.FORMAT]
            )
        )
    with pytest.raises(ConnectorError, match="cannot filter"):
        c.report(
            ReportQuery(
                start_date=date(2026, 12, 5),
                end_date=date(2026, 12, 5),
                filters={D.FORMAT: ["ctv"]},
            )
        )
    fake.report_status_sequence = ["BUILDING", "FAILED"]
    with pytest.raises(ConnectorError, match="failed"):
        c.report(ReportQuery(start_date=date(2026, 12, 4), end_date=date(2026, 12, 4)))


def test_reauth_on_401_and_http_errors(fake: FakeSpringServe) -> None:
    c = make(fake)
    c.entities()
    fake.fail_next_401 = True
    c._objects = {}  # force a reload
    c.entities()
    assert fake.auth_count == 2
    with pytest.raises(ConnectorError, match="HTTP 404"):
        c._request("GET", "/api/v0/nothing")


def test_changelog(fake: FakeSpringServe) -> None:
    c = make(fake)
    now = datetime.now(UTC)
    ev = c.changes(now - timedelta(days=1), now)
    assert len(ev) == 1 and ev[0].entity_name == "Partner Tag" and ev[0].user == "ops@example.com"
    sent = [p for m, p, b in fake.calls if p == "/api/v1/changelogs"]
    assert sent
    older = c.changes(now - timedelta(days=25), now)
    assert len(older) == 2 and older[0].entity_type == EntityType.SUPPLY_TAG


def test_native_report_domain_rules_and_names(fake: FakeSpringServe) -> None:
    c = make(fake)
    out = c.native_report(
        date.today() - timedelta(days=1),
        date.today() - timedelta(days=1),
        ["declared_domain", "demand_tag_id"],
        ["fill_rate", "revenue"],
        interval="cumulative",
    )
    body = next(b for _, p, b in fake.calls if p == "/api/v0/report")
    assert body["date_range"] == "Yesterday" and "start_date" not in body
    assert out["rows"][0]["fill_rate"] == 0.4 and out["rows"][0]["demand_tag_name"] == "Partner Tag"
    with pytest.raises(ConnectorError, match="Last 7 Days"):
        c.native_report(date.today() - timedelta(days=30), date.today(), ["app_bundle"], [])


def test_report_rate_limit_is_enforced(fake: FakeSpringServe) -> None:
    clock = Clock()
    c = make(fake, clock)
    fake.report_status_sequence = ["COMPLETE", "COMPLETE"]
    for i in range(10):
        c.report(
            ReportQuery(
                start_date=date(2026, 11, 1) + timedelta(days=i),
                end_date=date(2026, 11, 1) + timedelta(days=i),
            )
        )
    before = clock.t
    c.report(ReportQuery(start_date=date(2026, 11, 20), end_date=date(2026, 11, 20)))
    assert clock.t - before >= 59  # the 11th report call waited for the window
    for _ in range(3):  # domain reports: 3 per minute
        c.limiter.acquire("springserve:report_domain")
    with pytest.raises(RateLimitExceeded):
        c.limiter.acquire("springserve:report_domain", max_wait=1)


@pytest.mark.live
def test_live_springserve_smoke() -> None:  # pragma: no cover - needs real credentials
    email, pw = os.environ.get("SPRINGSERVE_EMAIL"), os.environ.get("SPRINGSERVE_PASSWORD")
    if not email or not pw:
        pytest.skip("SPRINGSERVE_EMAIL / SPRINGSERVE_PASSWORD not set")
    c = SpringServeConnector(email, pw)
    y = date.today() - timedelta(days=1)
    rep = c.report(ReportQuery(start_date=y, end_date=y, dimensions=[D.DATE]))
    assert rep.rows and all(r.dimensions["date"] == y.isoformat() for r in rep.rows)

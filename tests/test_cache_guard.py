import json
from pathlib import Path

import pytest
from conftest import END

from openads_core.cache import SPRINGSERVE_LIMITS, RateLimiter, RateLimitExceeded, ReportCache
from openads_core.connectors.demo.connector import DemoConnector
from openads_core.guard import WriteBlocked, WriteGuard, load_secret
from openads_core.model import Platform, WriteAction


class Clock:
    def __init__(self) -> None:
        self.t = 1_000_000.0

    def __call__(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.t += s


def test_cache_ttl(tmp_path: Path) -> None:
    clock = Clock()
    c = ReportCache(tmp_path / "c.sqlite", clock=clock)
    c.set("k", {"rows": [1, 2]}, ttl_seconds=60)
    assert c.get("k") == {"rows": [1, 2]}
    assert c.get("missing") is None
    clock.t += 61
    assert c.get("k") is None
    c.set("a", 1, 1)
    clock.t += 5
    assert c.purge_expired() == 1


def test_rate_limiter_waits_then_raises() -> None:
    clock = Clock()
    rl = RateLimiter(SPRINGSERVE_LIMITS, clock=clock, sleep=clock.sleep)
    for _ in range(10):
        rl.acquire("springserve:api", "springserve:report")
    start = clock.t
    rl.acquire("springserve:api", "springserve:report")  # 11th report call waits ~60 s
    assert clock.t - start == pytest.approx(60.0)
    rl2 = RateLimiter({"b": (1, 60.0)}, clock=clock, sleep=clock.sleep)
    rl2.acquire("b")
    with pytest.raises(RateLimitExceeded):
        rl2.acquire("b", max_wait=5)


def _pause(conn: DemoConnector, entity: str = "li-5001") -> WriteAction:
    return WriteAction(
        platform=Platform.GAM,
        account_id=conn.account_id,
        kind="set_status",
        entity_id=entity,
        params={"status": "paused"},
    )


def test_guard_full_flow(tmp_path: Path) -> None:
    clock = Clock()
    audit = tmp_path / "audit.jsonl"
    g = WriteGuard(True, b"s" * 32, audit, clock=clock)
    conn = DemoConnector(Platform.GAM, END)
    action = _pause(conn)

    with pytest.raises(WriteBlocked, match="confirm_token"):
        g.run(conn, action, dry_run=False)
    preview = g.run(conn, action)
    assert preview["verdict"].startswith("Dry run") and "confirm_token" in preview
    assert conn.entity("li-5001").status == "active"  # type: ignore[union-attr]

    # Token for one entity cannot apply another.
    with pytest.raises(WriteBlocked, match="does not match"):
        g.run(conn, _pause(conn, "li-5002"), dry_run=False, confirm_token=preview["confirm_token"])
    with pytest.raises(WriteBlocked, match="malformed"):
        g.run(conn, action, dry_run=False, confirm_token="garbage")

    done = g.run(conn, action, dry_run=False, confirm_token=preview["confirm_token"])
    assert done["verdict"].startswith("Applied")
    assert conn.entity("li-5001").status == "paused"  # type: ignore[union-attr]
    line = json.loads(audit.read_text().splitlines()[0])
    assert line["diff"]["action"]["entity_id"] == "li-5001" and line["demo"] is True

    with pytest.raises(WriteBlocked, match="already used"):
        g.run(conn, action, dry_run=False, confirm_token=preview["confirm_token"])

    # Expiry.
    resume = action.model_copy(update={"params": {"status": "active"}})
    tok = g.run(conn, resume)["confirm_token"]
    clock.t += 601
    with pytest.raises(WriteBlocked, match="expired"):
        g.run(conn, resume, dry_run=False, confirm_token=tok)


def test_guard_disabled_blocks_everything_but_preview(tmp_path: Path) -> None:
    g = WriteGuard(False, b"s" * 32, tmp_path / "audit.jsonl")
    conn = DemoConnector(Platform.GAM, END)
    preview = g.run(conn, _pause(conn))
    assert preview["writes_enabled"] is False and "confirm_token" not in preview
    # Even a token minted by an enabled guard with the same key is refused.
    tok = WriteGuard(True, b"s" * 32).run(conn, _pause(conn))["confirm_token"]
    with pytest.raises(WriteBlocked, match="disabled"):
        g.run(conn, _pause(conn), dry_run=False, confirm_token=tok)
    assert conn.entity("li-5001").status == "active"  # type: ignore[union-attr]
    assert not (tmp_path / "audit.jsonl").exists()


def test_secret_created_once_with_private_mode(tmp_path: Path) -> None:
    k1 = load_secret(tmp_path / "home")
    k2 = load_secret(tmp_path / "home")
    assert k1 == k2 and len(k1) == 32
    assert (tmp_path / "home" / "guard.key").stat().st_mode & 0o777 == 0o600

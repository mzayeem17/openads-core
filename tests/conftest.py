from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest

from openads_core.cache import ReportCache
from openads_core.connectors.demo.connector import DemoConnector, demo_connectors
from openads_core.guard import WriteGuard
from openads_core.model import Platform
from openads_core.product import Product
from openads_core.runtime import Runtime

END = date(2026, 12, 5)  # a Saturday: tests must handle weekday effects

# A product with both demo platforms, to test the shared pieces.
PRODUCT = Product(
    name="openads-test",
    title="OpenAds Test",
    version="0.0.0",
    platforms=(Platform.GAM, Platform.SPRINGSERVE),
    env_prefix="OPENADS_TEST",
    instructions="Test product.",
    connectors={"demo": demo_connectors(Platform.GAM, Platform.SPRINGSERVE)},
)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def gam() -> DemoConnector:
    return DemoConnector(Platform.GAM, END)


@pytest.fixture
def ss() -> DemoConnector:
    return DemoConnector(Platform.SPRINGSERVE, END)


def make_rt(tmp_path: Path, writes: bool) -> Runtime:
    guard = WriteGuard(enabled=writes, secret=b"k" * 32, audit_path=tmp_path / "audit.jsonl")
    return Runtime(
        connectors=[DemoConnector(Platform.GAM, END), DemoConnector(Platform.SPRINGSERVE, END)],
        guard=guard,
        cache=ReportCache(),
        today_override=END + timedelta(days=1),
    )


@pytest.fixture
def rt(tmp_path: Path) -> Runtime:
    return make_rt(tmp_path, writes=True)


@pytest.fixture
def rt_readonly(tmp_path: Path) -> Runtime:
    return make_rt(tmp_path, writes=False)

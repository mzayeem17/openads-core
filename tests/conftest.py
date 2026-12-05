from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest

from openads.cache import ReportCache
from openads.connectors.demo.connector import DemoConnector
from openads.guard import WriteGuard
from openads.model import Platform
from openads.runtime import Runtime

END = date(2026, 12, 5)  # a Saturday: tests must handle weekday effects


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

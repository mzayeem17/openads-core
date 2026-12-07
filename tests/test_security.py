"""Guards for a public tool: which files a model may read, and who may connect over HTTP."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from openads_core.files import FILES_DIR_ENV, REMOTE_ENV, read_input, refusal
from openads_core.guard import load_secret
from openads_core.http import TOKEN_ENV, BearerAuth, is_loopback, required_token
from openads_core.reconcile.importer import ReportImportError, load_text
from openads_core.reports.alerts import load_rules
from openads_core.tools.floors import _read

CSV = "line item,impressions\nA,100\n"


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (FILES_DIR_ENV, REMOTE_ENV, TOKEN_ENV):
        monkeypatch.delenv(var, raising=False)


def test_text_is_passed_through_and_a_csv_file_is_read(tmp_path: Path) -> None:
    assert read_input(CSV) == CSV
    f = tmp_path / "report.csv"
    f.write_text(CSV)
    assert read_input(str(f)) == CSV and load_text(str(f)) == CSV and _read(str(f)) == CSV


def test_secret_files_are_refused(tmp_path: Path) -> None:
    key = tmp_path / "id_rsa"
    key.write_text("not a real key, only a file the tools must not read\n")
    env = tmp_path / ".env"
    env.write_text("TOKEN=1\n")
    hidden = tmp_path / ".config" / "report.csv"
    hidden.parent.mkdir()
    hidden.write_text(CSV)
    for path in (key, env, hidden):
        with pytest.raises(ValueError, match="Refused to read"):
            read_input(str(path))
        with pytest.raises(ReportImportError, match="Refused to read"):
            load_text(str(path))
        with pytest.raises(ValueError, match="Refused to read"):
            _read(str(path))
        with pytest.raises(ValueError, match="Refused to read"):
            load_rules(str(path))


def test_alert_rules_file_must_be_toml(tmp_path: Path) -> None:
    rules = tmp_path / "alerts.toml"
    rules.write_text(
        '[[rule]]\nname = "x"\nmetric = "revenue"\ncondition = "change"\nvalue = 0.2\n'
    )
    assert load_rules(str(rules))


def test_missing_report_file_says_so() -> None:
    with pytest.raises(ReportImportError, match="file not found"):
        load_text("no-such-report.csv")
    with pytest.raises(ValueError, match="neither CSV text nor a readable file"):
        _read("no-such-report.csv")


def test_files_dir_confines_reads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    inside = tmp_path / "shared"
    inside.mkdir()
    (inside / "a.csv").write_text(CSV)
    (tmp_path / "b.csv").write_text(CSV)
    monkeypatch.setenv(FILES_DIR_ENV, str(inside))
    assert read_input(str(inside / "a.csv")) == CSV
    assert "outside" in (refusal(tmp_path / "b.csv", (".csv",)) or "")
    link = inside / "link.csv"
    link.symlink_to(tmp_path / "b.csv")
    assert "outside" in (refusal(link, (".csv",)) or "")


def test_over_http_nothing_is_read_without_a_files_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    f = tmp_path / "a.csv"
    f.write_text(CSV)
    monkeypatch.setenv(REMOTE_ENV, "1")
    assert "over HTTP" in (refusal(f, (".csv",)) or "")
    monkeypatch.setenv(FILES_DIR_ENV, str(tmp_path))
    assert refusal(f, (".csv",)) is None


def test_token_rules(monkeypatch: pytest.MonkeyPatch) -> None:
    assert is_loopback("127.0.0.1") and is_loopback("localhost") and is_loopback("[::1]")
    assert (
        not is_loopback("0.0.0.0")
        and not is_loopback("192.168.1.5")
        and not is_loopback("ads.internal")
    )
    assert required_token("127.0.0.1") is None
    with pytest.raises(ValueError, match="without a token"):
        required_token("0.0.0.0")
    monkeypatch.setenv(TOKEN_ENV, "short")
    with pytest.raises(ValueError, match="at least"):
        required_token("0.0.0.0")
    monkeypatch.setenv(TOKEN_ENV, "x" * 32)
    assert required_token("0.0.0.0") == "x" * 32 and required_token("127.0.0.1") == "x" * 32


def _request(app: BearerAuth, header: bytes | None) -> list[dict[str, Any]]:
    sent: list[dict[str, Any]] = []

    async def inner(scope: dict[str, Any], receive: Any, send: Any) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})

    app.app = inner

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    headers = [(b"authorization", header)] if header is not None else []
    asyncio.run(app({"type": "http", "headers": headers}, None, send))
    return sent


def test_bearer_auth() -> None:
    app = BearerAuth(None, "s" * 32)
    assert _request(app, None)[0]["status"] == 401
    assert _request(app, b"Bearer wrong")[0]["status"] == 401
    assert _request(app, b"s" * 32)[0]["status"] == 401
    assert _request(app, b"Bearer " + b"s" * 32)[0]["status"] == 200


def test_data_folder_is_private(tmp_path: Path) -> None:
    home = tmp_path / "openads"
    load_secret(home)
    assert home.stat().st_mode & 0o777 == 0o700
    assert (home / "guard.key").stat().st_mode & 0o777 == 0o600

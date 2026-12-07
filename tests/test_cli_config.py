import json
from dataclasses import replace
from pathlib import Path

import pytest
import typer
from conftest import END, PRODUCT
from typer.testing import CliRunner

from openads_core.cli import make_cli
from openads_core.config import Settings, load_dotenv
from openads_core.connectors.base import ConnectorError
from openads_core.product import CREDIT
from openads_core.runtime import build_connectors, build_runtime

runner = CliRunner()


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for k in ("OPENADS_MODE", "OPENADS_TEST_MODE", "OPENADS_ENABLE_WRITES"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("OPENADS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("OPENADS_DEMO_END_DATE", END.isoformat())
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_settings_from_env(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (env / ".env").write_text("# comment\nOPENADS_ENABLE_WRITES='1'\nnot a line\n")
    s = Settings.from_env(PRODUCT.mode_env)
    assert s.enable_writes is True and s.mode == "demo"
    assert s.home == env / "home" and s.demo_end_date == END
    monkeypatch.setenv("OPENADS_ENABLE_WRITES", "0")
    load_dotenv(env / ".env")  # does not override what is already set
    assert Settings.from_env().enable_writes is False
    load_dotenv(env / "missing.env")
    monkeypatch.setenv("OPENADS_MODE", "live")
    assert Settings.from_env(PRODUCT.mode_env).mode == "live"
    monkeypatch.setenv("OPENADS_TEST_MODE", "Demo")  # the product's own variable wins
    assert Settings.from_env(PRODUCT.mode_env).mode == "demo"


def test_build_runtime_demo(env: Path) -> None:
    rt = build_runtime(PRODUCT, Settings.from_env(PRODUCT.mode_env))
    assert len(rt.connectors) == 2 and rt.today().isoformat() == "2026-12-06"
    assert rt.yesterday() == END
    assert (env / "home" / "guard.key").exists()
    with pytest.raises(ConnectorError, match="OPENADS_TEST_MODE"):
        build_connectors(PRODUCT, Settings(mode="live"))


def test_cli_commands(env: Path) -> None:
    extra: list[str] = []

    def extend(app: typer.Typer) -> None:
        @app.command()
        def hello() -> None:
            extra.append("hi")

    app = make_cli(replace(PRODUCT, extend_cli=extend))
    assert "openads-test 0.0.0" in runner.invoke(app, ["--version"]).output
    assert "Mohttashim Zayeem Chekan" in CREDIT and "OpenAds by Zayeem" in CREDIT
    out = runner.invoke(app, ["tools", "--profile", "yield"]).output
    assert "revenue_summary" in out and "pause_or_resume" not in out
    res = runner.invoke(app, ["call", "list_accounts"])
    assert res.exit_code == 0 and json.loads(res.output)["accounts"]
    assert runner.invoke(app, ["call", "nope"]).exit_code != 0
    bad_json = runner.invoke(app, ["call", "list_accounts", "not json"])
    assert bad_json.exit_code == 2 and "not valid JSON" in bad_json.output
    assert "JSON object" in runner.invoke(app, ["call", "list_accounts", "[1]"]).output
    wrong = runner.invoke(app, ["call", "revenue_summary", '{"start": "2026-01-01"}'])
    assert wrong.exit_code == 2 and "no argument start" in wrong.output
    assert "start_date" in wrong.output, "the valid arguments are listed"
    failed = runner.invoke(app, ["call", "floor_simulate", '{"new_floor": -1}'])
    assert failed.exit_code == 1 and "cannot be negative" in failed.output
    assert "Traceback" not in failed.output
    assert runner.invoke(app, ["hello"]).exit_code == 0 and extra == ["hi"]
    assert runner.invoke(app, ["serve", "--transport", "carrier-pigeon"]).exit_code != 0

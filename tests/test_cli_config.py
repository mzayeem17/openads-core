import csv
import io
import json
from pathlib import Path

import pytest
from conftest import END
from typer.testing import CliRunner

from openads.cli import app
from openads.config import Settings, load_dotenv
from openads.connectors.base import ConnectorError
from openads.connectors.demo.fixtures import DSP_DISCREPANCIES, dsp_report_csv, io_csv
from openads.connectors.demo.world import DemoWorld
from openads.runtime import build_connectors, build_runtime

runner = CliRunner()


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for k in (
        "OPENADS_CONNECTORS",
        "OPENADS_ENABLE_WRITES",
        "SPRINGSERVE_EMAIL",
        "SPRINGSERVE_PASSWORD",
    ):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("OPENADS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("OPENADS_DEMO_END_DATE", END.isoformat())
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_settings_from_env(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (env / ".env").write_text("# comment\nOPENADS_ENABLE_WRITES='1'\nnot a line\n")
    s = Settings.from_env()
    assert s.enable_writes is True and s.connectors == ["demo"]
    assert s.home == env / "home" and s.demo_end_date == END
    monkeypatch.setenv("OPENADS_ENABLE_WRITES", "0")
    load_dotenv(env / ".env")  # does not override what is already set
    assert Settings.from_env().enable_writes is False
    load_dotenv(env / "missing.env")


def test_build_runtime_demo(env: Path) -> None:
    rt = build_runtime(Settings.from_env())
    assert len(rt.connectors) == 2 and rt.today().isoformat() == "2026-12-06"
    assert rt.yesterday() == END
    assert (env / "home" / "guard.key").exists()
    with pytest.raises(ConnectorError, match="not built yet"):
        build_connectors(Settings(connectors=["gam"]))
    with pytest.raises(ConnectorError, match="SPRINGSERVE_EMAIL"):
        build_connectors(Settings(connectors=["springserve"]))
    with pytest.raises(ConnectorError, match="unknown connector"):
        build_connectors(Settings(connectors=["magic"]))


def test_cli_commands(env: Path) -> None:
    assert "openads" in runner.invoke(app, ["--version"]).output
    out = runner.invoke(app, ["tools", "--profile", "yield"]).output
    assert "revenue_summary" in out and "pause_or_resume" not in out
    res = runner.invoke(app, ["call", "list_accounts"])
    assert res.exit_code == 0 and json.loads(res.output)["accounts"]
    assert runner.invoke(app, ["call", "nope"]).exit_code != 0
    res = runner.invoke(app, ["demo", "export", str(env / "out")])
    assert res.exit_code == 0
    assert (env / "out" / "sample_io.csv").exists() and (env / "out" / "dsp_report.csv").exists()
    assert runner.invoke(app, ["serve", "--transport", "carrier-pigeon"]).exit_code != 0


def test_fixtures_contain_planted_items() -> None:
    w = DemoWorld(END)
    io_rows = list(csv.DictReader(io.StringIO(io_csv(w))))
    assert io_rows[0]["cpm_usd"] == "18.00" and "300x600" in io_rows[1]["sizes"]
    dsp = list(csv.DictReader(io.StringIO(dsp_report_csv(w))))
    assert {r["line_item_id"] for r in dsp} >= set(DSP_DISCREPANCIES)
    mobile = [r for r in dsp if r["line_item_id"] == "li-5301" and r["device"] == "mobile"]
    served = sum(
        f.impressions
        for f in w.demand_facts
        if f.demand == "li-5301"
        and f.device == "mobile"
        and f.day.isoformat() >= min(r["date"] for r in mobile)
    )
    ratio = sum(int(r["impressions"]) for r in mobile) / served
    assert 0.74 < ratio < 0.82


def test_build_springserve_connector(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SPRINGSERVE_EMAIL", "api@example.com")
    monkeypatch.setenv("SPRINGSERVE_PASSWORD", "pw")
    monkeypatch.setenv("SPRINGSERVE_ACCOUNT_NAME", "Demo SS")
    (c,) = build_connectors(Settings(connectors=["springserve"]))
    assert c.account_name == "Demo SS" and not c.is_demo

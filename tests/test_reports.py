"""P0.7 Yield Reports and Alerts: summary, reviews, alerts and delivery, refresh impact.
All data is synthetic; nothing is sent over the network."""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from conftest import END, PRODUCT
from mcp import Client
from typer.testing import CliRunner

from openads_core.cli import make_cli
from openads_core.connectors.demo.connector import DemoConnector
from openads_core.connectors.demo.samples import REFRESH_SAMPLES, lazy_load_test_csv
from openads_core.connectors.demo.world import DemoWorld
from openads_core.model import MetricRow, Platform, ReportQuery
from openads_core.reports import alerts as A
from openads_core.reports import refresh as R
from openads_core.reports.review import _grade, month_bounds, partner_review, publisher_scorecard
from openads_core.reports.summary import platform_summary, slack_text
from openads_core.runtime import Runtime
from openads_core.server import build_server
from openads_core.tools import reports as T

ENV_KEYS = (
    "OPENADS_SLACK_WEBHOOK_URL",
    "OPENADS_SMTP_HOST",
    "OPENADS_SMTP_PORT",
    "OPENADS_SMTP_USER",
    "OPENADS_SMTP_PASSWORD",
    "OPENADS_ALERT_EMAIL_FROM",
    "OPENADS_ALERT_EMAIL_TO",
    "OPENADS_ALERT_RULES",
)


@pytest.fixture(autouse=True)
def no_channels(monkeypatch: pytest.MonkeyPatch) -> None:
    for k in ENV_KEYS:
        monkeypatch.delenv(k, raising=False)


def tools(rt: Runtime) -> dict[str, Any]:
    return {s.name: s.fn for s in T.build(rt)}


# ----------------------------------------------------------------------------- a fake account


@dataclass
class Fake:
    """A tiny connector: one row per (day, slice) from a function."""

    rows_for: Any
    platform: Platform = Platform.GAM
    currency: str = "USD"
    timezone: str = "UTC"
    account_id: str = "fake-1"
    is_demo: bool = True
    seen: list[ReportQuery] = field(default_factory=list)

    def report(self, q: ReportQuery) -> Any:
        self.seen.append(q)
        rows = []
        d = q.start_date
        while d <= q.end_date:
            for dims, m in self.rows_for(d, [x.value for x in q.dimensions if x.value != "date"]):
                rev = m.pop("revenue", 0.0)
                rows.append(
                    MetricRow(
                        dimensions={"date": d.isoformat(), **dims},
                        revenue={"amount": rev, "currency": "USD"},
                        **m,
                    )
                )
            d += timedelta(days=1)

        @dataclass
        class Rep:
            rows: list[MetricRow]

        return Rep(rows)


def steady(d: date, dims: list[str]) -> list[tuple[dict[str, str], dict[str, float]]]:
    base = {"requests": 10000.0, "impressions": 8000.0, "revenue": 16.0}
    if not dims:
        return [({}, dict(base))]
    return [({dims[0]: v}, dict(base)) for v in ("alpha", "beta")]


# ----------------------------------------------------------------------------- morning summary


def test_summary_finds_planted_drops(gam: DemoConnector, ss: DemoConnector) -> None:
    g = platform_summary(gam, END)
    downs = {(m["dimension"], m["value"]) for m in g["top_movers_down"]}
    assert ("demand_partner", "Google Ad Exchange") in downs
    assert ("device", "mobile") in downs
    assert any(a["scope"] == "demand_partner=Google Ad Exchange" for a in g["anomalies"])
    assert g["bridge_vs_last_week"]["main_driver"] == "fill"
    adx = next(m for m in g["partner_mix"] if m["partner"] == "Google Ad Exchange")
    assert adx["notable"] and adx["shift_pts"] < 0
    s = platform_summary(ss, END)
    assert s["top_movers_down"][0]["value"] == "Fabrikam CTV"
    text = slack_text(END, [g, s])
    assert "*Morning yield summary" in text and "Fabrikam CTV" in text and "▼" in text


def test_summary_flat_account() -> None:
    out = platform_summary(Fake(steady), END)  # type: ignore[arg-type]
    assert out["anomalies"] == []
    assert out["headline"]["revenue"]["vs_last_week"] == 0
    assert "Biggest mover" not in out["verdict"]


# ----------------------------------------------------------------------------- weekly / monthly


def test_partner_review_flags(gam: DemoConnector, ss: DemoConnector) -> None:
    g = {p["partner"]: p for p in partner_review(gam, END)["partners"]}
    assert "timeouts_high" in g["Osprey Ads"]["flags"]
    assert g["Osprey Ads"]["actions"]
    s = {p["partner"]: p for p in partner_review(ss, END)["partners"]}
    assert {"revenue_down", "errors_high"} <= set(s["Fabrikam CTV"]["flags"])
    assert "timeouts_high" in s["Fourth Coffee DSP"]["flags"]
    assert len(s["Fabrikam CTV"]["daily_revenue"]) == 7


def test_partner_review_edge_flags() -> None:
    def rows(d: date, dims: list[str]) -> list[tuple[dict[str, str], dict[str, float]]]:
        new = d > END - timedelta(days=7)
        return [
            ({"demand_partner": "Steady"},
             {"requests": 1e4, "impressions": 8e3, "revenue": 16.0, "bids": 5e3, "wins": 2e3}),
            ({"demand_partner": "Gone"},
             {"requests": 1e4, "impressions": 0.0 if new else 8e3, "revenue": 0.0 if new else 9.0}),
            ({"demand_partner": "Cheap"},
             {"requests": 1e4, "impressions": 8e3, "revenue": 8.0 if new else 16.0,
              "bids": 5e3, "wins": 100.0}),
        ]  # fmt: skip

    out = partner_review(Fake(rows), END)  # type: ignore[arg-type]
    p = {x["partner"]: x for x in out["partners"]}
    assert "went_dark" in p["Gone"]["flags"]
    assert {"ecpm_down", "win_rate_low", "revenue_down"} <= set(p["Cheap"]["flags"])
    assert p["Steady"]["flags"] == [] or p["Steady"]["flags"] == ["share_down"]
    assert "need attention" in out["verdict"]


def test_scorecard_demo_and_grades(gam: DemoConnector) -> None:
    out = publisher_scorecard(gam, date(2026, 11, 1))
    assert out["month"] == "2026-11" and out["compared_with"] == "2026-10"
    sites = {s["site"]: s for s in out["sites"]}
    assert set(sites) == {"acme-news", "fabrikam-living", "northwind-video"}
    assert sites["northwind-video"]["top_partners"][0]["partner"] == "Google Ad Exchange"
    assert any("87%" in r or "earns" in r for r in sites["northwind-video"]["what_moved_the_grade"])
    assert [_grade(x) for x in (95, 85, 75, 65, 10)] == ["A", "B", "C", "D", "F"]
    assert month_bounds(date(2026, 2, 15)) == (date(2026, 2, 1), date(2026, 2, 28))


def test_scorecard_deductions() -> None:
    def rows(d: date, dims: list[str]) -> list[tuple[dict[str, str], dict[str, float]]]:
        nov = d.month == 11
        site = {"requests": 1e4, "impressions": 3e3, "revenue": 3.0 if nov else 10.0,
                "measurable_impressions": 3e3, "viewable_impressions": 900.0}  # fmt: skip
        ok = {"requests": 1e4, "impressions": 8e3, "revenue": 20.0,
              "measurable_impressions": 8e3, "viewable_impressions": 6e3}  # fmt: skip
        if dims == ["site"]:
            return [({"site": "weak"}, site), ({"site": "fine"}, ok)]
        return [
            ({"site": "weak", "demand_partner": "Only One"}, dict(site)),
            ({"site": "fine", "demand_partner": "A"}, {**ok, "revenue": 10.0}),
            ({"site": "fine", "demand_partner": "B"}, {**ok, "revenue": 10.0}),
        ]

    out = publisher_scorecard(Fake(rows), date(2026, 11, 1))  # type: ignore[arg-type]
    s = {x["site"]: x for x in out["sites"]}
    assert s["weak"]["grade"] == "F"
    reasons = " ".join(s["weak"]["what_moved_the_grade"])
    for word in ("revenue per day", "viewability", "eCPM", "Only One", "fill"):
        assert word in reasons
    assert s["fine"]["grade"] == "A"


# ----------------------------------------------------------------------------- alerts


def test_default_rules_fire_on_planted(gam: DemoConnector, ss: DemoConnector) -> None:
    alerts, checked = A.evaluate([gam, ss], END, A.load_rules(None))
    assert checked > 10
    got = {(a.platform, a.rule, tuple(a.scope.values())) for a in alerts}
    assert ("gam", "partner_revenue_below_baseline", ("Google Ad Exchange",)) in got
    assert ("springserve", "partner_errors_high", ("Fabrikam CTV",)) in got
    assert ("springserve", "partner_timeouts_high", ("Fourth Coffee DSP",)) in got
    assert all(a.severity in ("high", "medium") for a in alerts)
    assert alerts[0].as_dict()["key"].startswith(END.isoformat())
    text = A.render(END, alerts)
    assert "alert(s)" in text and "Fabrikam CTV" in text
    assert "No alerts" in A.render(END, [])


def test_rules_from_toml(tmp_path: Path, gam: DemoConnector) -> None:
    toml = """
[[rule]]
name = "adx_rev"
metric = "revenue"
condition = "change"
value = 0.2
direction = "both"
dimension = "demand_partner"
filters = { demand_partner = ["Google Ad Exchange"] }

[[rule]]
name = "fill_floor"
metric = "fill_rate"
condition = "below"
value = 0.99
platform = "gam"
"""
    f = tmp_path / "rules.toml"
    f.write_text(toml)
    rules = A.load_rules(str(f))
    assert [r.name for r in rules] == ["adx_rev", "fill_floor"]
    assert "vs the same day last week" in rules[0].describe()
    alerts, _ = A.evaluate([gam], END, rules)
    assert {a.rule for a in alerts} == {"adx_rev", "fill_floor"}
    assert all(a.scope.get("demand_partner", "Google Ad Exchange") == "Google Ad Exchange"
               for a in alerts)  # fmt: skip
    assert "line" in next(a for a in alerts if a.rule == "fill_floor").message


def test_rule_errors(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="metric"):
        A.Rule("x", "nonsense")
    with pytest.raises(ValueError, match="condition"):
        A.Rule("x", "revenue", condition="sometimes")
    with pytest.raises(ValueError, match="direction"):
        A.Rule("x", "revenue", direction="sideways")
    with pytest.raises(ValueError):
        A.Rule("x", "revenue", dimension="planet")
    with pytest.raises(ValueError, match="TOML"):
        A.load_rules("[[rule]\nbroken")
    with pytest.raises(ValueError, match="no \\[\\[rule\\]\\]"):
        A.load_rules("title = 'x'\n")
    with pytest.raises(ValueError, match="rule 1"):
        A.load_rules('[[rule]]\nmetric = "revenue"\ncolour = "red"\n')
    f = tmp_path / "env.toml"
    f.write_text('[[rule]]\nmetric = "requests"\n')
    monkeypatch.setenv("OPENADS_ALERT_RULES", str(f))
    assert A.load_rules(None)[0].metric == "requests"


def test_conditions_and_directions() -> None:
    r_up = A.Rule("u", "revenue", "change", 0.1, "up")
    assert A._breaks(r_up, 0.2, None, None) and not A._breaks(r_up, -0.2, None, None)
    r_both = A.Rule("b", "revenue", "baseline", 3, "both")
    assert A._breaks(r_both, None, -4, None) and A._breaks(r_both, None, 4, None)
    assert not A._breaks(r_both, None, None, None)
    r_above = A.Rule("a", "timeout_rate", "above", 0.1, "up")
    assert A._breaks(r_above, None, None, 0.2) and not A._breaks(r_above, None, None, None)


def test_small_slices_skipped() -> None:
    def rows(d: date, dims: list[str]) -> list[tuple[dict[str, str], dict[str, float]]]:
        big = {"requests": 1e5, "impressions": 8e4, "revenue": 160.0}
        tiny = {"requests": 1e5, "impressions": 10.0, "revenue": 0.01 if d == END else 1.0}
        return [({"demand_partner": "Big"}, big), ({"demand_partner": "Tiny"}, tiny)]

    alerts, checked = A.evaluate(
        [Fake(rows)],  # type: ignore[list-item]
        END,
        [A.Rule("p", "revenue", dimension="demand_partner")],
    )
    assert alerts == [] and checked == 1


def test_state_dedupes(tmp_path: Path, gam: DemoConnector) -> None:
    alerts, _ = A.evaluate([gam], END, A.load_rules(None))
    st = A.AlertState(tmp_path / "s" / "state.json")
    assert st.new(alerts) == alerts
    st.mark(alerts, f"{END}T08:00:00+00:00")
    again = A.AlertState(tmp_path / "s" / "state.json")
    assert again.new(alerts) == []
    (tmp_path / "bad.json").write_text("{not json")
    assert A.AlertState(tmp_path / "bad.json").sent == {}


# ----------------------------------------------------------------------------- delivery


def test_channels_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    assert A.Channels.from_env().available == []
    monkeypatch.setenv("OPENADS_SLACK_WEBHOOK_URL", "https://hooks.slack.com/services/T/B/X")
    monkeypatch.setenv("OPENADS_SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("OPENADS_ALERT_EMAIL_FROM", "alerts@example.test")
    monkeypatch.setenv("OPENADS_ALERT_EMAIL_TO", "ops@example.test, yield@example.test")
    ch = A.Channels.from_env()
    assert ch.available == ["slack", "email"] and len(ch.email_to) == 2


def test_slack_delivery_with_mock_transport() -> None:
    seen: list[dict[str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(json.loads(req.content))
        return httpx.Response(200, text="ok")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    ch = A.Channels(slack_webhook="https://hooks.slack.com/services/T/B/X")
    assert A.deliver("hello", "s", ["slack"], ch, slack_client=client) == {"slack": "sent"}
    assert seen == [{"text": "hello"}]

    bad = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(404, text="no")))
    out = A.deliver("x", "s", ["slack"], ch, slack_client=bad)
    assert out["slack"].startswith("failed: Slack returned 404")
    with pytest.raises(ValueError, match="Slack incoming webhook"):
        A.send_slack("https://evil.example/hook", "x", client)


class FakeSMTP:
    instances: list[FakeSMTP] = []  # noqa: RUF012

    def __init__(self, host: str, port: int) -> None:
        self.host, self.port, self.tls, self.login_as, self.msgs = host, port, False, None, []
        FakeSMTP.instances.append(self)

    def __enter__(self) -> FakeSMTP:
        return self

    def __exit__(self, *a: object) -> None:
        return None

    def starttls(self) -> None:
        self.tls = True

    def login(self, user: str, pw: str) -> None:
        self.login_as = user  # type: ignore[assignment]

    def send_message(self, msg: Any) -> None:
        self.msgs.append(msg)


def test_email_delivery_with_fake_smtp() -> None:
    ch = A.Channels(
        smtp_host="smtp.example.test",
        smtp_user="bot",
        smtp_password="test-only",
        email_from="alerts@example.test",
        email_to=("ops@example.test",),
    )
    out = A.deliver("*bold* text", "Subject line", ["email"], ch, smtp_factory=FakeSMTP)  # type: ignore[arg-type]
    assert out == {"email": "sent"}
    s = FakeSMTP.instances[-1]
    assert s.tls and s.login_as == "bot"
    assert s.msgs[0]["Subject"] == "Subject line" and "*" not in s.msgs[0].get_content()


def test_deliver_errors() -> None:
    with pytest.raises(ValueError, match="no alert channel"):
        A.deliver("x", "s", None, A.Channels())
    out = A.deliver("x", "s", ["slack", "email", "pager"], A.Channels())
    assert all(v.startswith("failed") for v in out.values())


# ----------------------------------------------------------------------------- refresh


def test_refresh_samples() -> None:
    w = DemoWorld(END)
    rt_ = R.analyse(R.read_test(REFRESH_SAMPLES["refresh_test.csv"](w)), "30-second refresh")
    c = rt_["comparisons"][0]
    assert c["verdict"] == "mixed" and c["page_rpm_change"] > 0.05
    assert c["viewability_change_pts"] < -0.05
    assert rt_["by_refresh"]["suggested_cap"] == "1"
    assert rt_["by_refresh"]["beyond_cap"]["share_of_revenue"] < 0.1
    assert rt_["verdict"].startswith("Mixed")
    assert len(rt_["checks_before_rollout"]) == 3
    ll = R.analyse(R.read_test(lazy_load_test_csv(w)), "lazy-load")
    assert ll["comparisons"][0]["verdict"] == "helps"
    assert (
        ll["groups"]["after"]["requests_per_page_view"]
        < ll["groups"]["before"]["requests_per_page_view"]
    )


def test_refresh_without_page_views_and_hurts() -> None:
    csv_text = (
        "Variant,Ad Requests,Impressions,Revenue\nControl,1000,900,9.00\nTest,1000,900,7.00\n"
    )
    out = R.analyse(R.read_test(csv_text))
    assert out["comparisons"][0]["verdict"] == "hurts"
    assert "request_rpm_change" in out["comparisons"][0]
    assert out["assumptions"] and "page views" in out["assumptions"][0]
    flat = R.analyse(R.read_test(csv_text.replace("7.00", "9.01")))
    assert flat["comparisons"][0]["verdict"] == "no clear effect"


def test_refresh_only_levels_and_errors() -> None:
    text = "refresh_count,impressions,revenue\n0,1000,2.0\n1,500,0.5\n"
    out = R.analyse(R.read_test(text))
    assert out["comparisons"] == [] and out["by_refresh"]["levels"][1]["ecpm_vs_first"] == 0.5
    with pytest.raises(R.ReportImportError):
        R.read_test("")
    with pytest.raises(R.ReportImportError, match="header"):
        R.read_test("a,b\n1,2\n")
    with pytest.raises(R.ReportImportError, match="group"):
        R.read_test("date,impressions,revenue\n2026-11-01,1,1\n")
    with pytest.raises(R.ReportImportError, match="missing"):
        R.read_test("group,impressions,page views\ncontrol,1,1\n")
    b, a = R.split_dates(date(2026, 11, 15), 10)
    assert (b[1] - b[0]).days == 6 and a[0] == date(2026, 11, 16)


# ----------------------------------------------------------------------------- tools


def test_tools_end_to_end(rt: Runtime, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rt.home = tmp_path
    f = tools(rt)
    ms = f["morning_summary"]()
    assert ms["day"] == END.isoformat() and ms["delivery"]["sent"] is False
    assert "Google Ad Exchange" in ms["slack_text"]
    wr = f["weekly_partner_review"](platform="springserve")
    assert "Fabrikam CTV" in wr["verdict"]
    assert f["publisher_scorecard"]()["platforms"][0]["month"] == "2026-11"
    assert f["publisher_scorecard"](month="2026-10")["platforms"][0]["month"] == "2026-10"
    assert f["publisher_scorecard"](month="this_month")["platforms"][0]["month"] == "2026-12"
    with pytest.raises(ValueError, match="month"):
        f["publisher_scorecard"](month="soon")

    sent: list[str] = []
    monkeypatch.setattr(A, "send_slack", lambda url, text, client=None: sent.append(text))
    monkeypatch.setenv("OPENADS_SLACK_WEBHOOK_URL", "https://hooks.slack.com/services/T/B/X")
    first = f["run_alerts"](send=True)
    assert first["alerts"] and first["delivery"]["delivery"] == {"slack": "sent"}
    second = f["run_alerts"](send=True)
    assert second["alerts"] == [] and second["already_sent"] == len(first["alerts"])
    assert second["delivery"]["reason"] == "nothing new to send"
    assert f["run_alerts"](include_already_sent=True)["alerts"]
    assert len(sent) == 1 and (tmp_path / "alerts_state.json").is_file()
    ms2 = f["morning_summary"](send=True, platform="gam")
    assert ms2["delivery"]["delivery"] == {"slack": "sent"} and len(sent) == 2


def test_refresh_tool(rt: Runtime) -> None:
    f = tools(rt)["refresh_impact"]
    assert f("demo:refresh_test")["comparisons"][0]["verdict"] == "mixed"
    assert f("demo:lazy_load_test")["verdict"].startswith("Lazy-load helps")
    out = f(ad_units=["acme-news/mobile/article_mid"], change_date="2026-11-20",
            page_views_before=1e6, page_views_after=1e6)  # fmt: skip
    assert out["windows"]["after"] == ["2026-11-21", "2026-12-04"]
    assert out["measure"].startswith("page RPM")
    noview = f(ad_units=["au-1004"], change_date="2026-11-20", days=7)
    assert noview["assumptions"][0].startswith("No page views")
    with pytest.raises(ValueError, match="unknown demo sample"):
        f("demo:nope")
    with pytest.raises(ValueError, match="pass a report"):
        f()
    with pytest.raises(ValueError, match="not enough days"):
        f(ad_units=["au-1004"], change_date="2026-12-01")
    with pytest.raises(ValueError, match="no delivery"):
        f(ad_units=["no-such-unit"], change_date="2026-11-01")


@pytest.mark.anyio
async def test_prompts_and_annotations(rt: Runtime) -> None:
    async with Client(build_server(PRODUCT, rt, "yield")) as client:
        names = {p.name for p in (await client.list_prompts()).prompts}
        assert {"morning_revenue_check", "weekly_partner_review"} <= names
        got = await client.get_prompt("morning_revenue_check")
        assert "morning_summary" in str(got.messages[0].content)
        t = {x.name: x for x in (await client.list_tools()).tools}
        ann = t["run_alerts"].annotations
        assert ann is not None and ann.open_world_hint and not ann.read_only_hint
        res = await client.call_tool("morning_summary", {"platform": "gam"})
        assert not res.is_error
    async with Client(build_server(PRODUCT, rt, "adops")) as client:
        names = {p.name for p in (await client.list_prompts()).prompts}
        assert "weekly_partner_review" not in names


def test_cli_morning_and_alerts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for k in ("OPENADS_MODE", "OPENADS_TEST_MODE"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("OPENADS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("OPENADS_DEMO_END_DATE", END.isoformat())
    monkeypatch.chdir(tmp_path)
    app = make_cli(PRODUCT)
    r = CliRunner().invoke(app, ["morning", "--platform", "gam"])
    assert r.exit_code == 0 and "Morning yield summary" in r.output
    r = CliRunner().invoke(app, ["alerts"])
    assert r.exit_code == 1 and "alert(s)" in r.output
    r = CliRunner().invoke(app, ["alerts", "--send"])
    assert r.exit_code != 0 and "no alert channel" in str(r.exception)
    bare = make_cli(replace(PRODUCT, shared_tools=False))
    r = CliRunner().invoke(bare, ["alerts"])
    assert r.exit_code != 0

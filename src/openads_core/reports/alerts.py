"""Alert rules: when a metric breaks its baseline (or a fixed line), tell Slack or email.

Rules come from a TOML file (``[[rule]]`` tables) or the built-in defaults. Evaluation is
read-only. Sending is opt-in and uses only credentials from the environment.
"""

from __future__ import annotations

import json
import os
import smtplib
import tomllib
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import httpx

from openads_core.analysis.baseline import weekday_baseline
from openads_core.connectors.base import Connector
from openads_core.model import Dimension, MetricRow
from openads_core.reports.data import Series, daily, rnd
from openads_core.tools.base import fmt_pct

METRICS = (
    "revenue",
    "requests",
    "impressions",
    "fill_rate",
    "ecpm",
    "rpm",
    "viewability_rate",
    "timeout_rate",
    "error_rate",
    "win_rate",
    "bid_rate",
    "pod_time_fill_rate",
)
RATES = {
    "fill_rate",
    "viewability_rate",
    "timeout_rate",
    "error_rate",
    "win_rate",
    "bid_rate",
    "pod_time_fill_rate",
}
CONDITIONS = ("baseline", "change", "below", "above")
DIRECTIONS = ("down", "up", "both")


@dataclass(frozen=True)
class Rule:
    name: str
    metric: str
    condition: str = "baseline"  # baseline (z-score) | change (vs last week) | below | above
    value: float = 3.0  # z for baseline, fraction for change, the line for below / above
    direction: str = "down"
    dimension: str | None = None
    filters: dict[str, list[str]] = field(default_factory=dict)
    platform: str = "all"
    min_share: float = 0.02  # skip slices under this share of usual revenue
    min_requests: float = 1000
    severity: str = "auto"  # auto | high | medium | low

    def __post_init__(self) -> None:
        if self.metric not in METRICS:
            raise ValueError(f"rule {self.name!r}: metric must be one of {', '.join(METRICS)}")
        if self.condition not in CONDITIONS:
            raise ValueError(f"rule {self.name!r}: condition must be one of {CONDITIONS}")
        if self.direction not in DIRECTIONS:
            raise ValueError(f"rule {self.name!r}: direction must be one of {DIRECTIONS}")
        if self.dimension is not None:
            Dimension(self.dimension)  # raises on an unknown name

    def describe(self) -> str:
        where = f" by {self.dimension}" if self.dimension else ""
        if self.condition == "baseline":
            what = f"{self.direction} {self.value:g}+ spreads from the usual weekday"
        elif self.condition == "change":
            what = f"{self.direction} {self.value * 100:.0f}%+ vs the same day last week"
        else:
            what = f"{self.condition} {self.value:g}"
        return f"{self.metric}{where}: {what}"


DEFAULT_RULES: tuple[Rule, ...] = (
    Rule("revenue_below_baseline", "revenue"),
    Rule("requests_below_baseline", "requests"),
    Rule("fill_below_baseline", "fill_rate"),
    Rule("partner_revenue_below_baseline", "revenue", dimension="demand_partner"),
    Rule(
        "partner_revenue_down_vs_last_week", "revenue", "change", 0.30, dimension="demand_partner"
    ),
    Rule("site_revenue_below_baseline", "revenue", dimension="site"),
    Rule("partner_timeouts_high", "timeout_rate", "above", 0.08, "up", dimension="demand_partner"),
    Rule("partner_errors_high", "error_rate", "above", 0.15, "up", dimension="demand_partner"),
)


def load_rules(source: str | None) -> list[Rule]:
    """TOML text or a path to a TOML file with ``[[rule]]`` tables; None → the defaults."""
    if not source or not source.strip():
        env = os.environ.get("OPENADS_ALERT_RULES", "").strip()
        if not env:
            return list(DEFAULT_RULES)
        source = env
    text = source
    if "\n" not in source and Path(source).expanduser().is_file():
        text = Path(source).expanduser().read_text(encoding="utf-8")
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"alert rules are not valid TOML: {exc}") from exc
    raw = data.get("rule") or data.get("rules") or []
    if not raw:
        raise ValueError("no [[rule]] tables in the alert rules")
    rules = []
    for i, r in enumerate(raw):
        try:
            rules.append(Rule(**{"name": f"rule_{i + 1}", **r}))
        except TypeError as exc:
            raise ValueError(f"rule {i + 1}: {exc}") from exc
    return rules


@dataclass
class Alert:
    rule: str
    platform: str
    account: str
    scope: dict[str, str]
    metric: str
    actual: float | None
    reference: float | None  # usual value, last week's, or the line
    reference_kind: str
    change: float | None
    z: float | None
    severity: str
    day: str
    message: str

    @property
    def key(self) -> str:
        scope = ",".join(f"{k}={v}" for k, v in sorted(self.scope.items())) or "total"
        return f"{self.day}|{self.rule}|{self.platform}|{scope}"

    def as_dict(self) -> dict[str, Any]:
        return {**asdict(self), "key": self.key}


def _fmt(metric: str, x: float | None, cur: str) -> str:
    if x is None:
        return "n/a"
    if metric in RATES:
        return f"{x * 100:.1f}%"
    if metric in ("revenue", "ecpm", "rpm"):
        return f"{x:,.2f} {cur}"
    return f"{x:,.0f}"


def _breaks(rule: Rule, change: float | None, z: float | None, actual: float | None) -> bool:
    if rule.condition in ("below", "above"):
        if actual is None:
            return False
        return actual < rule.value if rule.condition == "below" else actual > rule.value
    x = z if rule.condition == "baseline" else change
    if x is None:
        return False
    if rule.direction == "down":
        return x <= -rule.value
    if rule.direction == "up":
        return x >= rule.value
    return abs(x) >= rule.value


def evaluate(
    connectors: list[Connector],
    day: date,
    rules: list[Rule],
    fetch: Callable[[Connector, date, date, list[Dimension]], Series] | None = None,
) -> tuple[list[Alert], int]:
    """Check every rule on ``day``. Returns (alerts, number of slices checked)."""
    fetch = fetch or (lambda c, s, e, d: daily(c, s, e, d))
    cache: dict[tuple[str, tuple[str, ...]], Series] = {}
    alerts: list[Alert] = []
    checked = 0
    for c in connectors:
        cur = c.currency
        for rule in rules:
            if rule.platform not in ("all", c.platform.value):
                continue
            dims = [Dimension(rule.dimension)] if rule.dimension else []
            ck = (c.platform.value, tuple(d.value for d in dims))
            if ck not in cache:
                cache[ck] = fetch(c, day - timedelta(days=28), day, dims)
            series = cache[ck]
            total_usual = sum(
                weekday_baseline(_rev(v), day).expected or 0.0 for v in series.values()
            )
            for key, by_day in series.items():
                scope = {d.value: v for d, v in zip(dims, key, strict=True)}
                if any(scope.get(k) not in vals for k, vals in rule.filters.items()):
                    continue
                usual_rev = weekday_baseline(_rev(by_day), day).expected or 0.0
                if dims and total_usual and usual_rev / total_usual < rule.min_share:
                    continue
                today = by_day.get(day)
                if today is None:
                    continue
                if rule.metric != "requests" and today.requests < rule.min_requests:
                    continue
                checked += 1
                a = alert_for(rule, c, cur, day, scope, by_day, today)
                if a:
                    alerts.append(a)
    order = {"high": 0, "medium": 1, "low": 2}
    alerts.sort(key=lambda a: (order[a.severity], a.z if a.z is not None else 0))
    return alerts, checked


def _rev(by_day: dict[date, MetricRow]) -> dict[date, float | None]:
    return {d: r.revenue.amount for d, r in by_day.items()}


def alert_for(
    rule: Rule,
    c: Connector,
    cur: str,
    day: date,
    scope: dict[str, str],
    by_day: dict[date, MetricRow],
    today: MetricRow,
) -> Alert | None:
    actual = getattr(today, rule.metric) if rule.metric != "revenue" else today.revenue.amount
    b = weekday_baseline({d: r.measure(rule.metric) for d, r in by_day.items()}, day)
    lw = by_day.get(day - timedelta(days=7))
    last = None if lw is None else lw.measure(rule.metric)
    change_lw = None if not last or actual is None else actual / last - 1
    if rule.condition == "baseline":
        if b.history_days < 2:
            return None
        ref, kind, change, z = b.expected, f"usual {day:%A}", b.change, b.z
    elif rule.condition == "change":
        ref, kind, change, z = last, f"last {day:%A}", change_lw, b.z
    else:
        ref, kind, change, z = rule.value, "line", None, b.z
    if not _breaks(rule, change, z, actual):
        return None
    sev = rule.severity
    if sev == "auto":
        big = (z is not None and abs(z) >= 5) or (change is not None and abs(change) >= 0.3)
        far = (
            rule.condition in ("above", "below")
            and actual is not None
            and rule.value > 0
            and (actual >= 1.5 * rule.value or actual <= rule.value / 1.5)
        )
        sev = "high" if big or far else "medium"
    where = ", ".join(f"{k}={v}" for k, v in scope.items()) or "total"
    if change is not None and rule.metric in RATES and actual is not None and ref is not None:
        move = f"{(actual - ref) * 100:+.1f} pts vs the {kind}"
    elif change is not None:
        move = f"{fmt_pct(change)} vs the {kind}"
    else:
        side = "above" if rule.condition == "above" else "below"
        move = f"{side} the {_fmt(rule.metric, ref, cur)} line"
    usual = (
        f", usual {_fmt(rule.metric, b.expected, cur)}"
        if rule.condition != "baseline" and b.expected is not None
        else ""
    )
    zs = f", z {z:+.1f}" if z is not None and rule.condition == "baseline" else ""
    msg = (
        f"[{sev}] {c.platform.value} · {where}: {rule.metric} {_fmt(rule.metric, actual, cur)} "
        f"({move}{usual}{zs})"
    )
    return Alert(
        rule=rule.name,
        platform=c.platform.value,
        account=c.account_id,
        scope=scope,
        metric=rule.metric,
        actual=rnd(actual),
        reference=rnd(ref),
        reference_kind=kind,
        change=rnd(change),
        z=rnd(z, 1),
        severity=sev,
        day=day.isoformat(),
        message=msg,
    )


def render(day: date, alerts: list[Alert], title: str = "OpenAds yield alerts") -> str:
    if not alerts:
        return f"*{title} – {day}*\nNo alerts: every rule within range."
    lines = [f"*{title} – {day:%a} {day}* · {len(alerts)} alert(s)"]
    lines += [f"• {a.message}" for a in alerts]
    lines.append("Next: run diagnose_revenue_drop or detect_anomalies on the slice for the cause.")
    return "\n".join(lines)


# ----------------------------------------------------------------------------- delivery


@dataclass(frozen=True)
class Channels:
    slack_webhook: str | None = None
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: str | None = None
    email_from: str | None = None
    email_to: tuple[str, ...] = ()

    @classmethod
    def from_env(cls) -> Channels:
        e = os.environ.get
        to = tuple(x.strip() for x in (e("OPENADS_ALERT_EMAIL_TO") or "").split(",") if x.strip())
        return cls(
            slack_webhook=(e("OPENADS_SLACK_WEBHOOK_URL") or "").strip() or None,
            smtp_host=(e("OPENADS_SMTP_HOST") or "").strip() or None,
            smtp_port=int(e("OPENADS_SMTP_PORT") or 587),
            smtp_user=(e("OPENADS_SMTP_USER") or "").strip() or None,
            smtp_password=e("OPENADS_SMTP_PASSWORD") or None,
            email_from=(e("OPENADS_ALERT_EMAIL_FROM") or "").strip() or None,
            email_to=to,
        )

    @property
    def available(self) -> list[str]:
        out = []
        if self.slack_webhook:
            out.append("slack")
        if self.smtp_host and self.email_to and (self.email_from or self.smtp_user):
            out.append("email")
        return out


SLACK_PREFIXES = ("https://hooks.slack.com/", "https://hooks.slack-gov.com/")


def send_slack(url: str, text: str, client: httpx.Client | None = None) -> None:
    if not url.startswith(SLACK_PREFIXES):
        raise ValueError("OPENADS_SLACK_WEBHOOK_URL must be a Slack incoming webhook URL")
    own = client is None
    client = client or httpx.Client(timeout=10)
    try:
        r = client.post(url, json={"text": text})
        if r.status_code != 200:
            raise RuntimeError(f"Slack returned {r.status_code}: {r.text[:200]}")
    finally:
        if own:
            client.close()


def send_email(
    ch: Channels,
    subject: str,
    text: str,
    smtp_factory: Callable[[str, int], smtplib.SMTP] | None = None,
) -> None:
    if not ch.smtp_host or not ch.email_to:
        raise ValueError("email needs OPENADS_SMTP_HOST and OPENADS_ALERT_EMAIL_TO")
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = ch.email_from or ch.smtp_user or ""
    msg["To"] = ", ".join(ch.email_to)
    msg.set_content(text.replace("*", ""))
    if smtp_factory is None:
        smtp_factory = smtplib.SMTP_SSL if ch.smtp_port == 465 else smtplib.SMTP
    with smtp_factory(ch.smtp_host, ch.smtp_port) as s:
        if ch.smtp_port != 465:
            s.starttls()
        if ch.smtp_user and ch.smtp_password:
            s.login(ch.smtp_user, ch.smtp_password)
        s.send_message(msg)


def deliver(
    text: str,
    subject: str,
    channels: list[str] | None,
    ch: Channels | None = None,
    slack_client: httpx.Client | None = None,
    smtp_factory: Callable[[str, int], smtplib.SMTP] | None = None,
) -> dict[str, str]:
    """Send ``text`` to each channel; returns {channel: "sent" | error}."""
    ch = ch or Channels.from_env()
    want = channels or ch.available
    if not want:
        raise ValueError(
            "no alert channel is set up: set OPENADS_SLACK_WEBHOOK_URL, or OPENADS_SMTP_HOST, "
            "OPENADS_ALERT_EMAIL_FROM and OPENADS_ALERT_EMAIL_TO (see .env.example)"
        )
    out: dict[str, str] = {}
    for name in want:
        try:
            if name == "slack":
                if not ch.slack_webhook:
                    raise ValueError("OPENADS_SLACK_WEBHOOK_URL is not set")
                send_slack(ch.slack_webhook, text, slack_client)
            elif name == "email":
                send_email(ch, subject, text, smtp_factory)
            else:
                raise ValueError(f"unknown channel {name!r}; use slack or email")
            out[name] = "sent"
        except Exception as exc:  # report per channel; one failure must not hide the other
            out[name] = f"failed: {exc}"
    return out


# ----------------------------------------------------------------------------- dedupe state


class AlertState:
    """Keys of alerts already sent, so a cron job does not repeat them. ``path=None`` = memory."""

    def __init__(self, path: Path | None) -> None:
        self.path = path
        self.sent: dict[str, str] = {}
        if path and path.is_file():
            try:
                self.sent = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self.sent = {}

    def new(self, alerts: list[Alert]) -> list[Alert]:
        return [a for a in alerts if a.key not in self.sent]

    def mark(self, alerts: list[Alert], when: str) -> None:
        for a in alerts:
            self.sent[a.key] = when
        # keep 60 days of keys
        cutoff = (date.fromisoformat(when[:10]) - timedelta(days=60)).isoformat()
        self.sent = {k: v for k, v in self.sent.items() if k[:10] >= cutoff}
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.sent, indent=1), encoding="utf-8")

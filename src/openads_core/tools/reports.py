"""P0.7 Yield Reports and Alerts: morning summary, weekly partner review, monthly publisher
scorecard, alerts to Slack or email, and the ad refresh / lazy-load impact view."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from openads_core.connectors.base import Connector, ConnectorError
from openads_core.model import Dimension
from openads_core.reports import alerts as A
from openads_core.reports import refresh as R
from openads_core.reports.data import window
from openads_core.reports.review import partner_review, publisher_scorecard
from openads_core.reports.summary import platform_summary, slack_text
from openads_core.runtime import Runtime
from openads_core.tools.base import ToolSpec, resolve_range

SEND_HELP = (
    "send: post the result to the configured channels (Slack incoming webhook and / or email, "
    "from OPENADS_SLACK_WEBHOOK_URL and OPENADS_SMTP_* in the environment). Off by default: "
    "show the user the text first and only send when they ask.\n"
    "        channels: limit to 'slack' and / or 'email' (default: every configured channel)."
)


def _day(rt: Runtime, day: str | None) -> date:
    return resolve_range(rt, day or "yesterday", None)[0]


def _send(text: str, subject: str, send: bool, channels: list[str] | None) -> dict[str, Any]:
    if not send:
        configured = A.Channels.from_env().available
        return {
            "sent": False,
            "configured_channels": configured,
            "how_to_send": "call again with send=true"
            if configured
            else "set OPENADS_SLACK_WEBHOOK_URL or the OPENADS_SMTP_* variables, then send=true",
        }
    return {"sent": True, "delivery": A.deliver(text, subject, channels)}


def _platforms(rt: Runtime, platform: str) -> list[Connector]:
    return rt.select("all" if platform == "auto" else platform)


def build(rt: Runtime) -> list[ToolSpec]:
    def morning_summary(
        day: str | None = None,
        platform: str = "all",
        top: int = 5,
        send: bool = False,
        channels: list[str] | None = None,
    ) -> dict[str, Any]:
        """Morning yield summary: yesterday vs the same weekday last week and vs the usual
        weekday, the revenue bridge (requests, fill, eCPM), top movers by site, ad unit, demand
        partner and device, the partner mix shift, anything outside its normal range, and a
        Slack-ready text.

        day: "yesterday" (default) or YYYY-MM-DD.
        platform: gam, springserve or all.
        top: movers to list each way.
        {send_help}
        """
        target = _day(rt, day)
        parts = [platform_summary(c, target, top) for c in rt.select(platform)]
        text = slack_text(target, parts)
        return {
            "verdict": " ".join(p["verdict"] for p in parts),
            "day": target.isoformat(),
            "platforms": parts,
            "slack_text": text,
            "delivery": _send(text, f"Morning yield summary {target}", send, channels),
            "assumptions": [
                "'Last week' is the same weekday 7 days earlier; 'usual' is the mean of the same "
                "weekday over the previous 4 weeks.",
                "Demand-partner rows count demand requests, so their fill is per partner.",
            ],
        }

    def weekly_partner_review(end_date: str | None = None, platform: str = "all") -> dict[str, Any]:
        """Weekly demand-partner review: per partner, the last 7 days vs the 7 before: revenue,
        share, eCPM, fill, bid, win, timeout and error rates, a daily revenue trend, flags
        (revenue or share down, eCPM down, timeouts or errors high, low win rate, went dark)
        and one action per flag.

        end_date: the last day of the week (default yesterday).
        """
        end = _day(rt, end_date)
        parts = [partner_review(c, end) for c in rt.select(platform)]
        return {
            "verdict": " ".join(p["verdict"] for p in parts),
            "platforms": parts,
        }

    def publisher_scorecard_tool(month: str | None = None, platform: str = "all") -> dict[str, Any]:
        """Monthly publisher scorecard: per site, the month vs the month before: revenue (per
        day), share, fill, eCPM, RPM, viewability, top partners and concentration, with a grade
        A–F and what moved it.

        month: YYYY-MM, "last_month" (default) or "this_month".
        """
        m = (month or "last_month").strip().lower()
        if m in ("last_month", "this_month"):
            first = resolve_range(rt, m, None)[0]
        else:
            try:
                first = date.fromisoformat(f"{m[:7]}-01")
            except ValueError as exc:
                raise ValueError("month must be YYYY-MM, last_month or this_month") from exc
        parts = [publisher_scorecard(c, first) for c in rt.select(platform)]
        return {"verdict": " ".join(p["verdict"] for p in parts), "platforms": parts}

    def run_alerts(
        day: str | None = None,
        rules: str | None = None,
        platform: str = "all",
        send: bool = False,
        channels: list[str] | None = None,
        include_already_sent: bool = False,
    ) -> dict[str, Any]:
        """Check alert rules on one day: a metric that breaks its weekday baseline, moves too
        far from last week, or crosses a fixed line, per account or per site / partner / ad
        unit. Returns the alerts and the message; can send it to Slack or email.

        day: "yesterday" (default) or YYYY-MM-DD.
        rules: TOML text or a file path with [[rule]] tables (name, metric, condition =
          baseline | change | below | above, value, direction = down | up | both, dimension,
          filters, platform, min_share, min_requests, severity). Default: built-in rules
          (revenue, requests and fill below baseline; partner and site revenue; partner
          timeouts and VAST errors).
        include_already_sent: also return alerts already sent for this day.
        {send_help}
        """
        target = _day(rt, day)
        rule_list = A.load_rules(rules)
        found, checked = A.evaluate(rt.select(platform), target, rule_list)
        state = A.AlertState(rt.home / "alerts_state.json" if rt.home else None)
        fresh = found if include_already_sent else state.new(found)
        text = A.render(target, fresh)
        delivery: dict[str, Any]
        if send and not fresh:
            delivery = {"sent": False, "reason": "nothing new to send"}
        else:
            delivery = _send(
                text, f"[OpenAds] {len(fresh)} yield alert(s) {target}", send, channels
            )
        if send and fresh and any(v == "sent" for v in delivery.get("delivery", {}).values()):
            state.mark(fresh, datetime.now(ZoneInfo("UTC")).isoformat())
        if fresh:
            high = sum(a.severity == "high" for a in fresh)
            verdict = (
                f"{len(fresh)} alert(s) on {target} ({high} high) from {len(rule_list)} rule(s) "
                f"over {checked} slice(s). First: {fresh[0].message}"
            )
        else:
            verdict = (
                f"No alerts on {target}: {checked} slice(s) within range for "
                f"{len(rule_list)} rule(s)."
            )
        return {
            "verdict": verdict,
            "day": target.isoformat(),
            "alerts": [a.as_dict() for a in fresh],
            "already_sent": len(found) - len(fresh),
            "rules": [r.describe() for r in rule_list],
            "message": text,
            "delivery": delivery,
        }

    def refresh_impact(
        report: str | None = None,
        ad_units: list[str] | None = None,
        change_date: str | None = None,
        days: int = 14,
        platform: str = "auto",
        page_views_before: float | None = None,
        page_views_after: float | None = None,
        change_label: str | None = None,
    ) -> dict[str, Any]:
        """Did ad refresh or lazy-load help the page? Judges on page RPM (revenue ÷ page views
        × 1,000) with viewability, impressions per page view and eCPM, against a control group
        or the period before. Verdict helps / mixed / hurts, a per-refresh breakdown with a
        suggested cap, and the checks to do before rolling out.

        Two ways in:
        - report: CSV text or path (or demo:refresh_test, demo:lazy_load_test) with a group or
          period column (control / test, before / after) and / or a refresh_count column, plus
          impressions, revenue, and ideally page_views, ad_requests, measurable and viewable
          impressions, clicks.
        - ad_units + change_date: compare equal whole weeks before and after the change from
          the ad server (lazy-load or a refresh change on those units). Page views are not in
          ad-server data: pass page_views_before / page_views_after from analytics, otherwise
          revenue per 1,000 ad requests is used and flagged.
        days: length of each window for the ad-server comparison (rounded to whole weeks).
        """
        label = change_label
        if report:
            text = report.strip()
            if text.lower().startswith("demo:"):
                from openads_core.connectors.demo.samples import REFRESH_SAMPLES

                key = text[5:].strip()
                key = key if key.endswith(".csv") else f"{key}.csv"
                if key not in REFRESH_SAMPLES:
                    raise ValueError(f"unknown demo sample; use one of {sorted(REFRESH_SAMPLES)}")
                demo = [c for c in rt.connectors if c.is_demo]
                world = getattr(demo[0], "world", None) if demo else None
                if world is None:
                    raise ConnectorError("demo samples need demo mode; pass your own report")
                text = REFRESH_SAMPLES[key](world)
                label = label or ("lazy-load" if "lazy" in key else "30-second refresh")
            out = R.analyse(R.read_test(text), label or "the change")
            if report.strip().lower().startswith("demo:"):
                out["assumptions"].append("Demo sample: synthetic data.")
            return out
        if not ad_units or not change_date:
            raise ValueError("pass a report, or ad_units and change_date")
        change = date.fromisoformat(change_date)
        before, after = R.split_dates(change, days)
        if after[1] >= rt.today():
            raise ValueError(
                f"not enough days after {change}: the after window ends {after[1]}; use a "
                f"smaller 'days' or wait"
            )
        conns = _platforms(rt, platform)
        sums: dict[str, dict[str, float]] = {}
        used = None
        for c in conns:
            from openads_core.reports.data import daily

            series = daily(c, before[0], after[1], [], {Dimension.AD_UNIT: ad_units})
            rows = series.get((), {})
            if not rows or not any(r.impressions for r in rows.values()):
                continue
            used = c
            for name, (s, e) in (("before", before), ("after", after)):
                w = window(rows, s, e, c.currency)
                sums[name] = {
                    "requests": w.requests,
                    "impressions": w.impressions,
                    "revenue": w.revenue.amount,
                    "measurable": w.measurable_impressions,
                    "viewable": w.viewable_impressions,
                    "clicks": w.clicks,
                }
            break
        if used is None:
            raise ValueError(f"no delivery for ad units {ad_units} around {change}")
        pv = (
            (page_views_before, page_views_after)
            if page_views_before and page_views_after
            else None
        )
        out = R.analyse(R.lazy_load_table(sums["before"], sums["after"], pv), label or "the change")
        out["windows"] = {
            "before": [before[0].isoformat(), before[1].isoformat()],
            "after": [after[0].isoformat(), after[1].isoformat()],
            "change_day_skipped": change.isoformat(),
        }
        out["source"] = f"{used.platform.value} {used.account_id}, ad units {ad_units}"
        out["assumptions"].append(
            "Before / after on the same weekdays; anything else that changed in those weeks "
            "(demand, seasonality, other settings) is mixed in. A control is better."
        )
        return out

    for fn in (morning_summary, run_alerts):
        fn.__doc__ = (fn.__doc__ or "").replace("{send_help}", SEND_HELP)
    return [
        ToolSpec(
            "morning_summary",
            morning_summary,
            ("yield", "troubleshoot", "adops"),
            title="Morning yield summary",
            sends=True,
        ),
        ToolSpec(
            "weekly_partner_review",
            weekly_partner_review,
            ("yield",),
            title="Weekly demand-partner review",
        ),
        ToolSpec(
            "publisher_scorecard",
            publisher_scorecard_tool,
            ("yield",),
            title="Monthly publisher scorecard",
        ),
        ToolSpec(
            "run_alerts",
            run_alerts,
            ("yield", "troubleshoot"),
            title="Yield alerts (Slack / email)",
            sends=True,
        ),
        ToolSpec(
            "refresh_impact",
            refresh_impact,
            ("yield",),
            title="Ad refresh and lazy-load impact",
        ),
    ]

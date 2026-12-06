"""The escalation note: aligned counts, the isolated gap, reproducible steps, checks done, unknowns.

Follows the handoff in "When two ad reports disagree": send aligned daily reports, the affected
IDs, the first affected date, a test URL, the checks already completed, and what is still unknown.
"""

from __future__ import annotations

from typing import Any


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{x * 100:+.1f}%"


def escalation_note(
    *,
    entity: dict[str, Any],
    partner_label: str,
    period: tuple[str, str],
    timezone: str,
    total: dict[str, Any],
    daily: list[dict[str, Any]],
    slices: list[dict[str, Any]],
    hints: list[dict[str, Any]],
    checks_done: list[str],
    platform: str,
) -> str:
    top = hints[0] if hints else None
    first_bad = next(
        (d["date"] for d in daily if d["status"] in ("partner lower", "partner higher")), None
    )
    onset = next((h["details"]["onset"] for h in hints if h["cause"] == "sudden_change"), None)
    lines = [
        f"Subject: Delivery discrepancy – {entity['name']} ({entity['id']}) – "
        f"{_pct(total['gap'])} vs {partner_label}",
        "",
        "Hi team,",
        "",
        f"For {period[0]} to {period[1]} ({timezone}), our {platform} ad server counts "
        f"{total['ad_server']:,} impressions for {entity['name']} ({entity['id']}) and "
        f"{partner_label} "
        f"counts {total['partner']:,}: a gap of {_pct(total['gap'])} with the ad server as the "
        "denominator.",
        "",
        "**Where the gap is**",
    ]
    if slices:
        for s in slices[:5]:
            lines.append(
                f"- {s['slice']}: {s['ad_server']:,} vs {s['partner']:,} ({_pct(s['gap'])})"
            )
    else:
        lines.append("- The gap is spread evenly; no single device, country or day stands out.")
    lines.append(
        f"- First day over the threshold: {onset or first_bad or 'none (only the total is over)'}"
    )
    lines += ["", "**Most likely cause**"]
    if top:
        lines += [
            f"{top['label']} ({top['confidence']} confidence). {top['evidence']}",
            "",
            f"Suggested check: {top['how_to_check']}",
        ]
        for h in hints[1:3]:
            lines.append(f"- Also possible: {h['label']} – {h['evidence']}")
    else:
        lines.append("No pattern stands out; the gap needs a live trace (steps below).")
    lines += [
        "",
        "**Checks already done**",
        *[f"- {c}" for c in checks_done],
        "",
        "**To reproduce**",
        f"1. Pull the {platform} report for {entity['id']} by day ({timezone}) for {period[0]} – "
        f"{period[1]}.",
        f"2. Pull {partner_label}'s report for the same dates, in the same time zone if possible.",
        "3. Compare the daily rows below; the gap should match.",
        "4. Load the ad on a live page or test device and record the ad-server impression call and "
        "the partner's impression pixel / SDK event (a HAR file or a Charles session for apps).",
        "",
        "**Aligned daily counts**",
        "",
        "| Date | Ad server | Partner | Gap |",
        "| --- | ---: | ---: | ---: |",
    ]
    for d in daily:
        lines.append(f"| {d['date']} | {d['ad_server']:,} | {d['partner']:,} | {_pct(d['gap'])} |")
    lines += [
        "",
        "**Still unknown**",
        f"- Which event {partner_label} counts as an impression (served, rendered, viewable, "
        "IVT-filtered).",
        f"- {partner_label}'s reporting time zone, if not stated in its report.",
        "- A live test URL or device capture: attach one before sending.",
        "",
        "Could you confirm your counting method and check the slice above on your side? "
        "Happy to share the raw exports.",
    ]
    return "\n".join(lines)

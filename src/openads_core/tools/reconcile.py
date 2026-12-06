"""P0.2 Discrepancy Reconciler tools: reconcile a partner report with the ad server, and the
monthly billing view with clawback risk."""

from __future__ import annotations

from typing import Any

from openads_core.connectors.base import Connector, ConnectorError
from openads_core.reconcile.engine import (
    AdServerSide,
    Prepared,
    from_connector,
    from_export,
    prepare,
)
from openads_core.reconcile.engine import reconcile as run_reconcile
from openads_core.reconcile.engine import reconcile_billing as run_billing
from openads_core.reconcile.importer import read_partner_report
from openads_core.runtime import Runtime
from openads_core.tools.base import ToolSpec, resolve_range

DEMO_LABELS = {
    "dsp_report.csv": "the DSP",
    "ssp_partner_report.csv": "Bluefin Exchange",
    "verification_report.csv": "the verification vendor",
}

REPORT_HELP = (
    "report: the partner's report as CSV/TSV text, a path to a .csv file, or demo:<sample> "
    "(demo:dsp_report for GAM; demo:ssp_partner_report or demo:verification_report for "
    "SpringServe). "
    "Columns are found by common names: date, line item / deal / campaign ID or name, device, "
    "country, "
    "impressions (net preferred over gross), IVT, viewable, clicks, spend."
)


def _load(rt: Runtime, report: str, platform: str) -> tuple[str, str | None, list[Connector]]:
    """Return (csv text, demo sample name or None, candidate connectors)."""
    conns = rt.select(platform if platform != "auto" else "all")
    text = report.strip()
    if text.lower().startswith("demo:"):
        from openads_core.connectors.demo.samples import SAMPLES, sample

        name = text[5:].strip()
        key = name if name.endswith(".csv") else f"{name}.csv"
        if key not in SAMPLES:
            raise ValueError(f"unknown demo sample {name!r}; use one of {sorted(SAMPLES)}")
        demo = [c for c in conns if c.is_demo]
        if not demo:
            raise ConnectorError("demo samples need demo mode; pass your own report instead")
        if platform == "auto":
            want = "gam" if key == "dsp_report.csv" else "springserve"
            demo = [c for c in demo if c.platform.value == want] or demo
        world = getattr(demo[0], "world", None)
        if world is None:
            raise ConnectorError("this demo connector has no sample data")
        return sample(world, key), key, demo
    return text, None, conns


def _prepare(
    rt: Runtime,
    report: str,
    platform: str,
    start_date: str | None,
    end_date: str | None,
    item: str | None,
    ad_server_report: str | None,
) -> tuple[Prepared, str | None]:
    text, sample_name, conns = _load(rt, report, platform)
    table = read_partner_report(text)
    start = end = None
    if start_date or end_date:
        start, end = resolve_range(rt, start_date, end_date)
    if ad_server_report:
        return prepare(table, from_export(ad_server_report), start, end, item), sample_name
    best: tuple[int, Prepared] | None = None
    errors = []
    for c in conns:
        side: AdServerSide = from_connector(c)
        try:
            p = prepare(table, side, start, end, item)
        except ValueError as exc:
            errors.append(f"{c.platform.value}: {exc}")
            continue
        n = len(p.matches)
        if best is None or n > best[0]:
            best = (n, p)
    if best is None:
        raise ValueError("; ".join(errors) or "no connector to compare with")
    return best[1], sample_name


def build(rt: Runtime) -> list[ToolSpec]:
    def reconcile_delivery(
        report: str,
        platform: str = "auto",
        start_date: str | None = None,
        end_date: str | None = None,
        threshold: float = 0.10,
        min_impressions: float = 1000,
        item: str | None = None,
        partner_name: str | None = None,
        ad_server_report: str | None = None,
    ) -> dict[str, Any]:
        """Reconcile a DSP, SSP or third-party (CM360, IAS, DV) report with the ad server.

        Matches the partner's line items / deals / tags to GAM or SpringServe by ID or fuzzy name,
        measures the gap per item, day, device and country against a threshold, gives likely
        causes (time zone, served vs rendered, IVT filtering, viewability, a sudden change, geo,
        pricing, missing days) and writes an escalation note for the worst item.

        {report_help}
        platform: gam, springserve, or auto (the one that matches most rows).
        start_date / end_date: limit the comparison (default: the dates in the report).
        threshold: flag gaps above this fraction (0.10 = 10%).
        min_impressions: ignore slices smaller than this (per day: this ÷ 30).
        item: only this line item / deal / tag (ID or name).
        partner_name: how to call the partner in the note (e.g. "Northwind DSP").
        ad_server_report: optional ad-server export (CSV text or path) to use instead of the live
            or demo connector.
        """
        p, sample_name = _prepare(
            rt, report, platform, start_date, end_date, item, ad_server_report
        )
        label = partner_name or (DEMO_LABELS.get(sample_name or "") or "the partner")
        out = run_reconcile(
            p, threshold=threshold, min_impressions=min_impressions, partner_label=label
        )
        if sample_name:
            out["assumptions"].append(
                f"Demo sample {sample_name}: synthetic data with planted discrepancies."
            )
        return out

    def reconcile_billing(
        report: str,
        platform: str = "auto",
        terms: str = "ad_server_within_tolerance",
        tolerance: float = 0.10,
        start_date: str | None = None,
        end_date: str | None = None,
        ad_server_report: str | None = None,
    ) -> dict[str, Any]:
        """Monthly billing view from a partner report: per partner and month, ad-server vs partner
        counts and revenue, what the partner should pay under the terms, and the clawback risk.

        {report_help}
        terms: ad_server (pay on our numbers), partner (on theirs), lower (whichever is lower), or
            ad_server_within_tolerance (ours while the gap is within tolerance, theirs above it).
        tolerance: the agreed discrepancy tolerance (0.10 = 10%).
        """
        p, sample_name = _prepare(
            rt, report, platform, start_date, end_date, None, ad_server_report
        )
        out = run_billing(p, terms=terms, tolerance=tolerance)
        if sample_name:
            out["assumptions"].append(
                f"Demo sample {sample_name}: synthetic data with planted discrepancies."
            )
        return out

    for fn in (reconcile_delivery, reconcile_billing):
        fn.__doc__ = (fn.__doc__ or "").replace("{report_help}", REPORT_HELP)
    return [
        ToolSpec(
            "reconcile_delivery",
            reconcile_delivery,
            ("adops", "troubleshoot", "yield"),
            title="Reconcile a partner report with the ad server",
        ),
        ToolSpec(
            "reconcile_billing",
            reconcile_billing,
            ("adops", "yield"),
            title="Billing view and clawback risk from a partner report",
        ),
    ]

"""Run a reconciliation: partner report + ad-server side → gaps, causes, billing and the note."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any

from openads_core.connectors.base import Connector
from openads_core.model import Dimension, EntityType, ReportQuery
from openads_core.reconcile import causes as C
from openads_core.reconcile.billing import billing
from openads_core.reconcile.compare import Cell, Key, Ledger, flagged, rollup, status
from openads_core.reconcile.escalation import escalation_note
from openads_core.reconcile.importer import PartnerTable, read_partner_report
from openads_core.reconcile.match import Matcher, Target

DIMS = ("date", "device", "country")
DEMAND_TYPES = {
    EntityType.LINE_ITEM: Dimension.DEMAND,
    EntityType.DEMAND_TAG: Dimension.DEMAND,
    EntityType.DEAL: Dimension.DEMAND,
    EntityType.ORDER: Dimension.ORDER,
    EntityType.CAMPAIGN: Dimension.ORDER,
}


@dataclass
class OurRow:
    entity: str
    day: date | None
    device: str | None
    country: str | None
    impressions: float
    revenue: float = 0.0
    viewable: float = 0.0
    measurable: float = 0.0
    clicks: float = 0.0


@dataclass
class AdServerSide:
    """The ad-server half of a reconciliation, from a live/demo connector or a CSV export."""

    platform: str
    account: str
    timezone: str
    currency: str
    targets: list[Target]
    fetch: Callable[[list[Target], date | None, date | None, tuple[str, ...]], list[OurRow]]
    changes: Callable[[str, date, date], list[dict[str, Any]]] = lambda _id, _s, _e: []
    notes: list[str] = field(default_factory=list)


# ----------------------------------------------------------------------------- sources


def from_connector(c: Connector) -> AdServerSide:
    ents = [e for t in DEMAND_TYPES for e in c.entities(t)]
    by_id = {e.id: e for e in c.entities()}

    def group(e: Any) -> str:
        a = e.attributes
        if a.get("advertiser"):
            return str(a["advertiser"])
        partner = a.get("demand_partner")
        if partner and partner.lower() not in ("direct", "house"):
            return str(partner)
        parent = by_id.get(e.parent_id or "")
        return parent.name if parent else e.name

    targets = [Target(e.id, e.name, e.type.value, group(e)) for e in ents]
    kind = {e.id: DEMAND_TYPES[e.type] for e in ents}

    def fetch(
        sel: list[Target], start: date | None, end: date | None, dims: tuple[str, ...]
    ) -> list[OurRow]:
        if start is None or end is None:
            end = c_today() - timedelta(days=1)
            start = end - timedelta(days=29)
        out: list[OurRow] = []
        by_dim: dict[Dimension, list[Target]] = defaultdict(list)
        for t in sel:
            by_dim[kind[t.id]].append(t)
        extra = [Dimension(d) for d in dims]
        for dim, ts in by_dim.items():
            q = ReportQuery(
                start_date=start,
                end_date=end,
                dimensions=[dim, *extra],
                filters={dim: [t.id for t in ts]},
                timezone=c.timezone,
            )
            names = {t.name.lower(): t.id for t in ts} | {t.id.lower(): t.id for t in ts}
            for r in c.report(q).rows:
                v = r.dimensions.get(dim.value, "")
                eid = names.get(v.lower())
                if eid is None:
                    continue
                out.append(
                    OurRow(
                        entity=eid,
                        day=date.fromisoformat(r.dimensions["date"]) if "date" in dims else None,
                        device=r.dimensions.get("device") if "device" in dims else None,
                        country=r.dimensions.get("country") if "country" in dims else None,
                        impressions=r.impressions,
                        revenue=r.revenue.amount,
                        viewable=r.viewable_impressions,
                        measurable=r.measurable_impressions,
                        clicks=r.clicks,
                    )
                )
        return out

    def c_today() -> date:
        from zoneinfo import ZoneInfo

        return datetime.now(ZoneInfo(c.timezone)).date()

    def changes(entity_id: str, start: date, end: date) -> list[dict[str, Any]]:
        from zoneinfo import ZoneInfo

        tz = ZoneInfo(c.timezone)
        evs = c.changes(datetime.combine(start, time.min, tz), datetime.combine(end, time.max, tz))
        return [
            {
                "at": e.at.isoformat(),
                "entity_id": e.entity_id,
                "action": e.action,
                "field": e.field,
                "old_value": e.old_value,
                "new_value": e.new_value,
                "user": e.user,
            }
            for e in evs
            if e.entity_id == entity_id
        ]

    return AdServerSide(
        platform=c.platform.value,
        account=c.account_name,
        timezone=c.timezone,
        currency=c.currency,
        targets=targets,
        fetch=fetch,
        changes=changes,
    )


def from_export(
    text: str, platform: str = "ad server", currency: str = "USD", timezone: str = "as exported"
) -> AdServerSide:
    """An ad-server export (GAM or SpringServe CSV) used offline in place of a connector."""
    t = read_partner_report(text)
    targets: dict[str, Target] = {}
    for r in t.rows:
        tid = r.entity_id or r.entity_name or "?"
        targets.setdefault(tid, Target(tid, r.entity_name or tid, "export", r.entity_name or tid))

    def fetch(
        sel: list[Target], start: date | None, end: date | None, dims: tuple[str, ...]
    ) -> list[OurRow]:
        ids = {x.id for x in sel}
        return [
            OurRow(
                entity=(r.entity_id or r.entity_name or "?"),
                day=r.day if "date" in dims else None,
                device=r.device if "device" in dims else None,
                country=r.country if "country" in dims else None,
                impressions=r.impressions,
                revenue=r.spend or 0.0,
                viewable=r.viewable or 0.0,
                measurable=r.measured or 0.0,
                clicks=r.clicks or 0.0,
            )
            for r in t.rows
            if (r.entity_id or r.entity_name or "?") in ids
            and (start is None or r.day is None or start <= r.day <= (end or r.day))
        ]

    return AdServerSide(
        platform=platform,
        account="export",
        timezone=timezone,
        currency=t.currency or currency,
        targets=list(targets.values()),
        fetch=fetch,
        notes=[f"Ad-server side read from an export: {', '.join(t.notes) or 'no issues'}"],
    )


# ----------------------------------------------------------------------------- core


@dataclass
class Prepared:
    table: PartnerTable
    side: AdServerSide
    ledger: Ledger
    dims: tuple[str, ...]
    start: date | None
    end: date | None
    matches: list[dict[str, Any]]
    unmatched: list[dict[str, Any]]
    targets: dict[str, Target]
    edges: dict[str, dict[date, float]] = field(default_factory=dict)  # ad-server days just outside


def prepare(
    table: PartnerTable,
    side: AdServerSide,
    start: date | None = None,
    end: date | None = None,
    entity: str | None = None,
) -> Prepared:
    matcher = Matcher(side.targets)
    dims = tuple(
        d
        for d in DIMS
        if table.has(d) and any(getattr(r, "day" if d == "date" else d) for r in table.rows)
    )
    ds = table.dates
    start = start or (ds[0] if ds else None)
    end = end or (ds[-1] if ds else None)

    row_entity: list[str | None] = []
    seen: dict[str, dict[str, Any]] = {}
    unmatched: dict[str, float] = defaultdict(float)
    for r in table.rows:
        m = matcher.match(r.entity_id, r.entity_name)
        if m is None:
            unmatched[r.key_label] += r.impressions
            row_entity.append(None)
            continue
        row_entity.append(m.target.id)
        label = (
            r.key_label
            if r.entity_id is None or r.entity_name is None
            else f"{r.entity_id} / {r.entity_name}"
        )
        seen.setdefault(m.target.id, {"partner_label": label, **m.as_dict()})
    targets = {t.id: t for t in side.targets if t.id in seen}
    if entity:
        want = entity.lower()
        targets = {
            k: v
            for k, v in targets.items()
            if want in (k.lower(), v.name.lower()) or want in v.name.lower()
        }
        if not targets:
            raise ValueError(
                f"{entity!r} is not in the partner report (matched: {', '.join(seen) or 'none'})"
            )

    ledger: Ledger = defaultdict(Cell)
    for r, eid in zip(table.rows, row_entity, strict=True):
        if eid is None or eid not in targets:
            continue
        if r.day and start and end and not (start <= r.day <= end):
            continue
        k = Key(
            eid,
            r.day if "date" in dims else None,
            r.device if "device" in dims else None,
            r.country if "country" in dims else None,
        )
        c = ledger[k]
        c.theirs += r.impressions
        for attr, val in (
            ("theirs_spend", r.spend),
            ("theirs_viewable", r.viewable),
            ("theirs_measured", r.measured),
            ("theirs_ivt", r.ivt),
            ("theirs_gross", r.gross_impressions),
            ("theirs_clicks", r.clicks),
        ):
            if val is not None:
                setattr(c, attr, (getattr(c, attr) or 0.0) + val)
    padded = "date" in dims and start is not None and end is not None
    fetch_start = start - timedelta(days=1) if padded and start else start
    fetch_end = end + timedelta(days=1) if padded and end else end
    edges: dict[str, dict[date, float]] = defaultdict(dict)
    for o in side.fetch(list(targets.values()), fetch_start, fetch_end, dims) if targets else []:
        if padded and o.day is not None and start and end and not (start <= o.day <= end):
            edges[o.entity][o.day] = (
                edges[o.entity].get(o.day, 0.0) + o.impressions
            )  # one call, no extra
            continue
        k = Key(o.entity, o.day, o.device, o.country)
        c = ledger[k]
        c.ours += o.impressions
        c.ours_revenue += o.revenue
        c.ours_viewable += o.viewable
        c.ours_measurable += o.measurable
        c.ours_clicks += o.clicks
    return Prepared(
        edges=dict(edges),
        table=table,
        side=side,
        ledger=dict(ledger),
        dims=dims,
        start=start,
        end=end,
        matches=[seen[k] for k in targets],
        unmatched=[
            {"partner_row": k, "impressions": round(v)}
            for k, v in sorted(unmatched.items(), key=lambda kv: -kv[1])
        ],
        targets=targets,
    )


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{x * 100:+.1f}%"


def _slice_label(k: Key) -> str:
    parts = [
        f"{n}={v}" for n, v in (("date", k.date), ("device", k.device), ("country", k.country)) if v
    ]
    return ", ".join(parts) or "total"


def reconcile(
    p: Prepared,
    *,
    threshold: float = 0.10,
    min_impressions: float = 1000,
    partner_label: str = "the partner",
) -> dict[str, Any]:
    t_all = Cell()
    for c in p.ledger.values():
        t_all.add(c)
    per_entity = rollup(p.ledger, ("entity",))
    entities: list[dict[str, Any]] = []
    for k, cell in sorted(per_entity.items(), key=lambda kc: -abs(kc[1].ours - kc[1].theirs)):
        t = p.targets[k.entity]
        el = C.entity_ledger(p.ledger, k.entity)
        st = status(cell, threshold, min_impressions)
        daily_flags = (
            flagged(rollup(el, ("date",)), threshold, min_impressions / 30)
            if "date" in p.dims
            else []
        )
        edge_flag = any(kk.date in (p.start, p.end) for kk, _ in daily_flags)
        notable = (
            (cell.gap is not None and abs(cell.gap) > min(0.03, threshold))
            or len(daily_flags) >= 3
            or edge_flag
        )
        changes = (
            p.side.changes(k.entity, p.start - timedelta(days=3), p.end)
            if (notable and p.start and p.end)
            else []
        )
        hints = (
            C.hints_for(
                el,
                cell,
                threshold=threshold,
                min_volume=min_impressions,
                changes=changes,
                edges=p.edges.get(k.entity, {}),
            )
            if notable
            else []
        )
        slices = []
        views: tuple[tuple[str, ...], ...] = (("device",), ("country",), ("date",))
        for by in views:
            if by[0] not in p.dims:
                continue
            fine = {kk: cc for kk, cc in rollup(el, by).items()}
            vol = min_impressions if by[0] != "date" else min_impressions / 30
            for kk, cc in flagged(fine, threshold, vol)[:5]:
                slices.append(
                    {
                        "slice": _slice_label(kk),
                        "ad_server": round(cc.ours),
                        "partner": round(cc.theirs),
                        "gap": None if cc.gap is None else round(cc.gap, 4),
                    }
                )
        if st == "within threshold" and (
            len(daily_flags) >= 3 or any(h.cause == "time_zone" for h in hints)
        ):
            st = "daily gaps cancel"
        entities.append(
            {
                "id": t.id,
                "name": t.name,
                "partner_group": t.group,
                "ad_server": round(cell.ours),
                "partner": round(cell.theirs),
                "difference": round(cell.ours - cell.theirs),
                "gap": None if cell.gap is None else round(cell.gap, 4),
                "status": st,
                "revenue": {"amount": round(cell.ours_revenue, 2), "currency": p.side.currency},
                "partner_spend": None if cell.theirs_spend is None else round(cell.theirs_spend, 2),
                "likely_causes": [h.as_dict() for h in hints],
                "flagged_slices": slices,
                **({"changes_nearby": changes[:5]} if changes else {}),
            }
        )
    over = [e for e in entities if e["status"] in ("partner lower", "partner higher")]
    escalate = over or [e for e in entities if e["status"] == "daily gaps cancel"]
    period = (p.start.isoformat() if p.start else "?", p.end.isoformat() if p.end else "?")

    # verdict
    if not entities:
        verdict = "Nothing to compare: no row in the partner report matched the ad server."
    elif not over:
        verdict = (
            f"All {len(entities)} matched item(s) are within {threshold * 100:.0f}%; "
            f"total gap {_pct(t_all.gap)} ({period[0]} – {period[1]})."
        )
    else:
        parts = []
        for e in over[:3]:
            cause = e["likely_causes"][0]["label"] if e["likely_causes"] else "no clear pattern yet"
            parts.append(f"{e['name']} ({e['id']}) {_pct(e['gap'])}: {cause}")
        verdict = (
            f"{len(over)} of {len(entities)} matched item(s) are over the {threshold * 100:.0f}% "
            "threshold. " + "; ".join(parts) + f". Total gap {_pct(t_all.gap)}."
        )
    cancel = [e for e in entities if e["status"] == "daily gaps cancel"]
    if cancel and entities:
        verdict += (
            " "
            + "; ".join(
                f"{e['name']} ({e['id']}) agrees over the period but not by day"
                + (f": {e['likely_causes'][0]['label']}" if e["likely_causes"] else "")
                for e in cancel[:3]
            )
            + "."
        )
    if p.unmatched:
        verdict += f" {len(p.unmatched)} partner item(s) did not match anything on the ad server."

    note = None
    if escalate:
        e = escalate[0]
        el = C.entity_ledger(p.ledger, e["id"])
        daily = []
        if "date" in p.dims:
            for kk, cc in sorted(
                rollup(el, ("date",)).items(), key=lambda kc: kc[0].date or date.min
            ):
                daily.append(
                    {
                        "date": kk.date.isoformat() if kk.date else "",
                        "ad_server": round(cc.ours),
                        "partner": round(cc.theirs),
                        "gap": cc.gap,
                        "status": status(cc, threshold, min_impressions / 30),
                    }
                )
        checks = [
            f"Matched {partner_label}'s rows to {e['id']} by "
            f"{next((m['method'] for m in p.matches if m['id'] == e['id']), 'id')}.",
            f"Compared the same dates ({period[0]} – {period[1]}) at the "
            f"{', '.join(p.dims) or 'total'} level.",
            "Ad-server counts exclude unfilled impressions.",
            *[f"Pattern check: {h['label']} ({h['confidence']})." for h in e["likely_causes"][:3]],
        ]
        note = escalation_note(
            entity={"id": e["id"], "name": e["name"]},
            partner_label=partner_label,
            period=period,
            timezone=p.side.timezone,
            total={"ad_server": e["ad_server"], "partner": e["partner"], "gap": e["gap"]},
            daily=daily,
            slices=e["flagged_slices"],
            hints=e["likely_causes"],
            checks_done=checks,
            platform=p.side.platform,
        )

    return {
        "verdict": verdict,
        "period": {"start": period[0], "end": period[1], "ad_server_timezone": p.side.timezone},
        "threshold": threshold,
        "min_impressions": min_impressions,
        "ad_server": {"platform": p.side.platform, "account": p.side.account},
        "partner_report": p.table.describe(),
        "compared_at": list(p.dims) or ["total"],
        "totals": {
            "ad_server": round(t_all.ours),
            "partner": round(t_all.theirs),
            "gap": None if t_all.gap is None else round(t_all.gap, 4),
        },
        "items": entities,
        "matches": p.matches,
        "unmatched_partner_items": p.unmatched,
        "generic_checks": C.generic_checks() if over else [],
        "escalation_note": note,
        "assumptions": [
            "Gap = (ad server − partner) / ad server; positive means the partner counted fewer.",
            f"Slices with fewer than {min_impressions:,.0f} impressions (per day: "
            f"{min_impressions / 30:,.0f}) are not flagged.",
            "Likely causes are read from the shape of the data and rank candidates; they do not "
            "prove a cause.",
            "Name matches below 1.0 confidence are fuzzy; check them in 'matches'.",
            *p.side.notes,
        ],
    }


def reconcile_billing(
    p: Prepared, *, terms: str = "ad_server_within_tolerance", tolerance: float = 0.10
) -> dict[str, Any]:
    cells = (
        rollup(p.ledger, ("entity", "date")) if "date" in p.dims else rollup(p.ledger, ("entity",))
    )
    groups = {t.id: t.group or t.name for t in p.targets.values()}
    lines = billing(cells, groups, terms=terms, tolerance=tolerance)
    cur = p.side.currency
    rows = [line.as_dict(cur) for line in lines]
    invoiced = sum(line.invoiced for line in lines)
    risk = sum(line.clawback for line in lines)
    at_risk = [r for r in rows if r["clawback_risk"]["amount"] > 0]
    at_risk.sort(key=lambda r: -r["clawback_risk"]["amount"])
    if at_risk:
        top = at_risk[0]
        verdict = (
            f"Clawback risk {risk:,.2f} {cur} of {invoiced:,.2f} {cur} invoiced "
            f"({risk / invoiced * 100 if invoiced else 0:.1f}%). Largest: {top['partner']} "
            f"{top['month']} "
            f"{top['clawback_risk']['amount']:,.2f} {cur} (gap {_pct(top['gap'])}, billed on "
            f"{top['billed_on']})."
        )
    else:
        verdict = (
            "No clawback risk: every partner pays on the invoiced numbers under "
            f"'{terms}' ({invoiced:,.2f} {cur})."
        )
    return {
        "verdict": verdict,
        "terms": terms,
        "tolerance": tolerance,
        "currency": cur,
        "invoiced": {"amount": round(invoiced, 2), "currency": cur},
        "clawback_risk": {"amount": round(risk, 2), "currency": cur},
        "lines": rows,
        "assumptions": [
            "Invoiced = ad-server revenue for the matched items.",
            "Where the partner report has no spend column, its revenue is estimated as ad-server "
            "revenue × partner / ad-server impressions (same CPM).",
            "Months are calendar months of the report dates; the period may cover part of a month.",
        ],
    }

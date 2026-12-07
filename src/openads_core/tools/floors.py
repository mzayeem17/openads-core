"""P0.6 Floor and Pricing Lab tools: break-even fill, bid landscape by price band, floor
simulation and the before/after test review. All read-only."""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from openads_core.analysis import floors as F
from openads_core.connectors.base import Connector, ConnectorError
from openads_core.files import read_input
from openads_core.model import Dimension, Entity, EntityType, MetricRow, ReportQuery, sum_rows
from openads_core.runtime import Runtime
from openads_core.tools.base import RANGE_WORDS, ToolSpec, fmt_pct, money, resolve_range

#: Demand a floor does not apply to: sold at a booked rate, or unpaid.
UNPRICED_CHANNELS = {"ad server", "direct", "house"}
MIN_TEST_DAYS = 3

SCOPE_HELP = (
    "Scope: platform (gam or springserve; needed when both are connected), and any of site, "
    "ad_unit (GAM ad unit or SpringServe supply tag, id or name), format (display, video, ctv), "
    "country, device. pricing_rule_id (GAM) sets the scope to that rule's ad units and reads "
    "its floor."
)
ESTIMATE_NOTE = (
    "The price bands are an estimate: each demand source's impressions are spread around its "
    "average eCPM (lognormal, spread {sigma}), and impressions that would price under the floor are taken to clear at it. Pass bid_report (a bid-range export) for real bids."
)


def _amount(v: Any) -> float | None:
    if isinstance(v, dict):
        v = v.get("amount")
    if v is None:
        return None
    m = re.search(r"-?\d+(?:\.\d+)?", str(v).replace(",", ""))
    return float(m.group()) if m else None


class Scope:
    """Which slice of which account a floor question is about."""

    def __init__(
        self,
        rt: Runtime,
        platform: str | None,
        site: str | None,
        ad_unit: str | None,
        format: str | None,
        country: str | None,
        device: str | None,
        pricing_rule_id: str | None,
    ) -> None:
        self.rule: Entity | None = None
        self.unit: Entity | None = None
        if pricing_rule_id:
            c = rt.find_entity_owner(pricing_rule_id)
            self.rule = c.entity(pricing_rule_id)
            if self.rule is None or self.rule.type != EntityType.PRICING_RULE:
                raise ValueError(f"{pricing_rule_id!r} is not a pricing rule")
        elif ad_unit:
            c = self._owner(rt, platform, ad_unit)
        else:
            conns = rt.select(platform or "all")
            if len(conns) > 1:
                have = ", ".join(x.platform.value for x in conns)
                raise ValueError(f"say which platform this floor is on: {have}")
            c = conns[0]
        self.c = c
        self.filters: dict[Dimension, list[str]] = {}
        if self.rule is not None:
            units = [str(u) for u in self.rule.attributes.get("targeted_units") or []]
            if units:
                self.filters[Dimension.AD_UNIT] = units
        if ad_unit and self.rule is None:
            self.unit = self._unit(c, ad_unit)
            self.filters[Dimension.AD_UNIT] = [self.unit.id if self.unit else ad_unit]
        for dim, v in (
            (Dimension.SITE, site),
            (Dimension.FORMAT, format),
            (Dimension.COUNTRY, country),
            (Dimension.DEVICE, device),
        ):
            if v:
                self.filters[dim] = [v.strip()]

    @staticmethod
    def _unit(c: Connector, ref: str) -> Entity | None:
        for et in (EntityType.AD_UNIT, EntityType.SUPPLY_TAG):
            for e in c.entities(et):
                if ref in (e.id, e.name):
                    return e
        return None

    def _owner(self, rt: Runtime, platform: str | None, ad_unit: str) -> Connector:
        conns = rt.select(platform or "all")
        for c in conns:
            if self._unit(c, ad_unit) is not None:
                return c
        if len(conns) == 1:
            return conns[0]
        raise ValueError(f"no ad unit or supply tag {ad_unit!r} found; pass platform as well")

    def label(self) -> str:
        if self.rule is not None:
            return f"{self.rule.name} ({self.rule.id})"
        parts = [f"{d.value}={', '.join(v)}" for d, v in self.filters.items()]
        if self.unit is not None:
            parts[0] = f"{self.unit.name} ({self.unit.id})"
        return ", ".join(parts) or f"the whole {self.c.platform.value.upper()} account"

    def floor(self) -> tuple[float | None, str | None]:
        """The floor in force on this scope, and where it was read from."""
        if self.rule is not None:
            return _amount(self.rule.attributes.get("floor")), f"pricing rule {self.rule.id}"
        if self.unit is not None:
            own = _amount(self.unit.attributes.get("floor"))
            if own is not None:
                return own, f"{self.unit.type.value.replace('_', ' ')} {self.unit.id}"
            rules = [
                (r, _amount(r.attributes.get("floor")))
                for r in self.c.entities(EntityType.PRICING_RULE)
                if self.unit.id in (r.attributes.get("targeted_units") or [])
            ]
            priced = [(r, f) for r, f in rules if f is not None]
            if priced:
                # Where rules overlap, the higher floor is the one a bid has to clear.
                r, f = max(priced, key=lambda x: x[1])
                return f, f"pricing rule {r.id}" + (
                    " (highest of several)" if len(priced) > 1 else ""
                )
        return None, None

    def query(self, start: date, end: date, dims: list[Dimension]) -> list[MetricRow]:
        q = ReportQuery(
            start_date=start,
            end_date=end,
            dimensions=dims,
            filters=self.filters,
            timezone=self.c.timezone,
        )
        return self.c.report(q).rows

    def total(self, start: date, end: date) -> MetricRow:
        return sum_rows(self.query(start, end, []), {})

    def priced(self, start: date, end: date) -> tuple[list[F.Source], float, float]:
        """Demand sources a floor applies to, plus impressions and revenue of the rest."""
        rows = self.query(start, end, [Dimension.DEMAND, Dimension.DEMAND_CHANNEL])
        sources: dict[str, list[float]] = {}
        other_i = other_r = 0.0
        for r in rows:
            channel = r.dimensions.get(Dimension.DEMAND_CHANNEL.value, "").lower()
            if channel in UNPRICED_CHANNELS:
                other_i += r.impressions
                other_r += r.revenue.amount
                continue
            s = sources.setdefault(r.dimensions.get(Dimension.DEMAND.value, ""), [0.0, 0.0])
            s[0] += r.impressions
            s[1] += r.revenue.amount
        return [F.Source(n, i, v) for n, (i, v) in sources.items()], other_i, other_r


def _read(report: str) -> str:
    text = report.strip()
    out = read_input(text)
    if out is text and "\n" not in text and len(text) < 500:
        raise ValueError(f"bid_report is neither CSV text nor a readable file: {text[:80]!r}")
    return out


def _side(w: F.Window, cur: str) -> dict[str, Any]:
    return {
        "days": w.days,
        "revenue": money(w.revenue, cur),
        "revenue_per_day": money(w.revenue_per_day, cur),
        "requests": round(w.requests),
        "fill_rate": None if w.fill is None else round(w.fill, 4),
        "ecpm": None if w.ecpm is None else money(w.ecpm, cur),
        "revenue_per_1000_requests": None if w.rpm is None else money(w.rpm, cur),
    }


def build(rt: Runtime) -> list[ToolSpec]:
    def _bands(
        sc: Scope, start: date, end: date, floor: float, bid_report: str | None, sigma: float
    ) -> tuple[list[F.Band], MetricRow, float, float, list[str], bool]:
        total = sc.total(start, end)
        if not total.requests:
            raise ConnectorError(f"no requests for {sc.label()} between {start} and {end}")
        sources, other_i, other_r = sc.priced(start, end)
        if bid_report:
            bands, notes = F.parse_bid_report(_read(bid_report))
            notes.append(
                "Totals in the bid report are used as they are; make sure it covers the same "
                "scope and dates."
            )
            return bands, total, other_i, other_r, notes, False
        if not 0.1 <= sigma <= 1.5:
            raise ValueError("price_spread must be between 0.1 and 1.5")
        bands = F.estimate_bands(sources, floor, sigma)
        if not bands:
            raise ConnectorError(f"no priced (programmatic) demand served on {sc.label()}")
        notes = [ESTIMATE_NOTE.format(sigma=sigma)]
        loose = F.unbound_sources(sources, floor)
        if loose:
            share = sum(s.impressions for s in loose) / (sum(s.impressions for s in sources) or 1)
            names = ", ".join(s.name for s in sorted(loose, key=lambda s: -s.impressions)[:3])
            notes.append(
                f"{len(loose)} demand source(s) with {share:.0%} of priced impressions clear at or "
                f"under the floor on average ({names}), so the floor is treated as not applying "
                "to them. Check whether another rule, a deal or a different channel prices them."
            )
        return bands, total, other_i, other_r, notes, True

    def floor_breakeven(
        current_ecpm: float,
        new_ecpm: float,
        current_fill: float = 1.0,
        expected_fill: float | None = None,
    ) -> dict[str, Any]:
        """Break-even fill for a floor or price change: how far fill may drop before the higher
        eCPM stops paying for it. Pure arithmetic, no account data.

        Revenue per request = fill × eCPM, so break-even fill = current_fill × current_ecpm /
        new_ecpm. Example: 75% fill at eCPM 2.00, moving to 2.40, breaks even at 62.5% fill.
        Use impression eCPM (revenue ÷ impressions), not revenue per request.
        current_fill / expected_fill are fractions (0.8 = 80%). Pass expected_fill to get the
        revenue change at that fill. Use floor_simulate to predict the fill from account data.
        """
        if current_ecpm <= 0 or new_ecpm <= 0:
            raise ValueError("eCPMs must be above zero")
        if not 0 < current_fill <= 1 or (expected_fill is not None and not 0 <= expected_fill <= 1):
            raise ValueError("fill rates are fractions between 0 and 1")
        be = F.break_even_fill(current_fill, current_ecpm, new_ecpm)
        assert be is not None
        out: dict[str, Any] = {
            "current": {"ecpm": current_ecpm, "fill_rate": current_fill},
            "new_ecpm": new_ecpm,
            "break_even_fill": round(be, 4),
            "fill_may_drop_by": round(1 - be / current_fill, 4),
            "formula": "break_even_fill = current_fill × current_ecpm / new_ecpm",
        }
        if be > 1:
            verdict = (
                f"At eCPM {new_ecpm:.2f} even 100% fill earns less than today "
                f"({current_fill:.1%} fill at {current_ecpm:.2f})."
            )
        elif new_ecpm >= current_ecpm:
            verdict = (
                f"Break-even fill is {be:.1%}: going from eCPM {current_ecpm:.2f} to "
                f"{new_ecpm:.2f} pays off only if fill stays above {be:.1%} (today "
                f"{current_fill:.1%}, so it may lose up to {1 - be / current_fill:.1%} of its "
                "impressions)."
            )
        else:
            verdict = (
                f"Break-even fill is {be:.1%}: dropping eCPM from {current_ecpm:.2f} to "
                f"{new_ecpm:.2f} pays off only if fill rises above {be:.1%} (today "
                f"{current_fill:.1%})."
            )
        if expected_fill is not None:
            change = expected_fill * new_ecpm / (current_fill * current_ecpm) - 1
            out["expected_fill"] = expected_fill
            out["revenue_change"] = round(change, 4)
            verdict += (
                f" At {expected_fill:.1%} fill, revenue per request changes by {fmt_pct(change)}."
            )
        out = {"verdict": verdict, **out}
        return out

    def floor_landscape(
        platform: str | None = None,
        site: str | None = None,
        ad_unit: str | None = None,
        format: str | None = None,
        country: str | None = None,
        device: str | None = None,
        pricing_rule_id: str | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        band_width: float | None = None,
        current_floor: float | None = None,
        bid_report: str | None = None,
        price_spread: float = F.DEFAULT_SIGMA,
    ) -> dict[str, Any]:
        """Bid landscape by price band: how many impressions and how much revenue sit at each
        price, and what share would be cut by a floor at each band's upper edge.

        {scope_help}
        start_date / end_date: {range_words} (default last_14_days).
        band_width: width of a price band in the account currency (default: picked from the data).
        current_floor: the floor in force; read from the pricing rule or supply tag when omitted.
        bid_report: a bid-range export as CSV text or a file path (a price band column plus
        bids, and wins / impressions and revenue where the report has them). Without it the
        landscape is estimated from each demand source's average eCPM, and says so.
        """
        sc = Scope(rt, platform, site, ad_unit, format, country, device, pricing_rule_id)
        start, end = resolve_range(rt, start_date, end_date, "last_14_days")
        cur = sc.c.currency
        floor, floor_from = (current_floor, "given") if current_floor is not None else sc.floor()
        pre: list[str] = []
        if not bid_report and not start_date and not end_date:
            start = _after_change(sc.c, sc, start, end, pre)
        bands, total, other_i, other_r, notes, estimated = _bands(
            sc, start, end, floor or 0.0, bid_report, price_spread
        )
        notes = pre + notes
        imps = sum(b.impressions for b in bands)
        rev = sum(b.revenue for b in bands)
        ecpm = rev / imps * 1000 if imps else 0.0
        width = band_width or _nice_width(ecpm)
        shown = F.regroup(bands, width, top=max(ecpm * 3, (floor or 0) * 2, width * 4))
        rows: list[dict[str, Any]] = []
        cum_i = cum_r = 0.0
        for b in shown:
            cum_i += b.impressions
            cum_r += b.revenue
            rows.append(
                {
                    "band": f"{b.low:.2f}–{b.high:.2f}" if b is not shown[-1] else f"{b.low:.2f}+",
                    "impressions": round(b.impressions),
                    "share_of_impressions": round(b.impressions / imps, 4) if imps else None,
                    "revenue": money(b.revenue, cur),
                    "share_of_revenue": round(b.revenue / rev, 4) if rev else None,
                    "cut_by_a_floor_here": {
                        "floor": round(b.high, 2),
                        "impressions": round(cum_i / imps, 4) if imps else None,
                        "revenue": round(cum_r / rev, 4) if rev else None,
                    },
                    **({"bids": round(b.bids)} if b.bids else {}),
                    **(
                        {"would_price_here_without_the_floor": round(b.below)}
                        if b.below >= 1
                        else {}
                    ),
                }
            )
        if rows:
            rows[-1].pop("cut_by_a_floor_here")
        half = next(
            (r["cut_by_a_floor_here"]["floor"] for r in rows[:-1]
             if (r["cut_by_a_floor_here"]["revenue"] or 0) >= 0.5),
            None,
        )  # fmt: skip
        near = None
        if floor:
            if estimated:
                at_floor = sum(b.below for b in bands)
            else:
                at_floor = sum(b.impressions * F._overlap(b, floor, floor * 1.1) for b in bands)
            near = round(at_floor / imps, 4) if imps else None
        verdict = (
            f"{sc.label()}, {start} to {end}: priced demand served {imps:,.0f} impressions at an "
            f"average eCPM of {ecpm:.2f} {cur}"
            + (
                f", with a floor of {floor:.2f} ({floor_from})"
                if floor
                else ", with no floor found"
            )
            + "."
        )
        if near is not None:
            verdict += (
                f" About {near:.0%} of those impressions clear at or just above the floor: they "
                "are the ones a higher floor loses unless buyers raise their bids."
            )
        if half:
            verdict += f" Half the revenue comes from prices under {half:.2f}."
        return {
            "verdict": verdict,
            "scope": sc.label(),
            "platform": sc.c.platform.value,
            "period": {
                "start": start.isoformat(),
                "end": end.isoformat(),
                "timezone": sc.c.timezone,
            },
            "current_floor": None if floor is None else money(floor, cur),
            "current_floor_source": floor_from,
            "priced_demand": {
                "impressions": round(imps),
                "revenue": money(rev, cur),
                "ecpm": money(ecpm, cur),
            },
            "not_subject_to_floor": {"impressions": round(other_i), "revenue": money(other_r, cur)},
            "fill_rate": None if total.fill_rate is None else round(total.fill_rate, 4),
            "share_clearing_at_floor": near,
            "bands": rows,
            "estimated": estimated,
            "assumptions": notes,
        }

    def floor_simulate(
        new_floor: float,
        platform: str | None = None,
        site: str | None = None,
        ad_unit: str | None = None,
        format: str | None = None,
        country: str | None = None,
        device: str | None = None,
        pricing_rule_id: str | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        current_floor: float | None = None,
        rebid_share: float = F.DEFAULT_REBID,
        fallback_fill: float = 0.0,
        fallback_ecpm: float = 0.0,
        bid_report: str | None = None,
        price_spread: float = F.DEFAULT_SIGMA,
    ) -> dict[str, Any]:
        """What happens if I change the floor to new_floor? Replays the period with the new floor:
        simulated revenue, fill and eCPM, the break-even fill, and whether the change pays.
        Changes nothing in the ad server.

        {scope_help}
        start_date / end_date: {range_words} (default last_14_days).
        current_floor: read from the pricing rule or supply tag when omitted (0 if none is found).
        rebid_share: fraction of buyers that move their bid when the floor moves: priced under a
        higher floor, they come back at the new floor (default 0.5; 0 = nobody adapts, 1 = all do).
        Buyers only follow a floor up to twice what they paid, fading to none at four times.
        The result also gives the range between 0 and 1.
        fallback_fill / fallback_ecpm: share of the remaining lost impressions that other demand
        picks up, and at what eCPM (e.g. a house or passback line).
        bid_report: a bid-range export (CSV text or path) to use real bids, not the estimate.
        """
        if new_floor < 0:
            raise ValueError("new_floor cannot be negative")
        sc = Scope(rt, platform, site, ad_unit, format, country, device, pricing_rule_id)
        start, end = resolve_range(rt, start_date, end_date, "last_14_days")
        cur = sc.c.currency
        floor, floor_from = (current_floor, "given") if current_floor is not None else sc.floor()
        notes: list[str] = []
        if floor is None:
            floor, floor_from = 0.0, None
            notes.append("No floor was found for this scope, so the current floor is taken as 0.")
        if not bid_report and not start_date and not end_date:
            start = _after_change(sc.c, sc, start, end, notes)
        bands, total, other_i, other_r, more, estimated = _bands(
            sc, start, end, floor, bid_report, price_spread
        )
        notes += more
        sim = F.simulate(
            bands,
            current_floor=floor,
            new_floor=new_floor,
            requests=total.requests,
            other_impressions=other_i,
            other_revenue=other_r,
            rebid_share=rebid_share,
            fallback_fill=fallback_fill,
            fallback_ecpm=fallback_ecpm,
        )
        notes += sim.notes
        unbound = any("treated as not applying" in n for n in notes)
        days = (end - start).days + 1
        rel = sim.change / sim.revenue if sim.revenue else None
        be = sim.break_even_fill
        direction = "Raising" if new_floor > floor else "Lowering"
        if new_floor == floor:
            verdict = (
                f"The floor on {sc.label()} is already {floor:.2f} {cur}; nothing to simulate."
            )
        else:
            verdict = (
                f"{direction} the floor on {sc.label()} from {floor:.2f} to {new_floor:.2f} {cur} "
                f"would have changed revenue by {sim.change:+,.2f} {cur} ({fmt_pct(rel)}) over "
                f"{start} to {end}, about {sim.change / days:+,.2f} {cur} a day. "
                f"Fill {sim.fill or 0:.1%} → {sim.new_fill or 0:.1%}, "
                f"eCPM {sim.ecpm or 0:.2f} → {sim.new_ecpm or 0:.2f}."
            )
            if be is not None and sim.new_fill is not None and new_floor > floor:
                verdict += (
                    f" Break-even fill at the new eCPM is {be:.1%}; the simulated fill is "
                    f"{sim.new_fill:.1%}, so the change "
                    + ("pays." if sim.new_fill >= be and sim.change >= 0 else "loses money.")
                )
            if new_floor < floor:
                notes.append(
                    "Lowering a floor is the least certain case: bids under the current floor "
                    "are not in the delivery data. The estimate mirrors a raise: buyers held at "
                    "the floor pay less, and the demand the floor shut out comes back."
                )
        if unbound and new_floor != floor and abs(sim.change) < 0.005 * (sim.revenue or 1):
            verdict = (
                f"Changing the floor on {sc.label()} from {floor:.2f} to {new_floor:.2f} {cur} "
                "cannot be simulated from delivery data: the priced demand here clears at or under "
                f"the current floor on average (eCPM {sim.ecpm or 0:.2f}), so the floor does not "
                "seem to be what prices it. Check which channels and line item types the rule "
                "applies to, then test the change and judge it with floor_test_review."
            )
        rng: dict[str, dict[str, Any]] = {}
        if new_floor != floor and not verdict.startswith("Changing the floor"):
            for label, share in (("nobody_adapts", 0.0), ("everyone_adapts", 1.0)):
                alt = F.simulate(
                    bands,
                    current_floor=floor,
                    new_floor=new_floor,
                    requests=total.requests,
                    other_impressions=other_i,
                    other_revenue=other_r,
                    rebid_share=share,
                    fallback_fill=fallback_fill,
                    fallback_ecpm=fallback_ecpm,
                )
                rng[label] = {
                    "rebid_share": share,
                    "revenue_change": money(alt.change, cur),
                    "revenue_change_pct": _r(alt.change / alt.revenue) if alt.revenue else None,
                    "fill_rate": _r(alt.new_fill),
                }
            lo, hi = sorted(float(v["revenue_change_pct"] or 0.0) for v in rng.values())
            verdict += (
                f" That assumes {rebid_share:.0%} of buyers move their bids with the floor; "
                f"between nobody and everybody adapting the range is {fmt_pct(lo)} to {fmt_pct(hi)}."
            )
            notes.append(
                f"rebid_share = {rebid_share}: the share of buyers that follow the floor is the "
                "biggest unknown. It cannot be read from delivery data; a test can measure it."
            )
        notes.append(
            "The simulation replays past delivery. It cannot see buyers changing how they bid, "
            "so test the change on part of the inventory and judge it with floor_test_review."
        )
        return {
            "verdict": verdict,
            "scope": sc.label(),
            "platform": sc.c.platform.value,
            "period": {
                "start": start.isoformat(),
                "end": end.isoformat(),
                "days": days,
                "timezone": sc.c.timezone,
            },
            "current_floor": money(floor, cur),
            "current_floor_source": floor_from,
            "new_floor": money(new_floor, cur),
            "current": {
                "revenue": money(sim.revenue, cur),
                "impressions": round(sim.impressions),
                "fill_rate": None if sim.fill is None else round(sim.fill, 4),
                "ecpm": None if sim.ecpm is None else money(sim.ecpm, cur),
            },
            "simulated": {
                "revenue": money(sim.new_revenue, cur),
                "impressions": round(sim.new_impressions),
                "fill_rate": None if sim.new_fill is None else round(sim.new_fill, 4),
                "ecpm": None if sim.new_ecpm is None else money(sim.new_ecpm, cur),
            },
            "revenue_change": money(sim.change, cur),
            "revenue_change_per_day": money(sim.change / days, cur),
            "revenue_change_pct": None if rel is None else round(rel, 4),
            "break_even_fill": None if be is None else round(be, 4),
            "impressions_lost": round(sim.lost_impressions),
            "revenue_lost_under_new_floor": money(sim.lost_revenue, cur),
            "impressions_rebid_at_floor": round(sim.rebid_impressions),
            "impressions_to_fallback": round(sim.fallback_impressions),
            "impressions_gained": round(sim.gained_impressions),
            "impressions_repriced_down": round(sim.repriced_impressions),
            "range": rng,
            "estimated": estimated,
            "assumptions": notes,
        }

    def floor_test_review(
        change_date: str | None = None,
        platform: str | None = None,
        site: str | None = None,
        ad_unit: str | None = None,
        format: str | None = None,
        country: str | None = None,
        device: str | None = None,
        pricing_rule_id: str | None = None,
        days: int = 7,
    ) -> dict[str, Any]:
        """Before/after review of a floor change, judged on revenue per 1,000 requests, not eCPM,
        and measured against the rest of the account so a market move is not blamed on the floor.

        {scope_help}
        change_date: the day the floor changed (ISO date). When omitted, the latest floor change
        in the change history for this scope (or pricing rule) is used.
        days: length of each window. The day of the change is left out; 7 or 14 keeps weekdays
        aligned.
        """
        if not 1 <= days <= 28:
            raise ValueError("days must be between 1 and 28")
        sc = Scope(rt, platform, site, ad_unit, format, country, device, pricing_rule_id)
        c, cur = sc.c, sc.c.currency
        yesterday = rt.today(c.platform) - timedelta(days=1)
        event = None
        if change_date:
            try:
                changed = date.fromisoformat(change_date)
            except ValueError as exc:
                raise ValueError("change_date must be an ISO date (YYYY-MM-DD)") from exc
        else:
            event = _last_floor_change(c, sc, yesterday)
            if event is None:
                raise ConnectorError(
                    f"no floor change found in the change history for {sc.label()}; pass "
                    "change_date"
                )
            changed = event.at.astimezone(ZoneInfo(c.timezone)).date()
            if sc.rule is None and not sc.filters:
                ent = c.entity(event.entity_id)
                units = (
                    [str(u) for u in (ent.attributes.get("targeted_units") or [])] if ent else []
                )
                if units:
                    sc.filters[Dimension.AD_UNIT] = units
                    sc.rule = ent
        after_start = changed + timedelta(days=1)
        after_end = min(yesterday, changed + timedelta(days=days))
        have = (after_end - after_start).days + 1
        if have < 1:
            raise ConnectorError(
                f"the floor changed on {changed}; there is no full day after it yet"
            )
        # Whole weeks: the days right before. Otherwise the same weekdays, whole weeks earlier.
        back = have if have % 7 == 0 else 7 * ((have + 7) // 7)
        before_start = after_start - timedelta(days=back + (1 if have % 7 == 0 else 0))
        before_end = before_start + timedelta(days=have - 1)

        def window(rows: list[MetricRow], n: int) -> F.Window:
            t = sum_rows(rows, {})
            return F.Window(t.requests, t.impressions, t.revenue.amount, n)

        before = window(sc.query(before_start, before_end, []), have)
        after = window(sc.query(after_start, after_end, []), have)
        control_before = control_after = None
        if sc.filters:

            def everything(a: date, b: date) -> MetricRow:
                q = ReportQuery(start_date=a, end_date=b, timezone=c.timezone)
                return sum_rows(c.report(q).rows, {})

            all_b = everything(before_start, before_end)
            all_a = everything(after_start, after_end)
            control_before = F.Window(
                all_b.requests - before.requests,
                all_b.impressions - before.impressions,
                all_b.revenue.amount - before.revenue,
                have,
            )
            control_after = F.Window(
                all_a.requests - after.requests,
                all_a.impressions - after.impressions,
                all_a.revenue.amount - after.revenue,
                have,
            )
            if control_before.requests <= 0 or control_after.requests <= 0:
                control_before = control_after = None
        res = F.TestResult(before, after, control_before, control_after)
        if not before.requests or not after.requests:
            raise ConnectorError(f"no requests for {sc.label()} around {changed}")
        effect, per_day = res.effect, res.revenue_per_day_effect
        notes = [
            "Judged on revenue per 1,000 requests, so a change in traffic does not count for or "
            "against the floor.",
        ]
        if control_before is None:
            notes.append(
                "No control group: the scope is the whole account, so a market-wide move in the "
                "same days cannot be separated from the floor."
            )
        else:
            notes.append(
                "Control group = the rest of the account on the same days. The floor's effect is "
                "the scope's change with the control's change taken out."
            )
        if have < days:
            notes.append(f"Only {have} full day(s) after the change so far, not {days}.")
        if have % 7:
            notes.append(
                "The windows are not whole weeks; the before window uses the same weekdays."
            )
        what = "The floor change"
        if event is not None:
            what = f"{event.entity_name} ({event.entity_id}) floor {event.old_value} → {event.new_value}"
        if effect is None or per_day is None:
            decision, verdict = "unclear", f"{what} on {changed}: not enough data to judge."
        else:
            ecpm_txt = f"eCPM {fmt_pct(res.ecpm_change)}, fill {fmt_pct(res.fill_change)}"
            if have < MIN_TEST_DAYS:
                decision = "too_early"
                lead = f"Too early to call ({have} day(s) of data), but so far "
            elif abs(effect) < 0.03:
                decision, lead = "no_clear_effect", "No clear effect: "
            elif effect > 0:
                decision, lead = "keep", "It paid off: "
            else:
                decision, lead = "roll_back", "It cost revenue: "
            verdict = (
                f"{what} on {changed}. {lead}revenue per 1,000 requests moved {fmt_pct(res.rpm_change)}"
                + (
                    f" while the rest of the account moved {fmt_pct(res.control_rpm_change)}"
                    if control_before is not None
                    else ""
                )
                + f", an effect of {fmt_pct(effect)} or about {per_day:+,.2f} {cur} a day ({ecpm_txt})."
            )
            be = res.break_even_fill
            if be is not None and after.fill is not None and decision == "roll_back":
                verdict += (
                    f" At the new eCPM, fill had to stay above {be:.1%} to break even; it is "
                    f"{after.fill:.1%}."
                )
            if decision == "roll_back":
                verdict += " Roll the floor back, or test a midpoint."
        return {
            "verdict": verdict,
            "decision": decision,
            "scope": sc.label(),
            "platform": c.platform.value,
            "timezone": c.timezone,
            "change": None if event is None else {
                "at": event.at.isoformat(),
                "entity_id": event.entity_id,
                "entity_name": event.entity_name,
                "old": event.old_value,
                "new": event.new_value,
                "user": event.user,
            },
            "changed_on": changed.isoformat(),
            "before": {"start": before_start.isoformat(), "end": before_end.isoformat(), **_side(before, cur)},
            "after": {"start": after_start.isoformat(), "end": after_end.isoformat(), **_side(after, cur)},
            "change_in": {
                "revenue_per_1000_requests": _r(res.rpm_change),
                "ecpm": _r(res.ecpm_change),
                "fill_rate": _r(res.fill_change),
            },
            "control": None if control_before is None or control_after is None else {
                "before": _side(control_before, cur),
                "after": _side(control_after, cur),
                "change_in_revenue_per_1000_requests": _r(res.control_rpm_change),
            },
            "effect_of_floor": _r(effect),
            "revenue_per_day_effect": None if per_day is None else money(per_day, cur),
            "break_even_fill": _r(res.break_even_fill),
            "assumptions": notes,
        }  # fmt: skip

    for fn in (floor_landscape, floor_simulate, floor_test_review):
        fn.__doc__ = (fn.__doc__ or "").format(scope_help=SCOPE_HELP, range_words=RANGE_WORDS)
    groups = ("yield",)
    return [
        ToolSpec("floor_breakeven", floor_breakeven, groups, title="Break-even fill"),
        ToolSpec("floor_landscape", floor_landscape, groups, title="Bid landscape by price band"),
        ToolSpec("floor_simulate", floor_simulate, groups, title="Simulate a floor change"),
        ToolSpec("floor_test_review", floor_test_review, groups, title="Review a floor test"),
    ]


def _after_change(c: Connector, sc: Scope, start: date, end: date, notes: list[str]) -> date:
    """If the floor changed inside the window, start the day after: older days ran on another floor."""
    zone = ZoneInfo(c.timezone)
    ev = _last_floor_change(c, sc, end)
    if ev is None:
        return start
    day: date = ev.at.astimezone(zone).date()
    if start <= day < end:
        notes.append(
            f"The floor changed on {day} ({ev.old_value} → {ev.new_value}), so the period starts "
            f"on {day + timedelta(days=1)}: earlier days ran on the old floor."
        )
        return day + timedelta(days=1)
    return start


def _r(x: float | None) -> float | None:
    return None if x is None else round(x, 4)


def _nice_width(ecpm: float) -> float:
    for w in (0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0):
        if ecpm / w <= 6:
            return w
    return 20.0


def _last_floor_change(c: Connector, sc: Scope, yesterday: date) -> Any:
    zone = ZoneInfo(c.timezone)
    end = datetime.combine(yesterday, time.max, zone)
    events = [
        e
        for e in c.changes(end - timedelta(days=90), end)
        if (e.field or "").lower() in ("floor", "rate")
    ]
    floor_types = (EntityType.PRICING_RULE, EntityType.SUPPLY_TAG, EntityType.AD_UNIT)
    events = [e for e in events if e.entity_type in floor_types and e.action != "create"]
    if sc.rule is not None:
        events = [e for e in events if e.entity_id == sc.rule.id]
    elif Dimension.AD_UNIT in sc.filters:
        units = set(sc.filters[Dimension.AD_UNIT])
        keep = []
        for e in events:
            ent = c.entity(e.entity_id)
            covered = set(ent.attributes.get("targeted_units") or []) if ent else set()
            if e.entity_id in units or covered & units:
                keep.append(e)
        events = keep
    return max(events, key=lambda e: e.at) if events else None

"""Floor and Pricing Lab maths: break-even fill, a bid landscape by price band, a floor simulation
and a before/after test with a control group.

Nothing here talks to an ad server. The tools in ``openads_core.tools.floors`` feed it report rows.

The landscape comes from one of two places:

- a bid-range report the user exports (real bids per price band), or
- an estimate: each demand source's impressions are spread around its average eCPM on a lognormal
  curve. That is an assumption, and every result built on it says so.
"""

from __future__ import annotations

import csv
import io
import math
import re
from dataclasses import dataclass, field

#: Spread of prices around a demand source's average eCPM (log scale) when no bid report is given.
DEFAULT_SIGMA = 0.45
#: Share of buyers assumed to move their bid when a floor moves, when the user does not say.
DEFAULT_REBID = 0.5
# How far a buyer follows a floor up. Up to REBID_REACH times what they paid, the full rebid_share
# comes back; beyond that it fades in a straight line to nobody at REBID_LIMIT times the old price.
REBID_REACH = 2.0
REBID_LIMIT = 4.0
#: Width of the fine bands the estimate is built from, as a share of the top price.
FINE_STEPS = 400


def break_even_fill(current_fill: float, current_ecpm: float, new_ecpm: float) -> float | None:
    """The fill rate at which a new eCPM earns exactly what the current fill and eCPM earn.

    Revenue per request = fill × eCPM, so break-even fill = current fill × current eCPM / new eCPM.
    75% fill at eCPM 2.00, moving to eCPM 2.40, breaks even at 62.5% fill. Use impression eCPM.
    """
    if new_ecpm <= 0 or current_ecpm < 0 or current_fill < 0:
        return None
    return current_fill * current_ecpm / new_ecpm


def _phi(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


@dataclass(frozen=True)
class Source:
    """One demand source in scope: a line item, yield partner or demand tag."""

    name: str
    impressions: float
    revenue: float

    @property
    def ecpm(self) -> float:
        return self.revenue / self.impressions * 1000 if self.impressions else 0.0


@dataclass
class Band:
    """Impressions and revenue won at prices in [low, high). In an estimate, ``below`` counts
    impressions that clear at the current floor today but would price in this band without it."""

    low: float
    high: float
    impressions: float = 0.0
    revenue: float = 0.0
    bids: float = 0.0
    below: float = 0.0

    @property
    def mid(self) -> float:
        return (self.low + self.high) / 2

    @property
    def ecpm(self) -> float:
        return self.revenue / self.impressions * 1000 if self.impressions else self.mid


def estimate_bands(
    sources: list[Source], current_floor: float = 0.0, sigma: float = DEFAULT_SIGMA
) -> list[Band]:
    """Spread each source's impressions over fine price bands.

    Each source has a "natural" price curve (lognormal). Impressions whose natural price is under
    the current floor clear at the floor: they are counted in the floor's band, and ``below``
    remembers where they would price without it. The curve is fitted so the source's average,
    with those impressions at the floor, equals its eCPM; revenue is then rescaled to be exact.
    """
    live = [s for s in sources if s.impressions > 0 and s.revenue > 0]
    if not live:
        return []
    top = max(max(s.ecpm for s in live) * 4, current_floor * 3, 1.0)
    step = top / FINE_STEPS
    bands = [Band(round(i * step, 6), round((i + 1) * step, 6)) for i in range(FINE_STEPS)]
    for s in live:
        # A source that clears at or under the floor on average is not bound by it.
        floor_s = current_floor if s.ecpm > current_floor * 1.02 else 0.0
        mu = _fit_mu(s.ecpm, floor_s, sigma)
        at_floor = next((b for b in bands if b.low <= floor_s < b.high), bands[0])
        parts: list[tuple[Band, float, float]] = []  # band, impressions, revenue
        for b in bands:
            lo, hi = b.low, b.high
            if hi <= floor_s:
                n = s.impressions * (_cdf(hi, mu, sigma) - _cdf(lo, mu, sigma))
                b.below += n
                parts.append((at_floor, n, n * floor_s / 1000))
                continue
            if lo < floor_s:
                n = s.impressions * (_cdf(floor_s, mu, sigma) - _cdf(lo, mu, sigma))
                b.below += n
                parts.append((at_floor, n, n * floor_s / 1000))
                lo = floor_s
            n = s.impressions * (_cdf(hi, mu, sigma) - _cdf(lo, mu, sigma))
            if n > 0:
                parts.append((b, n, s.impressions * _partial(lo, hi, mu, sigma) / 1000))
        tail = s.impressions - sum(n for _, n, _ in parts)  # prices above the top band
        if tail > 0:
            parts.append((bands[-1], tail, tail * bands[-1].high / 1000))
        scale = s.revenue / (sum(r for _, _, r in parts) or 1.0)
        for b, n, r in parts:
            b.impressions += n
            b.revenue += r * scale
    return bands


def unbound_sources(sources: list[Source], current_floor: float) -> list[Source]:
    """Sources whose average eCPM is at or under the floor: the floor does not seem to bind them."""
    if current_floor <= 0:
        return []
    return [s for s in sources if s.impressions > 0 and 0 < s.ecpm <= current_floor * 1.02]


def _cdf(x: float, mu: float, sigma: float) -> float:
    return 0.0 if x <= 0 else _phi((math.log(x) - mu) / sigma)


def _partial(lo: float, hi: float, mu: float, sigma: float) -> float:
    """E[p · 1(lo ≤ p < hi)] for a lognormal price."""
    m = math.exp(mu + sigma * sigma / 2)

    def part(x: float) -> float:
        return 0.0 if x <= 0 else m * _phi((math.log(x) - mu - sigma * sigma) / sigma)

    return part(hi) - part(lo)


def _fit_mu(ecpm: float, floor: float, sigma: float) -> float:
    """mu such that the average price, with prices under ``floor`` lifted to the floor, is ``ecpm``."""
    plain = math.log(ecpm) - sigma * sigma / 2
    if floor <= 0 or ecpm <= floor:
        return plain
    lo, hi = plain - 8.0, plain
    for _ in range(60):
        mid = (lo + hi) / 2
        mean = floor * _cdf(floor, mid, sigma) + _partial(floor, math.inf, mid, sigma)
        if mean > ecpm:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2


_NUM = re.compile(r"-?\d+(?:[.,]\d+)?")
_BAND_COLS = (
    "bid range",
    "bid_range",
    "price band",
    "price_band",
    "band",
    "bucket",
    "price bucket",
    "cpm range",
)
_COLS = {
    "bids": ("bids", "bid count", "bids in auction", "bid responses"),
    "impressions": ("impressions", "wins", "winning bids", "bids won", "matched requests"),
    "revenue": ("revenue", "estimated revenue", "earnings", "spend"),
}


def parse_bid_report(text: str) -> tuple[list[Band], list[str]]:
    """Read a bid-range export: one row per price band with bids and, where the report has them,
    winning bids or impressions and revenue. Band labels like "1.00 - 1.50", "$2-$3" or "10+" work."""
    notes: list[str] = []
    rows = list(csv.DictReader(io.StringIO(text.lstrip("﻿"))))
    if not rows:
        raise ValueError("the bid report has no rows")
    cols = {(k or "").strip().lower(): k for k in rows[0]}
    band_col = next((cols[c] for c in _BAND_COLS if c in cols), None)
    if band_col is None:
        raise ValueError(
            f"the bid report needs a price band column, one of: {', '.join(_BAND_COLS)}"
        )
    found = {m: next((cols[c] for c in names if c in cols), None) for m, names in _COLS.items()}
    if not found["bids"] and not found["impressions"]:
        raise ValueError("the bid report needs a bids column or an impressions / wins column")
    merged: dict[tuple[float, float], Band] = {}
    for r in rows:
        nums = [
            float(n.replace(",", ".")) for n in _NUM.findall((r[band_col] or "").replace(",", ""))
        ]
        if not nums:
            continue
        low = nums[0]
        high = nums[1] if len(nums) > 1 else (low * 1.5 if low else 1.0)
        if high <= low:
            continue
        b = merged.setdefault((low, high), Band(low, high))
        b.bids += _f(r.get(found["bids"] or ""))
        b.impressions += _f(r.get(found["impressions"] or ""))
        b.revenue += _f(r.get(found["revenue"] or ""))
    bands = [merged[k] for k in sorted(merged)]
    if not bands:
        raise ValueError("no price band in the bid report could be read")
    if not found["impressions"]:
        notes.append(
            "The bid report has no wins column, so every bid is counted as a possible impression."
        )
        for b in bands:
            b.impressions = b.bids
    if not found["revenue"]:
        notes.append("The bid report has no revenue column: each band is priced at its midpoint.")
        for b in bands:
            b.revenue = b.impressions * b.mid / 1000
    return bands, notes


def _f(v: object) -> float:
    m = _NUM.search(str(v or "").replace(",", ""))
    return float(m.group()) if m else 0.0


def regroup(bands: list[Band], width: float, top: float | None = None) -> list[Band]:
    """Fine bands → display bands of ``width`` (the last one is open-ended above ``top``)."""
    if not bands or width <= 0:
        return []
    live = [b for b in bands if b.impressions or b.below or b.bids]
    if not live:
        return []
    top = top if top is not None else max(b.high for b in live)
    n = max(1, min(40, math.ceil(top / width)))
    out = [Band(round(i * width, 4), round((i + 1) * width, 4)) for i in range(n)]
    for b in live:
        tgt = out[min(n - 1, int(b.mid // width))]
        tgt.impressions += b.impressions
        tgt.revenue += b.revenue
        tgt.bids += b.bids
        tgt.below += b.below
    return out


@dataclass
class Simulation:
    current_floor: float
    new_floor: float
    requests: float
    impressions: float
    revenue: float
    other_impressions: float  # demand the floor does not touch (direct, house)
    other_revenue: float
    new_impressions: float = 0.0
    new_revenue: float = 0.0
    lost_impressions: float = 0.0
    lost_revenue: float = 0.0
    rebid_impressions: float = 0.0
    fallback_impressions: float = 0.0
    gained_impressions: float = 0.0
    repriced_impressions: float = 0.0
    notes: list[str] = field(default_factory=list)

    @property
    def fill(self) -> float | None:
        return self.impressions / self.requests if self.requests else None

    @property
    def new_fill(self) -> float | None:
        return self.new_impressions / self.requests if self.requests else None

    @property
    def ecpm(self) -> float | None:
        return self.revenue / self.impressions * 1000 if self.impressions else None

    @property
    def new_ecpm(self) -> float | None:
        return self.new_revenue / self.new_impressions * 1000 if self.new_impressions else None

    @property
    def change(self) -> float:
        return self.new_revenue - self.revenue

    @property
    def break_even_fill(self) -> float | None:
        if self.fill is None or self.ecpm is None or not self.new_ecpm:
            return None
        return break_even_fill(self.fill, self.ecpm, self.new_ecpm)


def simulate(
    bands: list[Band],
    *,
    current_floor: float,
    new_floor: float,
    requests: float,
    other_impressions: float = 0.0,
    other_revenue: float = 0.0,
    rebid_share: float = DEFAULT_REBID,
    fallback_fill: float = 0.0,
    fallback_ecpm: float = 0.0,
) -> Simulation:
    """What the scope would have earned over the same period with ``new_floor``.

    Raising: impressions priced under the new floor are lost. ``rebid_share`` of them come back at
    the new floor (buyers that raise their bid to clear it); of the rest, ``fallback_fill`` is
    picked up by other demand at ``fallback_ecpm``. Higher-priced impressions keep their price.

    Lowering is the mirror image. Impressions held at the old floor drop to their natural price for
    the buyers that adapt (``rebid_share``), and the demand the old floor shut out comes back into
    unfilled requests. With a real bid report, the bids between the two floors are used directly.
    """
    if new_floor < 0 or current_floor < 0:
        raise ValueError("floors cannot be negative")
    if not 0 <= rebid_share <= 1 or not 0 <= fallback_fill <= 1:
        raise ValueError("rebid_share and fallback_fill are fractions between 0 and 1")
    imps = sum(b.impressions for b in bands)
    rev = sum(b.revenue for b in bands)
    sim = Simulation(
        current_floor=current_floor,
        new_floor=new_floor,
        requests=requests,
        impressions=imps + other_impressions,
        revenue=rev + other_revenue,
        other_impressions=other_impressions,
        other_revenue=other_revenue,
    )
    kept_i, kept_r = imps, rev
    out_of_reach = 0.0
    if new_floor > current_floor:
        for b in bands:
            share = _overlap(b, 0.0, new_floor)
            if share <= 0:
                continue
            sim.lost_impressions += b.impressions * share
            # Within a band the cheaper part is lost first; price it from the band's low edge.
            lost_price = (b.low + min(b.high, new_floor)) / 2 if share < 1 else b.ecpm
            sim.lost_revenue += min(b.revenue, b.impressions * share * lost_price / 1000)
            reach = rebid_reach(lost_price, new_floor)
            sim.rebid_impressions += b.impressions * share * rebid_share * reach
            out_of_reach += b.impressions * share * (1 - reach)
        kept_i -= sim.lost_impressions
        kept_r -= sim.lost_revenue
        if rebid_share and sim.lost_impressions and out_of_reach / sim.lost_impressions > 0.05:
            sim.notes.append(
                f"{out_of_reach / sim.lost_impressions:.0%} of the impressions under the new floor "
                f"were priced so far below it that few or none are assumed to rebid (buyers follow "
                f"a floor up to {REBID_REACH:g}x their old price, fading to none at {REBID_LIMIT:g}x)."
            )
        sim.fallback_impressions = (sim.lost_impressions - sim.rebid_impressions) * fallback_fill
        kept_i += sim.rebid_impressions + sim.fallback_impressions
        kept_r += (
            sim.rebid_impressions * new_floor / 1000
            + sim.fallback_impressions * fallback_ecpm / 1000
        )
    elif new_floor < current_floor:
        unfilled = max(0.0, requests - sim.impressions)
        estimated = any(b.below for b in bands)
        wanted: list[tuple[Band, float]] = []
        for b in bands:
            share = _overlap(b, new_floor, current_floor)
            if share <= 0:
                continue
            price = max(b.mid, new_floor)
            if estimated:
                # Impressions clearing at the old floor whose natural price is lower: the buyers
                # that adapt (rebid_share) shade down to it.
                held = b.below * share
                sim.repriced_impressions += held * rebid_share
                kept_r -= held * rebid_share * (current_floor - price) / 1000
                # For each buyer that adapted to the old floor, (1 - r) / r did not and were lost.
                latent = held * (1 - rebid_share) / max(rebid_share, 0.25)
            else:
                # Real bids under the floor: they can only win requests nothing else fills.
                latent = b.bids * share * (unfilled / requests if requests else 0.0)
            if latent > 0:
                wanted.append((b, latent))
        total = sum(n for _, n in wanted)
        take = min(1.0, unfilled / total) if total else 0.0
        for b, n in wanted:
            got = n * take
            sim.gained_impressions += got
            kept_i += got
            kept_r += got * max(b.mid, new_floor) / 1000
        if total > unfilled:
            sim.notes.append(
                "More demand sits between the two floors than there are unfilled requests, so the gain "
                "is capped at the unfilled requests."
            )
    sim.new_impressions = kept_i + other_impressions
    sim.new_revenue = kept_r + other_revenue
    return sim


def rebid_reach(price: float, new_floor: float) -> float:
    """Share (0 to 1) of the rebid_share that still applies when a buyer who paid ``price`` would
    have to pay ``new_floor``: all of it up to REBID_REACH times the price, none past REBID_LIMIT.
    """
    if price <= 0:
        return 0.0
    ratio = new_floor / price
    if ratio <= REBID_REACH:
        return 1.0
    return max(0.0, (REBID_LIMIT - ratio) / (REBID_LIMIT - REBID_REACH))


def _overlap(b: Band, lo: float, hi: float) -> float:
    """Share of band ``b`` that lies in [lo, hi), assuming prices are even inside the band."""
    width = b.high - b.low
    if width <= 0:
        return 0.0
    return max(0.0, min(b.high, hi) - max(b.low, lo)) / width


@dataclass(frozen=True)
class Window:
    """Totals for one group over one window."""

    requests: float
    impressions: float
    revenue: float
    days: int

    @property
    def fill(self) -> float | None:
        return self.impressions / self.requests if self.requests else None

    @property
    def ecpm(self) -> float | None:
        return self.revenue / self.impressions * 1000 if self.impressions else None

    @property
    def rpm(self) -> float | None:
        return self.revenue / self.requests * 1000 if self.requests else None

    @property
    def revenue_per_day(self) -> float:
        return self.revenue / self.days if self.days else 0.0


@dataclass(frozen=True)
class TestResult:
    """A floor change judged on revenue per 1,000 requests against a control group."""

    __test__ = False  # not a pytest class

    before: Window
    after: Window
    control_before: Window | None
    control_after: Window | None

    @property
    def rpm_change(self) -> float | None:
        return _chg(self.after.rpm, self.before.rpm)

    @property
    def ecpm_change(self) -> float | None:
        return _chg(self.after.ecpm, self.before.ecpm)

    @property
    def fill_change(self) -> float | None:
        return _chg(self.after.fill, self.before.fill)

    @property
    def control_rpm_change(self) -> float | None:
        if self.control_before is None or self.control_after is None:
            return None
        return _chg(self.control_after.rpm, self.control_before.rpm)

    @property
    def effect(self) -> float | None:
        """RPM change caused by the floor: the scope's change with the control's change taken out."""
        if self.rpm_change is None:
            return None
        market = self.control_rpm_change or 0.0
        return (1 + self.rpm_change) / (1 + market) - 1 if market > -1 else None

    @property
    def revenue_per_day_effect(self) -> float | None:
        """Revenue per day gained or lost, at the requests the scope gets now."""
        if self.effect is None or self.after.rpm is None:
            return None
        expected_rpm = self.after.rpm / (1 + self.effect) if self.effect > -1 else None
        if expected_rpm is None:
            return None
        return (self.after.rpm - expected_rpm) * self.after.requests / 1000 / self.after.days

    @property
    def break_even_fill(self) -> float | None:
        if self.before.fill is None or self.before.ecpm is None or not self.after.ecpm:
            return None
        return break_even_fill(self.before.fill, self.before.ecpm, self.after.ecpm)


def _chg(new: float | None, old: float | None) -> float | None:
    return None if new is None or not old else (new - old) / old

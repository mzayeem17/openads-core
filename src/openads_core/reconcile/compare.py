"""Line up both sides on the same keys and measure the gap.

Gap = (ad server − partner) / ad server. A positive gap means the partner counted fewer.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, fields
from datetime import date

KEY_FIELDS = ("entity", "date", "device", "country")


@dataclass(frozen=True)
class Key:
    entity: str
    date: date | None = None
    device: str | None = None
    country: str | None = None

    def project(self, by: tuple[str, ...]) -> Key:
        return Key(
            entity=self.entity if "entity" in by else "*",
            date=self.date if "date" in by else None,
            device=self.device if "device" in by else None,
            country=self.country if "country" in by else None,
        )


@dataclass
class Cell:
    ours: float = 0.0
    theirs: float = 0.0
    ours_revenue: float = 0.0
    theirs_spend: float | None = None
    ours_viewable: float = 0.0
    ours_measurable: float = 0.0
    theirs_viewable: float | None = None
    theirs_measured: float | None = None
    theirs_ivt: float | None = None
    theirs_gross: float | None = None
    ours_clicks: float = 0.0
    theirs_clicks: float | None = None

    def add(self, other: Cell) -> None:
        for f in fields(self):
            a, b = getattr(self, f.name), getattr(other, f.name)
            if b is None:
                continue
            setattr(self, f.name, (a or 0.0) + b)

    @property
    def gap(self) -> float | None:
        return gap(self.ours, self.theirs)

    @property
    def revenue_gap(self) -> float | None:
        if self.theirs_spend is None:
            return None
        return gap(self.ours_revenue, self.theirs_spend)

    @property
    def ivt_share(self) -> float | None:
        """IVT the partner removed, as a share of what it saw before filtering."""
        if self.theirs_ivt is None:
            return None
        base = self.theirs_gross if self.theirs_gross else self.theirs + self.theirs_ivt
        return self.theirs_ivt / base if base else None


def gap(ours: float, theirs: float) -> float | None:
    if not ours:
        return None if not theirs else -1.0
    return (ours - theirs) / ours


Ledger = dict[Key, Cell]


def rollup(ledger: Ledger, by: tuple[str, ...]) -> dict[Key, Cell]:
    out: dict[Key, Cell] = defaultdict(Cell)
    for k, c in ledger.items():
        out[k.project(by)].add(c)
    return dict(out)


def flagged(cells: dict[Key, Cell], threshold: float, min_volume: float) -> list[tuple[Key, Cell]]:
    """Cells over the threshold with enough volume to matter, largest absolute gap in units "
    "first."""
    out = [
        (k, c)
        for k, c in cells.items()
        if c.gap is not None and abs(c.gap) > threshold and max(c.ours, c.theirs) >= min_volume
    ]
    out.sort(key=lambda kc: -abs(kc[1].ours - kc[1].theirs))
    return out


def status(c: Cell, threshold: float, min_volume: float) -> str:
    g = c.gap
    if max(c.ours, c.theirs) < min_volume:
        return "low volume"
    if g is None:
        return "no data"
    if abs(g) <= threshold:
        return "within threshold"
    return "partner lower" if g > 0 else "partner higher"

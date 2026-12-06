"""Monthly billing view: what each partner should pay under the agreed terms, and the clawback risk.

Terms:
* ``ad_server``                   – the partner pays on the ad server's numbers
* ``partner``                     – the partner pays on its own numbers
* ``ad_server_within_tolerance``  – ad server numbers while the gap is within ``tolerance``;
                                    above it, the partner's (the usual IO clause)
* ``lower``                       – whichever count is lower
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from openads_core.reconcile.compare import Cell, Key, gap

TERMS = ("ad_server", "partner", "ad_server_within_tolerance", "lower")


@dataclass
class BillingLine:
    month: str
    group: str
    entities: list[str]
    cell: Cell
    payable_basis: str
    invoiced: float
    payable: float
    partner_revenue_estimated: bool

    @property
    def clawback(self) -> float:
        return max(0.0, self.invoiced - self.payable)

    def as_dict(self, currency: str) -> dict[str, Any]:
        def m(x: float) -> dict[str, Any]:
            return {"amount": round(x, 2), "currency": currency}

        return {
            "month": self.month,
            "partner": self.group,
            "entities": self.entities,
            "ad_server_impressions": round(self.cell.ours),
            "partner_impressions": round(self.cell.theirs),
            "gap": None if self.cell.gap is None else round(self.cell.gap, 4),
            "ad_server_revenue": m(self.cell.ours_revenue),
            "partner_revenue": m(self._partner_revenue()),
            "partner_revenue_estimated": self.partner_revenue_estimated,
            "billed_on": self.payable_basis,
            "invoiced": m(self.invoiced),
            "payable": m(self.payable),
            "clawback_risk": m(self.clawback),
        }

    def _partner_revenue(self) -> float:
        return partner_revenue(self.cell)[0]


def partner_revenue(c: Cell) -> tuple[float, bool]:
    """The partner's spend if reported, else ad-server revenue scaled by the impression ratio."""
    if c.theirs_spend is not None:
        return c.theirs_spend, False
    if not c.ours:
        return 0.0, True
    return c.ours_revenue * c.theirs / c.ours, True


def billing(
    cells: dict[Key, Cell],
    groups: dict[str, str],
    *,
    terms: str = "ad_server_within_tolerance",
    tolerance: float = 0.10,
) -> list[BillingLine]:
    """``cells`` keyed by (entity, date); ``groups`` maps entity id -> partner or advertiser."""
    if terms not in TERMS:
        raise ValueError(f"terms must be one of {', '.join(TERMS)}")
    per: dict[tuple[str, str], Cell] = defaultdict(Cell)
    members: dict[tuple[str, str], set[str]] = defaultdict(set)
    for k, c in cells.items():
        month = k.date.strftime("%Y-%m") if k.date else "all"
        g = groups.get(k.entity, k.entity)
        per[(month, g)].add(c)
        members[(month, g)].add(k.entity)
    out = []
    for (month, g), c in sorted(per.items()):
        theirs_rev, estimated = partner_revenue(c)
        g_ = gap(c.ours, c.theirs)
        if terms == "ad_server":
            basis, payable = "ad server", c.ours_revenue
        elif terms == "partner":
            basis, payable = "partner", theirs_rev
        elif terms == "lower":
            basis, payable = (
                ("partner", theirs_rev)
                if theirs_rev < c.ours_revenue
                else ("ad server", c.ours_revenue)
            )
        elif g_ is not None and abs(g_) > tolerance:
            basis, payable = f"partner (gap over {tolerance * 100:.0f}%)", theirs_rev
        else:
            basis, payable = f"ad server (gap within {tolerance * 100:.0f}%)", c.ours_revenue
        out.append(
            BillingLine(
                month=month,
                group=g,
                entities=sorted(members[(month, g)]),
                cell=c,
                payable_basis=basis,
                invoiced=c.ours_revenue,
                payable=payable,
                partner_revenue_estimated=estimated,
            )
        )
    return out

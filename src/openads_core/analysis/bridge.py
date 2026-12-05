"""Revenue bridge: split a revenue change into request, fill and eCPM effects.

Revenue = requests × fill × eCPM / 1000. The log-mean Divisia index (LMDI) gives each factor a
share of the change that adds up to the total exactly, with no leftover "interaction" term and
no dependence on the order of the factors.
"""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class Side:
    requests: float
    impressions: float
    revenue: float

    @property
    def fill(self) -> float:
        return self.impressions / self.requests if self.requests else 0.0

    @property
    def ecpm(self) -> float:
        return self.revenue / self.impressions * 1000 if self.impressions else 0.0


@dataclass(frozen=True)
class Bridge:
    before: Side
    after: Side
    requests_effect: float
    fill_effect: float
    ecpm_effect: float
    method: str

    @property
    def change(self) -> float:
        return self.after.revenue - self.before.revenue

    @property
    def main_driver(self) -> str:
        effects = {
            "requests": self.requests_effect,
            "fill": self.fill_effect,
            "ecpm": self.ecpm_effect,
        }
        sign = -1 if self.change < 0 else 1
        return max(effects, key=lambda k: sign * effects[k])

    def as_dict(self) -> dict[str, float | str]:
        return {
            "change": round(self.change, 2),
            "requests_effect": round(self.requests_effect, 2),
            "fill_effect": round(self.fill_effect, 2),
            "ecpm_effect": round(self.ecpm_effect, 2),
            "main_driver": self.main_driver,
            "method": self.method,
        }


def _logmean(a: float, b: float) -> float:
    if a == b:
        return a
    return (a - b) / (math.log(a) - math.log(b))


def revenue_bridge(before: Side, after: Side) -> Bridge:
    """LMDI split when every factor is positive on both sides; otherwise a sequential split
    (requests, then fill, then eCPM) that still adds up exactly."""
    b = (before.requests, before.fill, before.ecpm)
    a = (after.requests, after.fill, after.ecpm)
    if all(x > 0 for x in b + a) and before.revenue > 0 and after.revenue > 0:
        w = _logmean(after.revenue, before.revenue)
        eff = [w * math.log(x1 / x0) for x0, x1 in zip(b, a, strict=True)]
        # Rounding drift from requests×fill×eCPM vs reported revenue: put it on eCPM.
        eff[2] += (after.revenue - before.revenue) - sum(eff)
        return Bridge(before, after, eff[0], eff[1], eff[2], "lmdi")
    r0 = b[0] * b[1] * b[2] / 1000
    r1 = a[0] * b[1] * b[2] / 1000
    r2 = a[0] * a[1] * b[2] / 1000
    req, fill = r1 - r0, r2 - r1
    ecpm = (after.revenue - before.revenue) - req - fill
    return Bridge(before, after, req, fill, ecpm, "sequential")

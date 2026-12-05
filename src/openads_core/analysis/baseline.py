"""Weekday-aware baselines and anomaly scores.

The expected value for a day is the mean of the same weekday over the previous ``weeks`` weeks.
The normal spread is the relative scatter of each day in the 28-day window around the mean of the
other same-weekday days in that window, floored at ``MIN_SPREAD`` so a very quiet series does
not flag every wobble.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta

MIN_SPREAD = 0.03
DEFAULT_Z = 3.0


@dataclass(frozen=True)
class Baseline:
    actual: float | None
    expected: float | None
    spread: float  # relative standard deviation (fraction)
    history_days: int

    @property
    def change(self) -> float | None:
        """Relative change of actual vs expected (fraction)."""
        if self.actual is None or not self.expected:
            return None
        return self.actual / self.expected - 1

    @property
    def z(self) -> float | None:
        c = self.change
        return None if c is None else c / self.spread

    @property
    def low(self) -> float | None:
        return None if self.expected is None else self.expected * (1 - DEFAULT_Z * self.spread)

    @property
    def high(self) -> float | None:
        return None if self.expected is None else self.expected * (1 + DEFAULT_Z * self.spread)

    def is_anomaly(self, z: float = DEFAULT_Z) -> bool:
        s = self.z
        return s is not None and abs(s) >= z


def same_weekdays(target: date, weeks: int = 4) -> list[date]:
    return [target - timedelta(days=7 * k) for k in range(1, weeks + 1)]


def weekday_baseline(series: Mapping[date, float | None], target: date, weeks: int = 4) -> Baseline:
    """Baseline for ``target`` from a daily series (missing days are skipped)."""
    hist = [v for d in same_weekdays(target, weeks) if (v := series.get(d)) is not None]
    expected = sum(hist) / len(hist) if hist else None
    window = [target - timedelta(days=i) for i in range(1, 7 * weeks + 1)]
    residuals: list[float] = []
    for d in window:
        v = series.get(d)
        if v is None:
            continue
        peers = [
            p
            for k in range(-weeks, weeks + 1)
            if k
            and (pd := d + timedelta(days=7 * k)) in window
            and (p := series.get(pd)) is not None
        ]
        if peers:
            ref = sum(peers) / len(peers)
            if ref:
                residuals.append(v / ref - 1)
    spread = MIN_SPREAD
    if len(residuals) >= 2:
        mean = sum(residuals) / len(residuals)
        sd = math.sqrt(sum((r - mean) ** 2 for r in residuals) / (len(residuals) - 1))
        spread = max(sd, MIN_SPREAD)
    return Baseline(series.get(target), expected, spread, len(hist))

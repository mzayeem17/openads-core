"""Likely causes of a revenue change: recent changes in the account and known outside causes."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from openads_core.model import ChangeEvent, Dimension, Entity

# Consent rules (GDPR / UK GDPR) mostly bite in these markets.
CONSENT_MARKETS = {
    "GB", "AT", "BE", "BG", "HR", "CY", "CZ", "DK", "EE", "FI", "FR", "DE", "GR", "HU", "IE",
    "IT", "LV", "LT", "LU", "MT", "NL", "PL", "PT", "RO", "SK", "SI", "ES", "SE", "NO", "IS",
    "LI", "CH",
}  # fmt: skip
GOOGLE_WORDS = ("google", "adx", "ad exchange", "adsense")


@dataclass(frozen=True)
class ScoredChange:
    event: ChangeEvent
    score: float
    reason: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "score": round(self.score, 2),
            "reason": self.reason,
            **self.event.model_dump(mode="json"),
        }


def _hours(td: timedelta) -> str:
    mins = int(abs(td.total_seconds()) // 60)
    h, m = divmod(mins, 60)
    return f"{h} h {m:02d} min" if h else f"{m} min"


def _text(entity: Entity | None, ev: ChangeEvent) -> str:
    parts = [ev.entity_id, ev.entity_name, ev.field or "", ev.new_value or "", ev.old_value or ""]
    if entity:
        parts += [entity.name, *(str(v) for v in entity.attributes.values())]
    return " ".join(parts).lower()


def score_changes(
    events: list[ChangeEvent],
    started_at: datetime,
    path: dict[Dimension, str],
    affected: set[str],
    entities: dict[str, Entity],
) -> list[ScoredChange]:
    """Rank changes by how close before the start they happened and how much they overlap the
    affected slice. ``affected`` holds ids and names of the items that lost the most."""
    affected_l = {a.lower() for a in affected}
    path_l = [v.lower() for v in path.values()]
    out = []
    for ev in events:
        delta = started_at - ev.at
        if timedelta(0) <= delta < timedelta(minutes=1):
            timing, when = 1.0, "right when the drop started"
        elif delta >= timedelta(0):
            timing = math.exp(-delta.total_seconds() / 3600 / 6)
            when = f"{_hours(delta)} before the drop started"
        else:
            timing = 0.1
            when = f"{_hours(delta)} after the drop started"
        text = _text(entities.get(ev.entity_id), ev)
        if ev.entity_id.lower() in affected_l or ev.entity_name.lower() in affected_l:
            overlap, why = 1.0, f"touches {ev.entity_name}, one of the items that lost the most"
        elif hits := [v for v in path_l if v in text]:
            overlap, why = 0.6, f"touches the affected slice ({', '.join(hits)})"
        else:
            overlap, why = 0.15, "no direct link to the affected slice"
        out.append(ScoredChange(ev, timing * overlap, f"{when}; {why}"))
    out.sort(key=lambda s: -s.score)
    return out


def outside_causes(
    path: dict[Dimension, str],
    driver: str,
    start_hour: int | None,
    google_share: float,
) -> list[dict[str, str]]:
    """Known causes outside the ad server's change log, marked likely / possible / less likely
    from the shape of the drop. ``google_share`` is Google demand's share of the lost revenue."""
    partner = path.get(Dimension.DEMAND_PARTNER, "")
    is_google = any(w in partner.lower() for w in GOOGLE_WORDS) or google_share >= 0.6
    country = path.get(Dimension.COUNTRY, "")
    one_site = Dimension.SITE in path or Dimension.AD_UNIT in path
    one_device = Dimension.DEVICE in path
    midnight = start_hour is not None and start_hour <= 1
    out = []

    def add(cause: str, status: str, evidence: str, check: str) -> None:
        out.append({"cause": cause, "status": status, "evidence": evidence, "how_to_check": check})

    if is_google and driver == "fill":
        add(
            "Limited ads / invalid-traffic restriction (Google)",
            "possible",
            "Google demand lost fill while requests held.",
            "Ad Manager → Policy center and the account's 'limited ads serving' notice.",
        )
    else:
        add(
            "Limited ads / invalid-traffic restriction (Google)",
            "less likely",
            "The loss is not concentrated on Google demand's fill.",
            "Ad Manager → Policy center.",
        )
    if is_google and one_site and not one_device:
        status, ev = "possible", "Google demand dropped on one site across devices."
    elif is_google and one_site:
        status, ev = "less likely", "Policy actions usually hit every device, not just one."
    else:
        status, ev = "less likely", "The drop is not limited to one site's Google demand."
    add(
        "Policy violation on a site or page",
        status,
        ev,
        "Ad Manager → Policy center → filter by site; check for disabled ad serving.",
    )
    if country.upper() in CONSENT_MARKETS:
        status, ev = "likely", f"The drop is concentrated in {country}, a consent market."
    elif country:
        status, ev = "less likely", f"The drop is in {country}, outside the consent markets."
    else:
        status, ev = "less likely", "The drop is not concentrated in a consent market."
    add(
        "CMP / consent errors (TCF string missing or invalid)",
        status,
        ev,
        "Load the site from that market with the CMP debugger; check GAM's TCF error report.",
    )
    if one_site and midnight:
        status, ev = "possible", "One site dropped from midnight, when ads.txt crawls land."
    elif one_site and not partner:
        status, ev = "possible", "Several partners dropped on one site."
    else:
        status, ev = "less likely", "The timing and shape do not match an ads.txt problem."
    add(
        "ads.txt / app-ads.txt missing or wrong lines",
        status,
        ev,
        "Fetch /ads.txt on the site; check each partner's seller ID and DIRECT/RESELLER.",
    )
    return out

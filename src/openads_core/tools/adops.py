"""AdOps tools: finding campaigns, reading settings, and guarded writes."""

from __future__ import annotations

import difflib
from typing import Any

from openads_core.connectors.base import ConnectorError
from openads_core.model import EntityType, Platform, WriteAction
from openads_core.runtime import Runtime
from openads_core.tools.base import ToolSpec

CAMPAIGN_TYPES = (
    EntityType.ADVERTISER,
    EntityType.ORDER,
    EntityType.LINE_ITEM,
    EntityType.CAMPAIGN,
    EntityType.DEMAND_TAG,
    EntityType.CREATIVE,
)


def _score(query: str, name: str) -> float:
    """1.0+ for a substring hit; otherwise the mean best per-word similarity (typo-tolerant)."""
    q, n = query.lower().strip(), name.lower()
    if q and q in n:
        return 1.0 + len(q) / max(len(n), 1)
    words = n.replace("–", " ").replace("—", " ").split()
    qwords = q.split()
    if not words or not qwords:
        return 0.0
    per_word = [max(difflib.SequenceMatcher(None, qw, w).ratio() for w in words) for qw in qwords]
    return max(sum(per_word) / len(per_word), difflib.SequenceMatcher(None, q, n).ratio())


def entity_detail(
    rt: Runtime, entity_id: str, platform: Platform, types: tuple[EntityType, ...]
) -> dict[str, Any]:
    """Full settings of one entity (by id or name), with its creatives when it has any."""
    c = rt.one(platform.value)
    e = c.entity(entity_id)
    if e is None:
        matches = c.entities(search=entity_id)
        e = next((m for m in matches if m.type in types), None)
    if e is None or e.type not in types:
        raise ConnectorError(f"no {types[0].value} {entity_id!r} on {platform.value}")
    out: dict[str, Any] = {
        "verdict": f"{e.type.value} {e.name} ({e.id}) is {e.status}.",
        "entity": e.model_dump(mode="json"),
    }
    creative_ids = e.attributes.get("creatives") or []
    if creative_ids:
        out["creatives"] = [
            cr.model_dump(mode="json") for cid in creative_ids if (cr := c.entity(cid))
        ]
    return out


def build(rt: Runtime) -> list[ToolSpec]:
    def find_campaign(query: str, platform: str = "all") -> dict[str, Any]:
        """Find orders, line items, demand tags, campaigns and creatives by name (typo-tolerant).

        query: advertiser, order, line item or demand tag name, or an exact id.
        """
        hits = []
        for c in rt.select(platform):
            for e in c.entities():
                if e.type not in CAMPAIGN_TYPES:
                    continue
                adv = str(e.attributes.get("advertiser", ""))
                s = (
                    2.5
                    if query.lower() == e.id.lower()
                    else max(_score(query, e.name), _score(query, adv) if adv else 0.0)
                )
                if s >= 0.72:
                    hits.append((s, e))
        hits.sort(key=lambda h: (-h[0], h[1].platform.value, h[1].id))
        results = [
            {
                "id": e.id,
                "name": e.name,
                "type": e.type.value,
                "platform": e.platform.value,
                "status": e.status,
                "parent_id": e.parent_id,
                "match": round(min(s, 1.0), 2),
            }
            for s, e in hits[:25]
        ]
        verdict = (
            f"{len(results)} match(es) for {query!r}."
            if results
            else f"Nothing matches {query!r}. Try a shorter name or the advertiser."
        )
        return {"verdict": verdict, "results": results}

    def pause_or_resume(
        entity_id: str,
        action: str,
        dry_run: bool = True,
        confirm_token: str | None = None,
    ) -> dict[str, Any]:
        """Pause or resume a line item (GAM) or demand tag (SpringServe). WRITE — guarded.

        Always call first with dry_run=true: you get a diff and a confirm_token. Show the diff to
        the user; only after they approve, call again with dry_run=false and that token.
        action: "pause" or "resume".
        """
        if action not in ("pause", "resume"):
            raise ValueError("action must be 'pause' or 'resume'")
        c = rt.find_entity_owner(entity_id)
        wa = WriteAction(
            platform=c.platform,
            account_id=c.account_id,
            kind="set_status",
            entity_id=entity_id,
            params={"status": "paused" if action == "pause" else "active"},
        )
        return rt.guard.run(c, wa, dry_run=dry_run, confirm_token=confirm_token)

    return [
        ToolSpec("find_campaign", find_campaign, ("adops", "troubleshoot")),
        ToolSpec("pause_or_resume", pause_or_resume, ("adops",), write=True),
    ]

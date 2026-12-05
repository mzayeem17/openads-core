"""AdOps tools: finding campaigns, reading settings, and guarded writes."""

from __future__ import annotations

import difflib
from typing import Any

from pydantic import BaseModel

from openads.connectors.base import ConnectorError
from openads.model import EntityType, Platform, WriteAction
from openads.runtime import Runtime
from openads.tools.base import ToolSpec

CAMPAIGN_TYPES = (
    EntityType.ADVERTISER,
    EntityType.ORDER,
    EntityType.LINE_ITEM,
    EntityType.CAMPAIGN,
    EntityType.DEMAND_TAG,
    EntityType.CREATIVE,
)


class Priority(BaseModel):
    demand_tag_id: str
    tier: int
    priority: int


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


def build(rt: Runtime) -> list[ToolSpec]:
    def find_campaign(query: str, platform: str = "all") -> dict[str, Any]:
        """Find orders, line items, demand tags, campaigns and creatives by name (typo-tolerant).

        query: advertiser, order, line item or demand tag name, or an exact id.
        platform: "all", "gam" or "springserve".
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

    def _get(entity_id: str, platform: Platform, types: tuple[EntityType, ...]) -> dict[str, Any]:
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

    def get_line_item(line_item_id: str) -> dict[str, Any]:
        """Full GAM line item settings: dates, goal, rate, priority, targeting, sizes, creatives.

        line_item_id: the id (e.g. li-5001) or a name.
        """
        return _get(line_item_id, Platform.GAM, (EntityType.LINE_ITEM,))

    def ss_get_demand_tag(demand_tag_id: str) -> dict[str, Any]:
        """Full SpringServe demand tag settings: tier, priority, rate, timeout, supply tags.

        demand_tag_id: the id (e.g. dt-8001) or a name.
        """
        return _get(demand_tag_id, Platform.SPRINGSERVE, (EntityType.DEMAND_TAG,))

    def pause_or_resume(
        entity_id: str,
        action: str,
        dry_run: bool = True,
        confirm_token: str | None = None,
    ) -> dict[str, Any]:
        """Pause or resume a GAM line item or SpringServe demand tag. WRITE — guarded.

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

    def ss_update_demand_priorities(
        supply_tag_id: str,
        priorities: list[Priority | dict[str, Any]],
        dry_run: bool = True,
        confirm_token: str | None = None,
    ) -> dict[str, Any]:
        """Reorder a SpringServe supply tag's waterfall. WRITE — guarded.

        Pass only the demand tags you want to move; every other tag on the supply tag is kept
        with its current tier and priority (SpringServe replaces the whole list, so this tool
        always sends it back complete). Dry run first, then confirm with the token.
        """
        c = rt.one("springserve")
        st = c.entity(supply_tag_id)
        if st is None or st.type != EntityType.SUPPLY_TAG:
            raise ConnectorError(f"no supply tag {supply_tag_id!r}")
        current = {p["demand_tag_id"]: dict(p) for p in st.attributes["demand_tag_priorities"]}
        for raw in priorities:
            p = raw if isinstance(raw, Priority) else Priority.model_validate(raw)
            current[p.demand_tag_id] = p.model_dump()
        merged = sorted(current.values(), key=lambda p: (p["tier"], p["priority"]))
        wa = WriteAction(
            platform=c.platform,
            account_id=c.account_id,
            kind="set_priorities",
            entity_id=supply_tag_id,
            params={"priorities": merged},
        )
        return rt.guard.run(c, wa, dry_run=dry_run, confirm_token=confirm_token)

    return [
        ToolSpec("find_campaign", find_campaign, ("adops", "troubleshoot")),
        ToolSpec("get_line_item", get_line_item, ("adops", "troubleshoot")),
        ToolSpec("ss_get_demand_tag", ss_get_demand_tag, ("adops", "troubleshoot")),
        ToolSpec("pause_or_resume", pause_or_resume, ("adops",), write=True),
        ToolSpec(
            "ss_update_demand_priorities", ss_update_demand_priorities, ("adops",), write=True
        ),
    ]

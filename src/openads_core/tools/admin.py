"""Platform and admin tools: available in every profile."""

from __future__ import annotations

from typing import Any

from openads_core.model import EntityType
from openads_core.runtime import Runtime
from openads_core.tools.base import ToolSpec


def build(rt: Runtime) -> list[ToolSpec]:
    def list_accounts() -> dict[str, Any]:
        """List connected GAM networks and SpringServe accounts, and whether each is demo data."""
        accounts = [c.describe() for c in rt.connectors]
        demo = all(a["demo"] for a in accounts)
        return {
            "verdict": f"{len(accounts)} account(s) connected"
            + (" — all synthetic demo data." if demo else "."),
            "accounts": accounts,
            "writes_enabled": rt.guard.enabled,
        }

    def inventory_tree(platform: str = "all") -> dict[str, Any]:
        """Show sites with their GAM ad units or SpringServe supply tags and supply routers.

        platform: "all", "gam" or "springserve".
        """
        out: list[dict[str, Any]] = []
        for c in rt.select(platform):
            sites = c.entities(EntityType.SITE)
            units = c.entities(EntityType.AD_UNIT) + c.entities(EntityType.SUPPLY_TAG)
            routers = c.entities(EntityType.SUPPLY_ROUTER)
            tree: list[dict[str, Any]] = []
            for s in sites:
                children = [
                    {
                        "id": u.id,
                        "name": u.name,
                        "format": u.attributes.get("format"),
                        "devices": u.attributes.get("devices"),
                        "sizes": u.attributes.get("sizes") or None,
                        "pod": u.attributes.get("pod"),
                    }
                    for u in units
                    if u.parent_id == s.id
                ]
                tree.append(
                    {
                        "site": s.name,
                        "id": s.id,
                        "domain": s.attributes.get("domain"),
                        "units": children,
                    }
                )
            out.append(
                {
                    "platform": c.platform.value,
                    "account": c.account_name,
                    "sites": tree,
                    "supply_routers": [
                        {"id": r.id, "name": r.name, "supply_tags": r.attributes.get("supply_tags")}
                        for r in routers
                    ],
                }
            )
        n = sum(len(s["units"]) for a in out for s in a["sites"])
        return {
            "verdict": f"{n} ad units / supply tags across {len(out)} account(s).",
            "accounts": out,
        }

    def targeting_lookup(platform: str = "all") -> dict[str, Any]:
        """List the targeting values in use: key-values, countries, devices and sizes."""
        key_values: dict[str, set[str]] = {}
        countries: set[str] = set()
        devices: set[str] = set()
        sizes: set[str] = set()
        for c in rt.select(platform):
            for e in c.entities():
                for k, vals in (e.attributes.get("key_values") or {}).items():
                    key_values.setdefault(k, set()).update(vals)
                countries.update(x for x in e.attributes.get("countries", []) if x != "ALL")
                devices.update(e.attributes.get("devices", []))
                sizes.update(e.attributes.get("sizes", []) or [])
        return {
            "verdict": f"{len(key_values)} key(s), {len(countries)} targeted countries, "
            f"{len(devices)} device types in use.",
            "key_values": {k: sorted(v) for k, v in sorted(key_values.items())},
            "countries": sorted(countries),
            "devices": sorted(devices),
            "sizes": sorted(sizes),
        }

    return [
        ToolSpec("list_accounts", list_accounts, ("admin",)),
        ToolSpec("inventory_tree", inventory_tree, ("admin",)),
        ToolSpec("targeting_lookup", targeting_lookup, ("admin",)),
    ]

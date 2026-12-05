"""Persona profiles: expose only the tools a role needs."""

from __future__ import annotations

from openads_core.tools.base import GROUPS, ToolSpec

PROFILES: dict[str, tuple[str, ...]] = {
    "all": GROUPS,
    "adops": ("admin", "adops"),
    "yield": ("admin", "yield"),
    "troubleshoot": ("admin", "troubleshoot"),
}


def select_tools(
    specs: list[ToolSpec], profile: str, extra: dict[str, tuple[str, ...]] | None = None
) -> list[ToolSpec]:
    profiles = {**PROFILES, **(extra or {})}
    try:
        groups = profiles[profile]
    except KeyError as exc:
        raise ValueError(f"unknown profile {profile!r}; use one of {sorted(profiles)}") from exc
    return [s for s in specs if set(s.groups) & set(groups)]

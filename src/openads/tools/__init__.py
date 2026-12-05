"""Tool registry. Each module's ``build(rt)`` returns ToolSpecs bound to a runtime."""

from __future__ import annotations

from openads.runtime import Runtime
from openads.tools import admin, adops, revenue, springserve, troubleshoot, yield_
from openads.tools.base import ToolSpec

MODULES = (admin, adops, yield_, troubleshoot, springserve, revenue)


def all_tools(rt: Runtime) -> list[ToolSpec]:
    specs: list[ToolSpec] = []
    for m in MODULES:
        specs.extend(m.build(rt))
    names = [s.name for s in specs]
    dupes = {n for n in names if names.count(n) > 1}
    if dupes:
        raise RuntimeError(f"duplicate tool names: {sorted(dupes)}")
    return specs

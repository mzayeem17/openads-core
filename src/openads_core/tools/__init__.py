"""Tool registry. Each module's ``build(rt)`` returns ToolSpecs bound to a runtime."""

from __future__ import annotations

from openads_core.product import Product
from openads_core.runtime import Runtime
from openads_core.tools import (
    admin,
    adops,
    floors,
    reconcile,
    reports,
    revenue,
    troubleshoot,
    yield_,
)
from openads_core.tools.base import ToolSpec

SHARED_MODULES = (
    admin.build,
    adops.build,
    yield_.build,
    troubleshoot.build,
    revenue.build,
    reconcile.build,
    reports.build,
    floors.build,
)


def all_tools(product: Product, rt: Runtime) -> list[ToolSpec]:
    builders = (SHARED_MODULES if product.shared_tools else ()) + product.tools
    specs: list[ToolSpec] = []
    for build in builders:
        specs.extend(build(rt))
    names = [s.name for s in specs]
    dupes = {n for n in names if names.count(n) > 1}
    if dupes:
        raise RuntimeError(f"duplicate tool names: {sorted(dupes)}")
    return specs

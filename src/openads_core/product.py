"""What makes an OpenAds product (OpenAds GAM, OpenAds SpringServe): its name, its connectors
and its tools. ``openads_core`` supplies everything else: runtime, guard, cache, the shared tools,
the MCP server and the command line."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from openads_core.model import Platform

if TYPE_CHECKING:
    import typer

    from openads_core.cache import ReportCache
    from openads_core.config import Settings
    from openads_core.connectors.base import Connector
    from openads_core.runtime import Runtime
    from openads_core.tools.base import ToolSpec

ConnectorFactory = Callable[["Settings", "ReportCache"], "list[Connector]"]
ToolModule = Callable[["Runtime"], "list[ToolSpec]"]

CREDIT = "OpenAds by Zayeem · © Mohttashim Zayeem Chekan · MIT licence"


@dataclass(frozen=True)
class Product:
    """One OpenAds product.

    ``connectors`` maps a mode name (``demo``, ``live``) to a factory. The mode comes from
    ``<ENV_PREFIX>_MODE`` (for example ``OPENADS_GAM_MODE=live``) and defaults to ``demo``.
    ``tools`` are the product's own tool modules; the shared ones are always added.
    """

    name: str  # package / command name, e.g. "openads-gam"
    title: str  # human name, e.g. "OpenAds GAM"
    version: str
    platforms: tuple[Platform, ...]
    env_prefix: str  # e.g. "OPENADS_GAM"
    instructions: str
    connectors: dict[str, ConnectorFactory]
    tools: tuple[ToolModule, ...] = ()
    shared_tools: bool = True
    extend_cli: Callable[[typer.Typer], None] | None = None
    profiles: dict[str, tuple[str, ...]] = field(default_factory=dict)

    @property
    def mode_env(self) -> str:
        return f"{self.env_prefix}_MODE"

"""Settings from environment variables (and a local, git-ignored ``.env``)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path


def load_dotenv(path: Path) -> None:
    """Minimal .env reader: KEY=VALUE lines, no override of variables already set."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


@dataclass
class Settings:
    mode: str = "demo"  # "demo" or "live"
    enable_writes: bool = False
    home: Path = field(default_factory=lambda: Path.home() / ".openads")
    demo_end_date: date | None = None

    @classmethod
    def from_env(cls, mode_env: str = "OPENADS_MODE", dotenv: Path | None = None) -> Settings:
        """Read settings. ``mode_env`` names the product's mode variable (e.g. OPENADS_GAM_MODE);
        OPENADS_MODE is the fallback for every product."""
        load_dotenv(dotenv or Path.cwd() / ".env")
        mode = os.environ.get(mode_env) or os.environ.get("OPENADS_MODE") or "demo"
        home = os.environ.get("OPENADS_HOME", "").strip()
        end = os.environ.get("OPENADS_DEMO_END_DATE", "").strip()
        return cls(
            mode=mode.strip().lower(),
            enable_writes=_flag("OPENADS_ENABLE_WRITES"),
            home=Path(home).expanduser() if home else Path.home() / ".openads",
            demo_end_date=date.fromisoformat(end) if end else None,
        )

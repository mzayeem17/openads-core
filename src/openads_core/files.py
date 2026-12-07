"""Which local files a tool called by a model may read.

Over MCP the path comes from a model, and a model can be talked into things by text it has just
read (a web page, an ad response, a report). A tool that reads any path it is given, and shows what
it could not parse, would then hand over an SSH key or a credentials file. So a path from a model is
read only when it looks like the kind of file the tool is for: the right extension, a sane size, a
regular file, and not inside a hidden file or folder (``.ssh``, ``.aws``, ``.env``).

Set ``OPENADS_FILES_DIR`` to confine reads to one folder. When the server runs over HTTP the caller
is on another machine, so nothing is read from disk unless that folder is set.
"""

from __future__ import annotations

import os
from collections.abc import Iterable
from pathlib import Path

FILES_DIR_ENV = "OPENADS_FILES_DIR"
REMOTE_ENV = "OPENADS_REMOTE"  # set by `serve --transport http`: callers are not on this machine
TABLES = (".csv", ".tsv", ".txt")

MAX_BYTES = 50_000_000


def refusal(path: Path, suffixes: Iterable[str], *, max_bytes: int = MAX_BYTES) -> str | None:
    """Why ``path`` will not be read, or None when it may be."""
    allowed = sorted({s.lower() for s in suffixes})
    try:
        real = path.expanduser().resolve(strict=True)
    except (OSError, RuntimeError):
        return f"{path.name}: no such file"
    if not real.is_file():
        return f"{path.name}: not a regular file"
    if any(part.startswith(".") and part not in (".", "..") for part in real.parts):
        return f"{path.name}: files in hidden folders, and hidden files, are not read"
    if real.suffix.lower() not in allowed:
        return f"{path.name}: only {', '.join(allowed)} files are read"
    try:
        size = real.stat().st_size
    except OSError:
        return f"{path.name}: cannot be read"
    if size > max_bytes:
        return f"{path.name}: larger than {max_bytes // 1_000_000} MB"
    root = os.environ.get(FILES_DIR_ENV, "").strip()
    if root:
        try:
            real.relative_to(Path(root).expanduser().resolve())
        except ValueError:
            return f"{path.name}: outside {FILES_DIR_ENV}"
    elif os.environ.get(REMOTE_ENV, "").strip() == "1":
        return (
            f"{path.name}: over HTTP, files are read only from the folder named in {FILES_DIR_ENV}"
        )
    return None


def require(path: Path, suffixes: Iterable[str], *, max_bytes: int = MAX_BYTES) -> Path:
    """``path`` resolved, or ValueError saying why it will not be read."""
    why = refusal(path, suffixes, max_bytes=max_bytes)
    if why:
        raise ValueError(f"Refused to read {why}.")
    return path.expanduser().resolve()


def looks_like_path(value: str) -> bool:
    """True when ``value`` names something that exists on disk (so it is not text or a URL)."""
    text = value.strip()
    if not text or "\n" in text or len(text) > 1024 or "://" in text:
        return False
    try:
        return Path(text).expanduser().exists()
    except (OSError, RuntimeError, ValueError):
        return False


def read_input(source: str, suffixes: Iterable[str] = TABLES, *, max_bytes: int = MAX_BYTES) -> str:
    """``source`` as text: the text itself, or the contents of the file it names.

    Tools take "CSV text or a path". Text is returned unchanged. A path is read only if it passes
    ``refusal``; otherwise ValueError says why.
    """
    if not looks_like_path(source):
        return source
    return require(Path(source.strip()), suffixes, max_bytes=max_bytes).read_text(
        encoding="utf-8-sig", errors="replace"
    )

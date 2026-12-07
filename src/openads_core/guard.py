"""The write guard: every change to an ad server goes through here.

Rules (docs/02-design.md, CLAUDE.md hard rule 3):

1. Writes are blocked unless ``OPENADS_ENABLE_WRITES=1``.
2. The first call is always a dry run: it returns a diff and a confirm token.
3. Applying needs that token. It is bound to the exact action (HMAC over the action's
   fingerprint), expires after 10 minutes and works once.
4. Every applied write is appended to a JSONL audit log.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from openads_core.connectors.base import Connector
from openads_core.model import WriteAction, WriteDiff

TOKEN_TTL_SECONDS = 600


class WriteBlocked(PermissionError):
    """Raised when a write is refused. The message says why and what to do."""


def load_secret(home: Path) -> bytes:
    """A per-install secret for signing confirm tokens (created on first use, mode 600)."""
    path = home / "guard.key"
    if path.exists():
        return path.read_bytes()
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    with contextlib.suppress(OSError):
        home.chmod(
            0o700
        )  # the key, the cache of reports and the audit log are nobody else's business
    key = secrets.token_bytes(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(key)
    return key


class WriteGuard:
    def __init__(
        self,
        enabled: bool,
        secret: bytes,
        audit_path: Path | None = None,
        used_db: Path | str = ":memory:",
        clock: Callable[[], float] = time.time,
        ttl: int = TOKEN_TTL_SECONDS,
    ) -> None:
        self.enabled = enabled
        self._secret = secret
        self._audit_path = audit_path
        self._clock = clock
        self._ttl = ttl
        self._lock = threading.Lock()
        if isinstance(used_db, Path):
            used_db.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(used_db), check_same_thread=False)
        self._db.execute("CREATE TABLE IF NOT EXISTS used_tokens (nonce TEXT PRIMARY KEY, at REAL)")

    # ------------------------------------------------------------------ tokens
    def _sign(self, action: WriteAction, payload: str) -> str:
        msg = (action.fingerprint() + "|" + payload).encode()
        return hmac.new(self._secret, msg, hashlib.sha256).hexdigest()

    def issue_token(self, action: WriteAction) -> tuple[str, datetime]:
        expires = self._clock() + self._ttl
        payload = base64.urlsafe_b64encode(
            json.dumps({"n": secrets.token_hex(8), "e": round(expires)}).encode()
        ).decode()
        return f"{payload}.{self._sign(action, payload)}", datetime.fromtimestamp(expires, UTC)

    def _check_token(self, action: WriteAction, token: str) -> str:
        try:
            payload, sig = token.rsplit(".", 1)
            data = json.loads(base64.urlsafe_b64decode(payload.encode()))
            nonce, expires = str(data["n"]), float(data["e"])
        except (ValueError, KeyError, TypeError) as exc:
            raise WriteBlocked("confirm token is malformed; run the dry run again") from exc
        if not hmac.compare_digest(sig, self._sign(action, payload)):
            raise WriteBlocked(
                "confirm token does not match this change (different entity or parameters); "
                "run the dry run again for the change you want"
            )
        if expires < self._clock():
            raise WriteBlocked("confirm token expired (10 minutes); run the dry run again")
        return nonce

    # ------------------------------------------------------------------ flow
    def run(
        self,
        connector: Connector,
        action: WriteAction,
        dry_run: bool = True,
        confirm_token: str | None = None,
    ) -> dict[str, Any]:
        """Preview (default) or apply ``action``. Returns a JSON-ready result."""
        diff = connector.preview_write(action)
        if dry_run:
            out: dict[str, Any] = {
                "verdict": f"Dry run: {self._summary(diff)}. Nothing was changed.",
                "diff": diff.model_dump(mode="json"),
            }
            if not self.enabled:
                out["writes_enabled"] = False
                out["next_step"] = (
                    "Writes are disabled. To apply, the server must run with "
                    "OPENADS_ENABLE_WRITES=1."
                )
            else:
                token, expires = self.issue_token(action)
                out["writes_enabled"] = True
                out["confirm_token"] = token
                out["token_expires_at"] = expires.isoformat()
                out["next_step"] = (
                    "Show this diff to the user. Only if they approve, call again with "
                    "dry_run=false and this confirm_token."
                )
            return out

        if not self.enabled:
            raise WriteBlocked("writes are disabled (set OPENADS_ENABLE_WRITES=1 to allow them)")
        if not confirm_token:
            raise WriteBlocked("applying a change needs the confirm_token from a dry run")
        nonce = self._check_token(action, confirm_token)
        with self._lock:
            try:
                self._db.execute(
                    "INSERT INTO used_tokens (nonce, at) VALUES (?, ?)", (nonce, self._clock())
                )
                self._db.commit()
            except sqlite3.IntegrityError as exc:
                raise WriteBlocked("confirm token was already used; run the dry run again") from exc
        applied = connector.apply_write(action)
        self._audit(connector, applied)
        return {
            "verdict": f"Applied: {self._summary(applied)}.",
            "diff": applied.model_dump(mode="json"),
            "audit_log": str(self._audit_path) if self._audit_path else None,
        }

    @staticmethod
    def _summary(diff: WriteDiff) -> str:
        parts = []
        shown = diff.changes if len(diff.changes) <= 5 else diff.changes[:3]
        for c in shown:
            if c.field.startswith("create "):
                parts.append(c.field)
            elif isinstance(c.before, (list, dict)) or isinstance(c.after, (list, dict)):
                parts.append(f"{c.field} updated")
            else:
                parts.append(f"{c.field} {c.before!r} → {c.after!r}")
        if len(diff.changes) > len(shown):
            parts.append(f"and {len(diff.changes) - len(shown)} more")
        return f"{diff.action.kind} on {diff.entity_name} ({diff.action.entity_id}): " + "; ".join(
            parts
        )

    def _audit(self, connector: Connector, diff: WriteDiff) -> None:
        if not self._audit_path:
            return
        self._audit_path.parent.mkdir(parents=True, exist_ok=True)
        line = {
            "at": datetime.fromtimestamp(self._clock(), UTC).isoformat(),
            "platform": connector.platform.value,
            "account_id": connector.account_id,
            "demo": connector.is_demo,
            "diff": diff.model_dump(mode="json"),
        }
        with self._audit_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(line, sort_keys=True) + "\n")

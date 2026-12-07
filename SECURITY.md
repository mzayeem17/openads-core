# Security policy

## Reporting a vulnerability

Please do not open a public issue. Use GitHub's private vulnerability reporting ("Report a vulnerability" on the Security tab). You should get a reply within 7 days.

## How OpenAds protects your accounts

- **Read-only by default.** Write tools are not registered unless `OPENADS_ENABLE_WRITES=1`.
- **Dry-run first.** Every write returns a diff and a confirm token. Applying needs a second call with that token, which is tied to the exact change and expires after 10 minutes.
- **Audit log.** Every applied write is appended to `~/.openads/audit.jsonl`.
- **Files.** Tools that take "CSV text or a file path" read a file only if it is a `.csv`, `.tsv` or `.txt` file (`.toml` for alert rules) of sane size that is not hidden or inside a hidden folder, so a model cannot be talked into reading a key or a credentials file. Set `OPENADS_FILES_DIR` to confine reads to one folder.
- **HTTP mode.** `serve --transport http` binds to `127.0.0.1` by default. It refuses to bind to any other address unless `OPENADS_HTTP_TOKEN` (24+ characters) is set, and then every request must send `Authorization: Bearer <token>`. Over HTTP no file is read from the server's disk unless `OPENADS_FILES_DIR` is set. Put TLS in front of it (a reverse proxy) before exposing it beyond your machine.
- **Local data.** `~/.openads` (confirm-token key, report cache, audit log) is created with owner-only permissions.
- **Secrets stay local.** Credentials come only from environment variables or a git-ignored `.env`. Nothing is sent anywhere except the ad platform's own API. No telemetry.

Use a read-only API user wherever the platform supports one.

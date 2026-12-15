"""Пул персональных токенов: SQLite, хэши SHA-256, привязка к пользователю.

Мастер-токен BSL_SERVICE_TOKEN остаётся в окружении и не хранится в БД.
Персональные токены создаются через API, сразу включаются в рабочий пул
(пока enabled=1) и хранятся только в виде SHA-256-хэша.
"""

import hashlib
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

TOKEN_PREFIX = "bsl_"
TOKEN_NAME_MAX = 100

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS tokens (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user TEXT NOT NULL,
        name TEXT NOT NULL DEFAULT '',
        token_hash TEXT NOT NULL UNIQUE,
        prefix TEXT NOT NULL,
        created_at TEXT NOT NULL,
        created_by TEXT NOT NULL DEFAULT '',
        enabled INTEGER NOT NULL DEFAULT 1,
        disabled_at TEXT,
        last_used_at TEXT,
        use_count INTEGER NOT NULL DEFAULT 0
    )""",
    "CREATE INDEX IF NOT EXISTS idx_tokens_hash ON tokens(token_hash)",
)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def generate_token() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def _public(row: sqlite3.Row) -> dict:
    data = dict(row)
    data.pop("token_hash", None)
    data["enabled"] = bool(data.get("enabled"))
    return data


class TokenStore:
    def __init__(self, db_path: Path):
        self.db_path = db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as con:
            for stmt in SCHEMA:
                con.execute(stmt)

    @contextmanager
    def _connect(self):
        con = sqlite3.connect(self.db_path, timeout=10)
        con.row_factory = sqlite3.Row
        try:
            with con:
                yield con
        finally:
            con.close()

    def create(self, user: str, name: str = "", created_by: str = "",
               enabled: bool = True) -> dict:
        now = now_iso()
        while True:
            token = generate_token()
            token_hash = hash_token(token)
            prefix = token[:12]
            try:
                with self._connect() as con:
                    cur = con.execute(
                        """INSERT INTO tokens
                        (user, name, token_hash, prefix, created_at, created_by,
                         enabled, disabled_at)
                        VALUES (?,?,?,?,?,?,?,?)""",
                        (user, name, token_hash, prefix, now, created_by,
                         1 if enabled else 0, None if enabled else now),
                    )
                    row = con.execute("SELECT * FROM tokens WHERE id = ?",
                                      (cur.lastrowid,)).fetchone()
                data = _public(row)
                data["token"] = token
                return data
            except sqlite3.IntegrityError:
                continue  # практически невозможно: коллизия хэша

    def list(self) -> list[dict]:
        with self._connect() as con:
            rows = con.execute("SELECT * FROM tokens ORDER BY id DESC").fetchall()
        return [_public(r) for r in rows]

    def get(self, token_id: int) -> dict | None:
        with self._connect() as con:
            row = con.execute("SELECT * FROM tokens WHERE id = ?", (token_id,)).fetchone()
        return _public(row) if row else None

    def find_active(self, token: str) -> dict | None:
        """Найти включённый токен по значению и отметить использование."""
        token_hash = hash_token(token)
        now = now_iso()
        with self._connect() as con:
            row = con.execute(
                "SELECT * FROM tokens WHERE token_hash = ? AND enabled = 1",
                (token_hash,),
            ).fetchone()
            if not row:
                return None
            con.execute(
                "UPDATE tokens SET last_used_at = ?, use_count = use_count + 1 WHERE id = ?",
                (now, row["id"]),
            )
        data = dict(row)
        data.pop("token_hash", None)
        data["enabled"] = True
        data["last_used_at"] = now
        data["use_count"] = int(data.get("use_count") or 0) + 1
        return data

    def set_enabled(self, token_id: int, enabled: bool) -> dict | None:
        with self._connect() as con:
            row = con.execute("SELECT id FROM tokens WHERE id = ?", (token_id,)).fetchone()
            if not row:
                return None
            con.execute(
                "UPDATE tokens SET enabled = ?, disabled_at = ? WHERE id = ?",
                (1 if enabled else 0, None if enabled else now_iso(), token_id),
            )
            row = con.execute("SELECT * FROM tokens WHERE id = ?", (token_id,)).fetchone()
        return _public(row)

    def delete(self, token_id: int) -> bool:
        with self._connect() as con:
            cur = con.execute("DELETE FROM tokens WHERE id = ?", (token_id,))
            return cur.rowcount > 0

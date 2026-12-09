import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class PriceCache:
    def __init__(self, database: Path, raw_dir: Path):
        self.database = Path(database)
        self.raw_dir = Path(raw_dir)
        self.database.parent.mkdir(parents=True, exist_ok=True)
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        with self._connection() as connection:
            connection.execute(
                """CREATE TABLE IF NOT EXISTS api_cache (
                    cache_key TEXT PRIMARY KEY, provider TEXT NOT NULL,
                    retrieved_at TEXT NOT NULL, raw_json TEXT NOT NULL,
                    raw_path TEXT NOT NULL)"""
            )
            connection.execute(
                """CREATE TABLE IF NOT EXISTS api_usage (
                    id INTEGER PRIMARY KEY, provider TEXT NOT NULL,
                    request_hash TEXT NOT NULL, started_at TEXT NOT NULL,
                    duration_ms REAL NOT NULL, outcome TEXT NOT NULL,
                    cache_hit INTEGER NOT NULL)"""
            )

    @staticmethod
    def key(provider: str, query: str) -> str:
        return hashlib.sha256(f"{provider}\n{query}".encode("utf-8")).hexdigest()

    def get(self, cache_key: str) -> tuple[dict[str, Any], str] | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT raw_json, retrieved_at FROM api_cache WHERE cache_key = ?",
                (cache_key,),
            ).fetchone()
        return (json.loads(row[0]), row[1]) if row else None

    def put(self, cache_key: str, provider: str, payload: dict[str, Any], retrieved_at: str) -> Path:
        raw_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        raw_path = self.raw_dir / f"{provider}_{cache_key}.json"
        raw_path.write_text(raw_json, encoding="utf-8")
        with self._connection() as connection:
            connection.execute(
                """INSERT OR REPLACE INTO api_cache
                (cache_key, provider, retrieved_at, raw_json, raw_path)
                VALUES (?, ?, ?, ?, ?)""",
                (cache_key, provider, retrieved_at, raw_json, str(raw_path)),
            )
        return raw_path

    def log_usage(
        self, provider: str, request_hash: str, started_at: str,
        duration_ms: float, outcome: str, cache_hit: bool
    ) -> None:
        with self._connection() as connection:
            connection.execute(
                """INSERT INTO api_usage
                (provider, request_hash, started_at, duration_ms, outcome, cache_hit)
                VALUES (?, ?, ?, ?, ?, ?)""",
                (provider, request_hash, started_at, duration_ms, outcome, int(cache_hit)),
            )

    @staticmethod
    def current_time() -> str:
        return datetime.now(timezone.utc).isoformat()

    @contextmanager
    def _connection(self):
        connection = sqlite3.connect(self.database)
        try:
            with connection:
                yield connection
        finally:
            connection.close()

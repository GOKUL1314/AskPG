"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    """Runtime settings for Gemini and PostgreSQL connectivity."""

    gemini_api_key: str
    gemini_model: str
    pg_host: str
    pg_port: int
    pg_database: str
    pg_user: str
    pg_password: str
    max_sql_rows: int = 50
    sql_statement_timeout_ms: int = 5000


def _require_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(
            f"Missing required environment variable '{name}'. "
            "Set it in your .env file before starting the server."
        )
    return value


def load_settings() -> Settings:
    """Load and validate environment settings from .env."""
    load_dotenv(dotenv_path=BASE_DIR / ".env", override=False)

    port_raw = os.getenv("PGPORT", "5432").strip() or "5432"
    try:
        pg_port = int(port_raw)
    except ValueError as exc:
        raise RuntimeError(f"Invalid PGPORT value: '{port_raw}'.") from exc

    max_rows_raw = os.getenv("MAX_SQL_ROWS", "50").strip() or "50"
    timeout_raw = os.getenv("SQL_STATEMENT_TIMEOUT_MS", "5000").strip() or "5000"
    try:
        max_sql_rows = max(1, min(int(max_rows_raw), 200))
        timeout_ms = max(500, int(timeout_raw))
    except ValueError as exc:
        raise RuntimeError(
            "Invalid MAX_SQL_ROWS or SQL_STATEMENT_TIMEOUT_MS value."
        ) from exc

    return Settings(
        gemini_api_key=_require_env("GEMINI_API_KEY"),
        gemini_model=os.getenv("GEMINI_MODEL", "").strip() or "gemini-2.5-flash",
        pg_host=os.getenv("PGHOST", "").strip() or "localhost",
        pg_port=pg_port,
        pg_database=_require_env("PGDATABASE"),
        pg_user=_require_env("PGUSER"),
        pg_password=os.getenv("PGPASSWORD", ""),
        max_sql_rows=max_sql_rows,
        sql_statement_timeout_ms=timeout_ms,
    )

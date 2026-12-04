"""PostgreSQL schema introspection and safe read-only SQL execution via pg8000."""

from __future__ import annotations

import datetime as dt
import decimal
import re
import uuid
from collections import defaultdict
from typing import Any

import pg8000.dbapi

from askpg_app.config import Settings

_FORBIDDEN_KEYWORDS_RE = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|CREATE|GRANT|REVOKE|MERGE)\b",
    re.IGNORECASE,
)
_ALLOWED_START_RE = re.compile(r"^\s*(SELECT|WITH)\b", re.IGNORECASE)


def _open_connection(settings: Settings) -> pg8000.dbapi.Connection:
    """Create a fresh DB-API 2.0 PostgreSQL connection."""
    conn = pg8000.dbapi.connect(
        host=settings.pg_host,
        port=settings.pg_port,
        database=settings.pg_database,
        user=settings.pg_user,
        password=settings.pg_password,
        timeout=10,
    )
    conn.autocommit = False
    return conn


def _sanitize_and_validate_sql(sql: str) -> tuple[bool, str, str]:
    """Validate that SQL is a single read-only SELECT or WITH query.

    Returns (is_valid, cleaned_sql, error_message).
    """
    if not isinstance(sql, str) or not sql.strip():
        return False, "", "SQL query must be a non-empty string."

    cleaned = sql.strip()
    if cleaned.endswith(";"):
        cleaned = cleaned[:-1].rstrip()

    if not cleaned:
        return False, "", "SQL query must not be empty."

    # Single-pass scan to mask string literals and remove SQL comments before validation.
    out: list[str] = []
    i = 0
    n = len(cleaned)
    while i < n:
        ch = cleaned[i]
        nxt = cleaned[i + 1] if i + 1 < n else ""

        # Line comment: -- ...
        if ch == "-" and nxt == "-":
            i += 2
            while i < n and cleaned[i] != "\n":
                i += 1
            out.append(" ")
            continue

        # Block comment (PostgreSQL allows nesting): /* ... */
        if ch == "/" and nxt == "*":
            depth = 1
            i += 2
            while i < n and depth > 0:
                if cleaned[i] == "/" and i + 1 < n and cleaned[i + 1] == "*":
                    depth += 1
                    i += 2
                elif cleaned[i] == "*" and i + 1 < n and cleaned[i + 1] == "/":
                    depth -= 1
                    i += 2
                else:
                    i += 1
            if depth > 0:
                return False, "", "Unclosed block comment in SQL query."
            out.append(" ")
            continue

        # Single-quoted string literal: '...' (or E'...' with backslash escapes)
        if ch == "'":
            prev_ch = cleaned[i - 1] if i > 0 else ""
            prev2_ch = cleaned[i - 2] if i > 1 else ""
            is_escape_str = prev_ch in ("e", "E") and (
                i == 1 or not (prev2_ch.isalnum() or prev2_ch in ("_", "$"))
            )
            i += 1
            closed = False
            while i < n:
                if is_escape_str and cleaned[i] == "\\":
                    i += 2
                    continue
                if cleaned[i] == "'":
                    if i + 1 < n and cleaned[i + 1] == "'":
                        i += 2
                        continue
                    i += 1
                    closed = True
                    break
                i += 1
            if not closed:
                return False, "", "Unclosed string literal in SQL query."
            out.append(" '' ")
            continue

        # Dollar-quoted strings (e.g., $$...$$) are not needed for SELECT/WITH reads.
        if ch == "$":
            tag_match = re.match(r"\$([A-Za-z_][A-Za-z0-9_]*)?\$", cleaned[i:])
            if tag_match:
                return False, "", "Dollar-quoted blocks are not allowed in read-only queries."

        out.append(ch)
        i += 1

    unquoted = "".join(out).strip()
    if unquoted.endswith(";"):
        unquoted = unquoted[:-1].rstrip()

    if ";" in unquoted:
        return False, "", "Multiple SQL statements are not allowed."

    if not _ALLOWED_START_RE.match(unquoted):
        return False, "", "Query must start with SELECT or WITH."

    forbidden = _FORBIDDEN_KEYWORDS_RE.search(unquoted)
    if forbidden:
        keyword = forbidden.group(1).upper()
        return False, "", f"Write or DDL keyword '{keyword}' is not allowed."

    return True, cleaned, ""


def _serialize_value(value: Any) -> Any:
    """Convert PostgreSQL column values into JSON-safe primitives."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, dt.timedelta):
        return str(value)
    if isinstance(value, decimal.Decimal):
        if not value.is_finite():
            return str(value)
        if value == value.to_integral_value():
            return int(value)
        return float(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, memoryview):
        value = value.tobytes()
    if isinstance(value, (bytes, bytearray)):
        try:
            return value.decode("utf-8")
        except UnicodeDecodeError:
            return value.hex()
    if isinstance(value, (list, tuple)):
        return [_serialize_value(item) for item in value]
    if isinstance(value, dict):
        return {str(k): _serialize_value(v) for k, v in value.items()}
    return str(value)


def _dedupe_columns(columns: list[str]) -> list[str]:
    """Ensure duplicate selected column names stay distinct in row dicts."""
    seen: dict[str, int] = {}
    unique: list[str] = []
    for name in columns:
        count = seen.get(name, 0) + 1
        seen[name] = count
        unique.append(name if count == 1 else f"{name}_{count}")
    return unique


def _format_column_type(data_type: str, udt_name: str) -> str:
    if data_type == "ARRAY" and udt_name.startswith("_"):
        return f"{udt_name[1:]}[]"
    if data_type == "USER-DEFINED" and udt_name:
        return udt_name
    return data_type


def introspect_schema(settings: Settings) -> tuple[str, int]:
    """Inspect non-system PostgreSQL tables and columns on startup.

    Returns (formatted_schema_summary, table_count).
    """
    conn = None
    try:
        conn = _open_connection(settings)
        cursor = conn.cursor()
        cursor.execute("SET TRANSACTION READ ONLY")
        cursor.execute(f"SET LOCAL statement_timeout = {int(settings.sql_statement_timeout_ms)}")

        cursor.execute(
            """
            SELECT table_schema, table_name, table_type
            FROM information_schema.tables
            WHERE table_schema NOT IN ('pg_catalog', 'information_schema')
              AND table_type IN ('BASE TABLE', 'VIEW')
            ORDER BY table_schema, table_name
            """
        )
        tables = cursor.fetchall()

        cursor.execute(
            """
            SELECT table_schema, table_name, column_name, data_type, udt_name, is_nullable
            FROM information_schema.columns
            WHERE table_schema NOT IN ('pg_catalog', 'information_schema')
            ORDER BY table_schema, table_name, ordinal_position
            """
        )
        columns = cursor.fetchall()
    except (pg8000.dbapi.Error, OSError) as exc:
        raise RuntimeError(
            f"Failed to introspect PostgreSQL schema at "
            f"{settings.pg_host}:{settings.pg_port}/{settings.pg_database}: {exc}"
        ) from exc
    finally:
        if conn is not None:
            try:
                conn.rollback()
            except Exception:
                pass
            try:
                conn.close()
            except Exception:
                pass

    if not tables:
        return "No user tables or views found in the database.", 0

    cols_by_table: dict[tuple[str, str], list[str]] = defaultdict(list)
    for schema, table, col_name, data_type, udt_name, is_nullable in columns:
        col_type = _format_column_type(str(data_type), str(udt_name))
        null_hint = ", NOT NULL" if is_nullable == "NO" else ""
        cols_by_table[(str(schema), str(table))].append(
            f"{col_name} ({col_type}{null_hint})"
        )

    lines: list[str] = []
    for schema, table, table_type in tables:
        schema_str = str(schema)
        table_str = str(table)
        display_name = table_str if schema_str == "public" else f"{schema_str}.{table_str}"
        kind = "VIEW" if table_type == "VIEW" else "TABLE"
        col_list = ", ".join(cols_by_table.get((schema_str, table_str), [])) or "(no columns)"
        lines.append(f"- {display_name} [{kind}, schema={schema_str}]: {col_list}")

    return "\n".join(lines), len(tables)


def execute_readonly_sql(settings: Settings, sql: str) -> dict[str, Any]:
    """Validate and execute a read-only SQL query against PostgreSQL."""
    is_valid, cleaned_sql, validation_error = _sanitize_and_validate_sql(sql)
    if not is_valid:
        print(f"[SQL REJECTED] {validation_error} | Query: {sql}", flush=True)
        return {"ok": False, "error": validation_error}

    print(f"[SQL] {cleaned_sql}", flush=True)

    conn = None
    try:
        conn = _open_connection(settings)
        cursor = conn.cursor()
        cursor.execute("SET TRANSACTION READ ONLY")
        cursor.execute(f"SET LOCAL statement_timeout = {int(settings.sql_statement_timeout_ms)}")
        cursor.execute(cleaned_sql)

        if not cursor.description:
            return {
                "ok": True,
                "columns": [],
                "rows": [],
                "row_count": 0,
                "truncated": False,
            }

        raw_columns = [str(desc[0]) for desc in cursor.description]
        columns = _dedupe_columns(raw_columns)

        raw_rows = cursor.fetchmany(settings.max_sql_rows + 1)
        truncated = len(raw_rows) > settings.max_sql_rows
        capped_rows = raw_rows[: settings.max_sql_rows]

        serialized_rows = [
            {col: _serialize_value(val) for col, val in zip(columns, row)}
            for row in capped_rows
        ]

        return {
            "ok": True,
            "columns": columns,
            "rows": serialized_rows,
            "row_count": len(serialized_rows),
            "truncated": truncated,
        }
    except (pg8000.dbapi.Error, OSError) as exc:
        error_msg = str(exc)
        print(f"[SQL ERROR] {error_msg}", flush=True)
        return {"ok": False, "error": f"Database query failed: {error_msg}"}
    finally:
        if conn is not None:
            try:
                conn.rollback()
            except Exception:
                pass
            try:
                conn.close()
            except Exception:
                pass

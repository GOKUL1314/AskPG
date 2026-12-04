"""Gemini API client, schema-aware system prompt, and per-session chat manager."""

from __future__ import annotations

import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any

from google import genai
from google.genai import types

from askpg_app.config import Settings
from askpg_app.db import execute_readonly_sql


@dataclass
class _SessionEntry:
    chat: Any
    lock: threading.Lock = field(default_factory=threading.Lock)


def build_system_instruction(schema_summary: str) -> str:
    """Build Gemini's system instruction grounded in the live PostgreSQL schema."""
    return f"""You are a helpful, accurate conversational assistant for querying a local PostgreSQL database.

Live PostgreSQL Database Schema:
{schema_summary}

Strict Rules for Database Querying:
1. You have one tool: `run_readonly_sql(sql: str) -> dict`. Use it to look up data before answering any question about records in the database.
2. Only write valid, read-only PostgreSQL `SELECT` or `WITH` queries using the exact table and column names shown in the schema above.
3. Never invent, guess, or fabricate database rows, counts, dates, names, or URLs. Answer strictly from the results returned by `run_readonly_sql`.
4. For text searches, prefer case-insensitive matching (`ILIKE`) and handle `NULL` values safely. For relative date queries (today, this month, upcoming), use PostgreSQL `CURRENT_DATE` or `NOW()`.
5. If `run_readonly_sql` returns `ok: false`, examine the error message and retry with a corrected SQL query.
6. If `truncated` is `true`, note that only the first 50 rows were returned or run a focused aggregation/filtered query (`COUNT(*)`, `GROUP BY`, `LIMIT`, `WHERE`) so totals are exact.
7. If a query returns zero rows, clearly state that no matching records were found.

Response Formatting & Conversation Rules:
- **Direct Opening:** Start with a clear 1–2 sentence summary directly answering the user's question (including exact counts when applicable).
- **Structured Body:** Format details with clean `###` subheadings and bullet points using **bold lead-ins** (e.g., `- **Date:** ...`, `- **Who Should Attend:** ...`). When listing 3 or more items/events with multiple attributes, present a compact Markdown table instead of repetitive blocks.
- **Clean Links:** Format every URL as a readable Markdown link (e.g., `[Event Link](https://...)` or `[Registration Link](https://...)`) rather than pasting raw URLs.
- **No Clutter:** Include only the attributes relevant to the question (along with essential identifying fields like title/name). Do NOT dump long raw description, overview, bio, or body blobs unless the user explicitly asks for full details.
- **Conversational Context:** Use conversation history to resolve follow-up questions (e.g., asking for links or details about previously mentioned items), and query the database again whenever newly requested columns were not fetched in earlier turns."""


class GeminiChatService:
    """Manages Gemini chat sessions with automatic SQL function calling."""

    def __init__(
        self,
        settings: Settings,
        schema_summary: str,
        max_sessions: int = 200,
    ) -> None:
        self._settings = settings
        self._client = genai.Client(api_key=settings.gemini_api_key)
        self._system_instruction = build_system_instruction(schema_summary)
        self._max_sessions = max_sessions
        self._store_lock = threading.Lock()
        self._sessions: OrderedDict[str, _SessionEntry] = OrderedDict()

        def run_readonly_sql(sql: str) -> dict[str, Any]:
            """Execute a read-only PostgreSQL SELECT or WITH query and return rows as JSON.

            Args:
                sql: A single valid PostgreSQL SELECT or WITH query.
            """
            return execute_readonly_sql(self._settings, sql)

        self._run_readonly_sql = run_readonly_sql
        self._chat_config = types.GenerateContentConfig(
            system_instruction=self._system_instruction,
            tools=[self._run_readonly_sql],
            temperature=0.1,
        )

    def _get_or_create_session(self, session_id: str) -> _SessionEntry:
        with self._store_lock:
            entry = self._sessions.get(session_id)
            if entry is not None:
                self._sessions.move_to_end(session_id)
                return entry

            chat = self._client.chats.create(
                model=self._settings.gemini_model,
                config=self._chat_config,
            )
            entry = _SessionEntry(chat=chat)
            self._sessions[session_id] = entry
            while len(self._sessions) > self._max_sessions:
                self._sessions.popitem(last=False)
            return entry

    def send_message(self, session_id: str, user_message: str) -> str:
        """Send a user message within a session and return Gemini's grounded reply."""
        entry = self._get_or_create_session(session_id)
        with entry.lock:
            response = entry.chat.send_message(user_message)

        text = (response.text or "").strip()
        if not text:
            return (
                "I could not generate a response from the database results. "
                "Please try rephrasing your question."
            )
        return text

"""FastAPI application entry point for the conversational PostgreSQL Q&A app."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from google.genai import errors as genai_errors
from pydantic import BaseModel, Field, field_validator

from askpg_app.config import BASE_DIR, load_settings
from askpg_app.db import introspect_schema
from askpg_app.gemini_service import GeminiChatService

STATIC_DIR: Path = BASE_DIR / "static"


class ChatRequest(BaseModel):
    """Incoming chat message payload."""

    session_id: str = Field(..., min_length=1, max_length=128)
    message: str = Field(..., min_length=1, max_length=4000)

    @field_validator("session_id", "message")
    @classmethod
    def _strip_and_validate(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field must not be empty.")
        return cleaned


class ChatResponse(BaseModel):
    """Outgoing assistant reply payload."""

    session_id: str
    reply: str


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Load settings, introspect the local PostgreSQL schema, and initialize Gemini."""
    settings = load_settings()
    schema_summary, table_count = await asyncio.to_thread(introspect_schema, settings)
    print(
        f"[STARTUP] Connected to PostgreSQL '{settings.pg_database}' at "
        f"{settings.pg_host}:{settings.pg_port} ({table_count} table(s)/view(s) introspected).",
        flush=True,
    )
    print(f"[STARTUP] Gemini model: {settings.gemini_model}", flush=True)

    app.state.chat_service = GeminiChatService(
        settings=settings,
        schema_summary=schema_summary,
    )
    yield


app = FastAPI(title="PostgreSQL Conversational Q&A", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/", include_in_schema=False)
async def serve_index() -> FileResponse:
    """Serve the single-page dark-mode chat interface."""
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health")
async def health() -> dict[str, str]:
    """Simple readiness probe."""
    return {"status": "ok"}


@app.post("/api/chat", response_model=ChatResponse)
async def chat_endpoint(payload: ChatRequest) -> ChatResponse:
    """Process a conversational database question and return Gemini's answer."""
    chat_service: GeminiChatService | None = getattr(app.state, "chat_service", None)
    if chat_service is None:
        raise HTTPException(status_code=503, detail="Service is still initializing.")

    try:
        reply = await asyncio.to_thread(
            chat_service.send_message, payload.session_id, payload.message
        )
        return ChatResponse(session_id=payload.session_id, reply=reply)
    except genai_errors.APIError as exc:
        print(f"[GEMINI ERROR] {exc}", flush=True)
        raise HTTPException(
            status_code=502,
            detail="Gemini API request failed. Check your API key, model name, or quota.",
        ) from exc
    except Exception as exc:
        print(f"[SERVER ERROR] {exc}", flush=True)
        raise HTTPException(
            status_code=500,
            detail="An unexpected server error occurred while processing your question.",
        ) from exc

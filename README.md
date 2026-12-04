# AskPG

A local conversational Q&A web app built with Python, FastAPI, `pg8000`, and the Google Gemini (`google-genai`) SDK that lets you query a PostgreSQL database in plain English. On startup, it introspects your live database schema and uses Gemini Function Calling to translate follow-up-aware questions into validated, read-only SQL (`SELECT`/`WITH`) executed inside read-only transactions with a 5-second timeout and 50-row cap. Results are grounded strictly in live query output and rendered in a minimalist dark-mode chat interface with formatted Markdown tables, lists, and clickable links.

## Project Structure

- `askpg_app/config.py` — Environment configuration loaded from `.env`.
- `askpg_app/db.py` — Pure-Python `pg8000` schema introspection and safe read-only SQL execution.
- `askpg_app/gemini_service.py` — `google-genai` client, live-schema `system_instruction`, and per-session chat memory.
- `askpg_app/main.py` — FastAPI server (`lifespan` introspection, `/api/chat`, static frontend serving).
- `static/` — Minimalist dark-mode chat UI (`index.html`, `styles.css`, `app.js`) with `marked` + `DOMPurify`.

## Quick Start (PowerShell)

```powershell
Copy-Item .env.example .env
# Edit .env with your GEMINI_API_KEY and PostgreSQL credentials

python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

uvicorn askpg_app.main:app
```

Open `http://127.0.0.1:8000` in your browser.

To run both **AskPG** and **Data_Extractor** together from `D:\g`:

```powershell
# From D:\g (with shared D:\g\.venv activated)
python gateway.py
```

Then open `http://localhost:8000/askpg/` (or `http://localhost:8000/`) and `http://localhost:8000/data-extractor/`.

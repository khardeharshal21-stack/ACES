# 🛟 ClassRescue

ClassRescue is an AI-assisted college timetable repair web app built with Python, Streamlit, SQLite, and the Gemini API.

## How It Works
- **AI Parsing Only (`parser.py`)**: Uses Gemini (`google-genai`) solely to convert natural-language disruption messages into structured JSON (`resource_type`, `name`, `from_hr`, `to_hr`, `clarify`). Unknown names or ambiguous messages trigger a clarification prompt without changing the timetable.
- **Deterministic Repair & Clash Guard (`solver.py`)**: Plain Python resolves same-period teacher/room replacements (preferring teachers who already teach that class, requiring `LAB` rooms for labs), marks unresolvable classes `UNFIXED`, proposes cross-period moves only when confirmed by the user, detects broken earlier fixes, and checks for teacher/class/room clashes before committing to SQLite.
- **UI (`app.py`)**: Displays today's/updated timetable (changed rows in green, unfixed rows in red), affected classes, reasons, move confirmation buttons, a one-click copyable student notice, a manual dropdown fallback, and a Reset button.

## Files
- `app.py` — Streamlit UI
- `db.py` — SQLite setup and queries using `schema.sql`
- `solver.py` — Plain-Python timetable repair & clash verification
- `parser.py` — Gemini disruption message parser + Python DB validation
- `test_solver.py` — Automated pytest suite (runs without LLM calls)
- `schema.sql` — Database schema and sample data
- `requirements.txt` — Python dependencies

## Run Locally
1. Create and activate a virtual environment, then install dependencies:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```
2. Configure secrets in `.streamlit/secrets.toml` (git-ignored) or environment variables:
   ```toml
   LLM_API_KEY = "your-gemini-api-key"
   LLM_MODEL = "gemini-3.5-flash-lite"
   ```
3. Run tests:
   ```powershell
   .\.venv\Scripts\python.exe -m pytest -v test_solver.py
   ```
4. Launch the app:
   ```powershell
   .\.venv\Scripts\python.exe -m streamlit run app.py
   ```

## Deploy on Streamlit Community Cloud
1. Push this repository to GitHub (make sure `.streamlit/secrets.toml`, `.env`, and `*.db` are **not** committed — they are listed in `.gitignore`).
2. Go to [share.streamlit.io](https://share.streamlit.io) and sign in with GitHub.
3. Click **New app**, select your repository and branch, and set **Main file path** to `app.py`.
4. Open **Advanced settings → Secrets** and paste:
   ```toml
   LLM_API_KEY = "your-gemini-api-key"
   LLM_MODEL = "gemini-3.5-flash-lite"
   ```
5. Click **Deploy**. Streamlit Community Cloud installs `requirements.txt` automatically and initializes `classrescue.db` from `schema.sql` on first run.

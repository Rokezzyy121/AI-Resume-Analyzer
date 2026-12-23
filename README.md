# AI Resume Analyzer

An AI-powered dual-portal web application that evaluates PDF resumes against job descriptions, calculates ATS match scores, identifies prioritized missing skills, generates structured learning roadmaps, and tracks candidate upskilling progress.

---

## Key Features & Architecture

1. **HR Recruitment Portal (`/hr`, `/hr/dashboard`):**
   - In-memory PDF resume upload and ATS screening against job descriptions.
   - Side-by-side candidate comparison (`/hr/compare`).
   - Recruitment funnel stages (`/hr/pipeline`) driven by centralized thresholds in `score_config.py`.
   - High-priority & overall skill gap aggregation (`/hr/skill_gaps`), job summaries (`/hr/jobs`), analytics (`/hr/analytics`), screening reports (`/hr/reports`), and read-only runtime settings (`/hr/settings`).
   - Candidate evaluation deletion with cascading cleanup of `skill_gaps` and `learning_progress`.

2. **Candidate Career Portal (`/candidate`, `/candidate/dashboard`):**
   - Personalized resume evaluation (`/candidate/analyze`) with embedded weekly learning roadmap generation.
   - Curated free learning resources loaded from `data/curated_skill_resources.json` with safe schema validation and fallback templates.
   - Skill gap audit (`/candidate/skill_gaps`), weekly learning roadmap (`/candidate/roadmap`), milestone & evidence progress tracking (`/candidate/progress`), analysis history (`/candidate/history`), and active job matching (`/candidate/jobs`).
   - Updated resume comparison (`/candidate/improvement`, note: requires baseline records that include a stored `job_description`; see Known Limitations).

3. **Dual Access Modes (`PUBLIC_DEMO_MODE` vs. RBAC Authentication):**
   - **Public Demo Mode (`PUBLIC_DEMO_MODE=true`):** Direct access to both portals without login. Defaults to `true` in local development and **`false` in production** (`FLASK_ENV=production`).
   - **Authenticated RBAC Mode (`PUBLIC_DEMO_MODE=false`):** Enforces session login (`/login`), separate `/register/hr` and `/register/candidate` registration routes, Werkzeug password hashing, role decorators (`@hr_required`, `@candidate_required`), and candidate ownership verification.

---

## Technology Stack

- **Backend:** Python 3.14, Flask (`3.1.3`), Gunicorn (POSIX production WSGI server)
- **PDF Extraction:** `pdfplumber` (`0.11.10`) in-memory stream processing
- **AI / LLM Integration:** Groq API via `openai` (`3.52.0`) OpenAI-compatible client in JSON mode (`MODEL_NAME` default `openai/gpt-oss-120b`, `AI_TEMPERATURE=0.0`)
- **Database:** Supabase Managed PostgreSQL (`psycopg2-binary==2.9.13`, `ThreadedConnectionPool`, `sslmode=require`) with local SQLite 3 fallback (`PRAGMA foreign_keys = ON`)
- **Configuration:** `python-dotenv` (`1.2.4`)
- **Testing:** `pytest` (`9.2.0`)

---

## Project Structure

```text
AI_Resume_Analyzer/
├── app.py                              # Flask application, routes, auth/demo access control, startup config
├── score_config.py                     # Centralized pipeline stage and score badge thresholds
├── requirements.txt                    # Python dependencies
├── pytest.ini                          # Pytest pythonpath configuration
├── .env.example                        # Environment variable template (never commit real .env)
├── .gitignore                          # Git ignore rules (.env, venv, *.db, *.exe, __pycache__)
├── GEMINI.md                           # Project engineering & security guidelines
├── README.md                           # Setup, configuration, security, and deployment guide
│
├── data/
│   └── curated_skill_resources.json    # Externalized curated free resources and project templates
│
├── database/
│   ├── __init__.py                     # Package exports
│   ├── db.py                           # PostgreSQL pool + SQLite fallback CRUD and analytics queries
│   ├── new_supabase_schema.sql         # PostgreSQL (Supabase) schema with CITEXT, JSONB, indexes, and RLS
│   └── schema.sql                      # SQLite schema with foreign key constraints and indexes
│
├── utils/
│   ├── __init__.py                     # Package exports
│   ├── pdf_extractor.py                # PDF text extraction, cleaning, and readable-text validation
│   ├── ai_analyzer.py                  # Groq JSON-mode analyzer, anti-hallucination skill filtering, retries
│   └── roadmap_generator.py            # Personalized roadmap engine, curated JSON loader, progress tracker
│
├── frontend2/                          # Active default UI (FRONTEND_DIR=frontend2)
│   ├── templates/                      # Jinja2 templates (portal_select, auth/, hr/, candidate/, 4xx/500)
│   └── static/                         # CSS (frontend2.css) and JS (frontend2.js)
│
├── templates/ & static/                # Legacy UI theme (selectable via non-'frontend2' FRONTEND_DIR)
├── uploads/                            # Placeholder directory (.gitkeep; uploaded PDFs stay in memory)
└── tests/                              # Automated unit, route, configuration, and live Supabase test suite
```

---

## Local Setup & Installation

### 1. Create and Activate a Virtual Environment

**Windows (PowerShell):**
```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
```

**macOS / Linux:**
```bash
python3 -m venv venv
source venv/bin/activate
```

### 2. Install Dependencies
```bash
pip install -r requirements.txt
```
*(Note: `gunicorn` in `requirements.txt` uses the marker `sys_platform != "win32"` so it installs on Linux/macOS/container targets and does not block Windows local installs.)*

### 3. Configure Environment Variables
Copy `.env.example` to `.env` and fill in your credentials locally:

**Windows (PowerShell):**
```powershell
Copy-Item .env.example .env
```

**macOS / Linux:**
```bash
cp .env.example .env
```

| Variable | Description | Default / Example |
| :--- | :--- | :--- |
| `FLASK_APP` | Entry point module for Flask CLI | `app.py` |
| `FLASK_ENV` | Set to `production` for hardened production behavior | `development` |
| `FLASK_HOST` | Bind host for `python app.py` (`HOST` fallback supported) | `127.0.0.1` |
| `PORT` | Bind port for `python app.py` (`FLASK_PORT` fallback supported) | `5000` |
| `FLASK_DEBUG` | Enable reloader/debugger locally (`0` or `1`; forced `False` when `FLASK_ENV=production`) | `1` (dev) |
| `FRONTEND_DIR` | Selects `frontend2` UI or legacy `templates/`/`static/` | `frontend2` |
| `SECRET_KEY` | Flask session signing secret (**required** non-placeholder in production) | `your_secret_key_here` |
| `MAX_UPLOAD_MB` | Maximum PDF upload size enforced via `MAX_CONTENT_LENGTH` | `16` |
| `SESSION_LIFETIME_HOURS` | Permanent session lifetime in hours | `24` |
| `PUBLIC_DEMO_MODE` | Direct portal access without login (`false` default in production) | `true` (dev) |
| `GROQ_API_KEY` | API key for Groq OpenAI-compatible inference | `your_groq_api_key_here` |
| `GROQ_BASE_URL` | Groq OpenAI-compatible base endpoint | `https://api.groq.com/openai/v1` |
| `MODEL_NAME` | Groq model identifier used for analysis & roadmaps | `openai/gpt-oss-120b` |
| `AI_TEMPERATURE` | Sampling temperature clamped to `[0.0, 1.0]` | `0.0` |
| `DATABASE_URL` | Supabase PostgreSQL connection URI | `postgresql://postgres:...@host:5432/postgres` |
| `PG_POOL_MIN_CONN` | Minimum connections in `ThreadedConnectionPool` | `1` |
| `PG_POOL_MAX_CONN` | Maximum connections in `ThreadedConnectionPool` | `10` |
| `PG_CONNECT_TIMEOUT` | PostgreSQL connection timeout in seconds | `10` |
| `FORCE_SQLITE` | Set to `1` to force local SQLite fallback mode | `0` (unset) |

---

## Database Setup & Connection Testing

### Supabase PostgreSQL (Primary Backend)
1. Provision a PostgreSQL database (such as Supabase) and run [database/new_supabase_schema.sql](database/new_supabase_schema.sql) in the SQL editor to create the `users`, `analyses`, `skill_gaps`, and `learning_progress` tables, indexes, and Row Level Security (`ENABLE ROW LEVEL SECURITY`) policies.
2. Set `DATABASE_URL` in `.env`. All pool connections enforce `sslmode="require"` and use `RealDictCursor`.
3. Verify live connectivity:
   ```powershell
   pytest tests/test_supabase_connection.py -v
   ```

### SQLite Fallback (Local / Offline / Isolated Tests)
- Set `FORCE_SQLITE=1` in your environment (or pass `db_path=...` to helpers in `database/db.py`).
- Initialize the local SQLite database schema from [database/schema.sql](database/schema.sql):
  ```powershell
  python -c "from database import init_db; init_db()"
  ```

---

## Running the Application

### Local Development (Flask Development Server)
```powershell
python app.py
```
By default this binds to `http://127.0.0.1:5000/` (configurable via `FLASK_HOST` and `PORT`).
- Portal Gateway: `/`
- HR Portal: `/hr/dashboard`
- Candidate Portal: `/candidate/dashboard`

### Production Deployment (Gunicorn)
**Never run the Flask development server or `FLASK_DEBUG=1` in production.** Deploy behind a TLS reverse proxy using Gunicorn on Linux/container hosts:
```bash
export FLASK_ENV=production
export SECRET_KEY="<strong-random-64-char-secret>"
export PUBLIC_DEMO_MODE=false
gunicorn --bind 0.0.0.0:${PORT:-8000} --workers 2 --threads 4 app:app
```

---

## Security & Deployment Guidelines

1. **Secrets & `.env` Hygiene:**
   - Never hardcode `SECRET_KEY`, `GROQ_API_KEY`, or `DATABASE_URL` credentials in source files.
   - `.env` is ignored by `.gitignore` and must never be committed. Rotate any secret immediately if exposed.
   - Candidate resumes are processed strictly in memory streams; logs record only metadata (filename, IDs, match scores, timestamps, exception class names) — never raw resume text or `DATABASE_URL` passwords (`mask_database_url()` redacts credentials).
2. **`SECRET_KEY` Enforcement:**
   - When `FLASK_ENV=production`, `resolve_secret_key()` rejects empty or placeholder secrets with a `RuntimeError`.
   - `SESSION_COOKIE_HTTPONLY=True`, `SESSION_COOKIE_SAMESITE="Lax"`, and `SESSION_COOKIE_SECURE=True` (in production) are configured automatically.
3. **`PUBLIC_DEMO_MODE` Security Implications:**
   - When `PUBLIC_DEMO_MODE=true`, `/login` and `/register/*` redirect to `/` and portal decorators bypass authentication so anyone with access to the app can inspect evaluated records in the shared workspace.
   - **Use only synthetic/demo data when `PUBLIC_DEMO_MODE=true`.** Keep `PUBLIC_DEMO_MODE=false` (the automatic production default) for real user data.
4. **PostgreSQL & Database Persistence:**
   - Server connections use SSL (`sslmode=require`) and parameterized queries (`%s` for PostgreSQL, `?` for SQLite) across `database/db.py`.
   - Note that `analyses` does not currently store the raw `job_description` text in the schema; `/candidate/improvement` requires a stored `job_description` on baseline records and rejects comparisons when none is stored rather than substituting `job_title`.

---

## Running Tests & CLI Tools

Run the complete test suite:
```powershell
pytest -q
```
*(Live PostgreSQL suites automatically skip if network/Supabase connectivity is unavailable and run when `DATABASE_URL` is reachable.)*

Run focused test suites:
```powershell
pytest tests/test_database.py -v
pytest tests/test_frontend_routes.py tests/test_auth.py -v
pytest tests/test_ai_analyzer.py tests/test_roadmap_generator.py -v
```

Standalone CLI verification utilities:
```powershell
python utils/pdf_extractor.py tests/sample_resumes/sample_resume.pdf
python utils/ai_analyzer.py tests/sample_resumes/sample_resume.pdf "Seeking a Senior Backend Engineer with Python, Flask, PostgreSQL, and Docker experience."
python utils/roadmap_generator.py tests/sample_resumes/sample_resume.pdf "Seeking a Senior Backend Engineer with Python, Flask, PostgreSQL, and Docker experience."
```

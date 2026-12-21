# AI Resume Analyzer

An AI-powered web application that evaluates candidate resumes against job descriptions, computes match scores, identifies skill gaps, and offers actionable resume improvements.

---

## Current Status: Phase 1 (Planning & Environment Setup)

This repository is currently at **Phase 1: Project Setup and Environment Configuration**. Core application scaffolding, dependencies, virtual environment, and verification tests are in place.

---

## Technology Stack

- **Backend:** Python 3.14+, Flask
- **PDF Extraction:** pdfplumber
- **AI / LLM Integration:** OpenAI API (`gpt-4o-mini` default)
- **Database:** SQLite (to be initialized in Phase 2)
- **Configuration & Secrets:** python-dotenv
- **Testing:** pytest
- **Frontend:** HTML5, CSS3, JavaScript

---

## Project Structure

```text
ai_resume_analyzer/
│
├── app.py                  # Main Flask application entry point
├── requirements.txt        # Pinned Python package dependencies
├── pytest.ini              # Pytest configuration
├── .env                    # Environment variables (git-ignored, local only)
├── .env.example            # Template for environment variables
├── .gitignore              # Git ignore rules for secrets, virtualenv, and build artifacts
├── GEMINI.md               # Workspace rules and architectural constraints
│
├── uploads/                # Temporary directory for uploaded files (.gitkeep)
│
├── templates/              # Jinja2 HTML templates
│   └── index.html          # Application homepage
│
├── static/                 # Static web assets
│   ├── css/
│   │   └── style.css       # Main stylesheet
│   ├── js/                 # Client-side scripts (.gitkeep)
│   └── images/             # Static images and icons (.gitkeep)
│
├── database/               # Database migrations, schema, and SQLite DB files (.gitkeep)
│
├── tests/                  # Test suite
│   └── test_setup.py       # Phase 1 import and setup verification tests
│
└── README.md               # Project documentation and setup guide
```

---

## Environment Variables

Copy `.env.example` to create your local `.env`:

```bash
cp .env.example .env
```

| Variable | Description | Default / Example |
| :--- | :--- | :--- |
| `FLASK_APP` | Entry point for Flask CLI | `app.py` |
| `FLASK_DEBUG` | Enable/disable Flask debug mode (0 for off, 1 for on) | `1` (local dev only) |
| `SECRET_KEY` | Secret key for Flask session security | `your_secret_key_here` |
| `OPENAI_API_KEY` | OpenAI API key for resume analysis | `your_api_key_here` |
| `MODEL_NAME` | Target LLM model name | `gpt-4o-mini` |

> **Security Note:** Never commit `.env` or hardcode API keys into source files. `.env` is ignored by Git.

---

## Local Setup & Installation

### 1. Prerequisites
Ensure Python 3.10+ is installed on your system.

### 2. Create and Activate Virtual Environment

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

### 3. Install Dependencies
```bash
pip install -r requirements.txt
```

### 4. Run the Application

```powershell
python app.py
```

Open your browser and navigate to:
```
http://127.0.0.1:5000/
```

---

## Running Verification Tests

Phase 1 includes tests verifying that all required dependencies import correctly and that the Flask homepage route responds with HTTP 200 without requiring an API key:

```powershell
pytest
```

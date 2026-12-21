# Rules for the AI Resume Analyzer Project

## Project context
- Stack: Python, Flask, SQLite, pdfplumber, and an LLM API. The model name comes from the `MODEL_NAME` environment variable.
- The web app takes a PDF resume and a job description, then returns a match score, matched and missing skills, and edit suggestions. Every analysis is saved.
- This is a solo portfolio project. Keep the code small, readable, and easy to explain.

## Secrets and configuration
- NEVER hardcode API keys, secret keys, or passwords in source files.
- Read all secrets from environment variables. Load them from `.env` with python-dotenv.
- `.env` MUST be listed in `.gitignore`. NEVER commit it.
- If a secret appears in code or in Git history, tell the user to revoke it and create a new one.
- NEVER run with `debug=True` in production. Control debug mode with an environment variable.
- The Flask `secret_key` MUST come from an environment variable outside local development.

## AI output handling
- Request JSON output from the model (JSON mode) and set temperature to 0.
- Parse the response inside try/except. On failure, retry once, then raise a clear error.
- Validate every field before use: convert `match_score` to an int, clamp it to 0–100, strip list items, drop empty items, and cap text lengths.
- Keep a matched skill only if it appears in the resume text (case-insensitive).
- Truncate the resume and job description to fixed maximum lengths before sending them.
- NEVER render AI output with the `|safe` filter or as raw HTML.

## Personal data
- Resumes contain personal data. NEVER print, log, or include resume text in error messages.
- Log only metadata: file name, score, timestamp, and exception type.
- Provide a way to delete an analysis and its related rows.
- Send resume data only to the configured LLM provider. Do not send it to any other service.

## File uploads
- Accept only `.pdf` files. Check the extension and reject everything else with a clear message.
- Set a maximum upload size with `MAX_CONTENT_LENGTH`. Handle the 413 error with a friendly message.
- Before calling the AI, check that the extracted text is long enough. If it isn't, tell the user the PDF may be scanned.
- Work with the uploaded file stream. Do not save uploaded resumes to disk unless the user asks.

## Database
- Use parameterized queries (`?` placeholders) for every value. NEVER build SQL with f-strings or string concatenation.
- Run `PRAGMA foreign_keys = ON` on every connection.
- Save an analysis and its skill gaps in one transaction. Commit only after every insert succeeds, and roll back on error.
- Keep the schema in `schema.sql`. Use `CREATE TABLE IF NOT EXISTS` so setup can run more than once.
- Store timestamps in UTC and label them as UTC in the UI.
- Do aggregation in SQL (GROUP BY, COUNT, LAG) rather than looping over rows in Python.

## Web and forms
- Upload forms MUST use `enctype="multipart/form-data"`.
- Use POST for anything that creates or changes data. Use GET only for reading.
- Show a flash message for each user error. NEVER show a raw stack trace or a 500 page to the user.
- While an analysis runs, disable the submit button and show a progress message. Prevent duplicate submissions.
- Return 404 when an analysis ID doesn't exist.

## Error handling
- Catch expected errors (unreadable PDF, validation failure, API error) and show a specific message for each.
- Catch unexpected errors at the route level, log them with `app.logger.exception`, and show a generic message.
- NEVER swallow an exception silently.

## Testing
- Write pytest tests for the validation logic and the missing-skill check. These tests must run without an API key.
- Before finishing any feature, test with at least three resumes: a text PDF, a two-column PDF, and a scanned PDF.
- Test every failure case: wrong file type, short job description, oversized file, and invalid API key.
- Do NOT mark a phase complete until its "Done when" checkpoint passes.

## Deployment
- Use gunicorn in production. NEVER use the Flask development server in production.
- Store the database on persistent storage, or use PostgreSQL. Warn the user if the host resets files on deploy.
- Keep the README current: setup steps, required environment variables, and how to run locally.

## Working style
- Build in phase order. Do not add features outside the current phase without asking the user first.
- Keep each change small. After each step, explain what changed and why.
- If a requirement is unclear, ask one focused question before writing code.
- Use plain language in explanations.

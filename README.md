# Medical mock exams

Builds FMGE mock exams from questions that already exist in your own Google Drive, runs them under official timing, and scores them. It never writes or rewrites a question.

- `backend/`: FastAPI, Postgres, background jobs (Render)
- `frontend/`: React (Vercel)
- [Setup](docs/SETUP.md), [Using it](docs/GUIDE.md), [What's done and what isn't](docs/STATUS.md)

This repository holds code only. Never commit question papers, keys or passwords.

## Run it locally

```
createdb medexam
cd backend && python -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt -r requirements-dev.txt
export DATABASE_URL=postgresql://localhost/medexam SETUP_CODE=choose-one COOKIE_SECURE=false
alembic upgrade head && uvicorn app.main:app --port 8000
cd ../frontend && npm ci && npm run dev
```

Tests need an empty database called `test`, which they wipe: `TEST_DATABASE_URL=postgresql://localhost/test python -m pytest`.
Scanned pages need `tesseract` installed.

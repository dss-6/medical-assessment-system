import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy import text
from . import worker
from .config import settings
from .db import SessionLocal
from .routers import auth, bank, manage, take
from .services import patterns

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


@asynccontextmanager
async def lifespan(_):
    with SessionLocal() as db: patterns.seed(db)
    if settings().worker_enabled: worker.start()
    yield
    worker.stop()


app = FastAPI(title="Medical mock exams", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
for m in (auth, bank, manage, take): app.include_router(m.r)


@app.middleware("http")
async def headers(request, call_next):
    resp = await call_next(request)
    resp.headers.setdefault("Cache-Control", "no-store")
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


@app.get("/api/health")
def health():
    try:
        with SessionLocal() as db: db.execute(text("select 1"))
        return {"ok": True}
    except Exception:
        return JSONResponse({"ok": False}, 503)

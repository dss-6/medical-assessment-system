"""Background jobs inside the web process (free hosting has no separate worker). Jobs live in Postgres, so a
restart or a sleeping server only delays them."""
import logging
import threading
import time
from datetime import timedelta
from sqlalchemy import or_, select
from .db import SessionLocal
from .models import Attempt, Job, now
from .services import exam, ingest
from .services.drive import DriveError

log = logging.getLogger("worker")
STALE = timedelta(minutes=6)
_stop = threading.Event()


def claim():
    with SessionLocal() as db:
        j = db.scalar(select(Job).where(or_(Job.status == "queued", (Job.status == "running") & (Job.heartbeat_at < now() - STALE)))
                      .order_by(Job.kind == "extract", Job.id).limit(1).with_for_update(skip_locked=True))
        if not j: return None
        if j.attempts >= 3:
            j.status, j.error, j.finished_at = "failed", "Stopped after three tries; the server may have run out of memory on this file.", now()
            if j.kind == "extract":
                from .models import SourceFile
                f = db.get(SourceFile, j.payload["file_id"]); f.status, f.error = "failed", j.error
            db.commit(); return None
        j.status, j.heartbeat_at, j.attempts = "running", now(), j.attempts + 1
        db.commit()
        return j.id, j.kind, j.payload


def run_one() -> bool:
    got = claim()
    if not got: return False
    jid, kind, payload = got
    last = [time.monotonic()]

    def beat():
        if time.monotonic() - last[0] > 20:
            last[0] = time.monotonic()
            with SessionLocal() as s:
                s.get(Job, jid).heartbeat_at = now(); s.commit()
    err = None
    try:
        with SessionLocal() as db:
            if kind == "sync": ingest.sync_root(db, payload["root_id"], beat)
            elif kind == "extract": ingest.extract_file(db, payload["file_id"], beat)
            elif kind == "analyse": ingest.analyse(db, beat)
    except DriveError as e: err = str(e)
    except Exception as e:
        log.exception("job %s failed", jid); err = f"Unexpected error ({type(e).__name__})."
        if kind == "extract":
            from .models import SourceFile
            with SessionLocal() as db:
                f = db.get(SourceFile, payload["file_id"]); f.status, f.error = "failed", err; db.commit()
    with SessionLocal() as db:
        j = db.get(Job, jid); j.status, j.error, j.finished_at = ("failed" if err else "done"), err, now(); db.commit()
    return True


def sweep():
    """Close attempts whose time has run out even if the candidate never comes back."""
    with SessionLocal() as db:
        for aid in db.scalars(select(Attempt.id).where(Attempt.status == "in_progress")).all():
            exam.settle(db, aid)


def loop():
    t = 0.0
    while not _stop.is_set():
        try:
            if time.monotonic() - t > 60: t = time.monotonic(); sweep()
            if run_one(): continue
        except Exception: log.exception("worker loop")
        _stop.wait(4)


def start():
    _stop.clear(); threading.Thread(target=loop, daemon=True, name="worker").start()


def stop():
    _stop.set()

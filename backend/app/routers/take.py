"""Everything a candidate can reach. Answers are never sent before release."""
from fastapi import APIRouter, Depends, HTTPException, Response as HttpResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session
from ..db import get_db
from ..models import Assignment, Attempt, MediaBlob, MockTest, PaperQuestion, Response, User, now
from ..security import audit, candidate
from ..services import exam

r = APIRouter(prefix="/api/me")


def info(t: MockTest):
    p = t.paper
    return {"id": t.id, "title": t.title, "exam": p.exam, "paper": p.title, "opens_at": t.opens_at, "closes_at": t.closes_at, "status": t.status, "max_attempts": t.max_attempts,
            "questions": sum(s["questions"] for x in p.parts for s in x["sections"]), "minutes": sum(s["minutes"] for x in p.parts for s in x["sections"]), "parts": p.parts,
            "mark_correct": float(p.pattern.mark_correct), "mark_wrong": float(p.pattern.mark_wrong), "pass_marks": float(p.pattern.pass_marks) if p.full_length and p.pattern.pass_marks else None,
            "strict_timing": t.strict_timing, "full_length": p.full_length}


def assigned(db, u, tid) -> MockTest:
    t = db.scalar(select(MockTest).join(Assignment, Assignment.test_id == MockTest.id).where(MockTest.id == tid, Assignment.user_id == u.id))
    if not t: raise HTTPException(404, "Test not found.")
    return t


def own(db, u, aid) -> Attempt:
    a = db.scalar(select(Attempt).where(Attempt.id == aid, Attempt.user_id == u.id))
    if not a: raise HTTPException(404, "Attempt not found.")
    return exam.settle(db, aid) if a.status == "in_progress" else a


@r.get("/tests")
def tests(u: User = Depends(candidate), db: Session = Depends(get_db)):
    out, t0 = [], now()
    for t in db.scalars(select(MockTest).join(Assignment, Assignment.test_id == MockTest.id).where(Assignment.user_id == u.id, MockTest.status != "archived").order_by(MockTest.opens_at.desc())).all():
        atts = [own(db, u, i) for i in db.scalars(select(Attempt.id).where(Attempt.test_id == t.id, Attempt.user_id == u.id).order_by(Attempt.number)).all()]
        live = next((a for a in atts if a.status == "in_progress"), None); rel = exam.released(t)
        state = "in_progress" if live else "upcoming" if t0 < t.opens_at else "available" if t.status == "published" and t0 < t.closes_at and len(atts) < t.max_attempts else "completed" if atts else "closed"
        out.append({**info(t), "state": state, "live_attempt": live.id if live else None, "attempts": [
            {"id": a.id, "number": a.number, "submitted_at": a.submitted_at, "released": rel, "score": float(a.score) if rel else None, "max_score": float(a.max_score) if rel else None}
            for a in atts if a.status == "submitted"]})
    return out


@r.post("/tests/{tid}/start")
def start(tid: int, u: User = Depends(candidate), db: Session = Depends(get_db)):
    t = assigned(db, u, tid)
    db.execute(text("select pg_advisory_xact_lock(:a, :b)"), {"a": tid, "b": u.id})
    a = exam.start(db, t, u); audit(db, u, "attempt.started", "attempt", a.id); db.commit()
    return {"attempt_id": a.id}


def state(db: Session, a: Attempt) -> dict:
    secs, t = exam.sections(db, a.id), now()
    kind, cur = ("over", None) if a.status != "in_progress" else exam.phase(secs, t)
    d = {"id": a.id, "title": a.test.title, "status": a.status, "now": t, "phase": kind, "strict_timing": a.test.strict_timing, "section": cur.section if cur else None,
         "until": (cur.closes_at if kind == "section" else cur.opens_at) if cur else None,
         "sections": [{"section": s.section, "name": s.name, "opens_at": s.opens_at, "closes_at": s.closes_at} for s in secs], "questions": []}
    if kind == "section":
        for q, resp in db.execute(select(PaperQuestion, Response).join(Response, (Response.pq_id == PaperQuestion.id) & (Response.attempt_id == a.id)).where(
                PaperQuestion.paper_id == a.paper_id, PaperQuestion.section == cur.section).order_by(PaperQuestion.position)):
            s = q.snapshot
            d["questions"].append({"id": q.id, "position": q.position, "stem": s["stem"], "options": s["options"], "images": s["images"], "selected": resp.selected,
                                   "review": resp.review, "guess": resp.guess, "visited": resp.visited})
    return d


@r.get("/attempts/{aid}")
def get(aid: int, u: User = Depends(candidate), db: Session = Depends(get_db)):
    return state(db, own(db, u, aid))


class Event(BaseModel):
    client_id: str = Field(min_length=8, max_length=64)
    pq_id: int
    kind: str = Field(max_length=20)
    value: str | None = Field(None, max_length=40)


class Events(BaseModel):
    events: list[Event] = Field(max_length=300)


@r.post("/attempts/{aid}/events")
def events(aid: int, b: Events, u: User = Depends(candidate), db: Session = Depends(get_db)):
    a = own(db, u, aid)
    return {**exam.save(db, a, [e.model_dump() for e in b.events]), "now": now(), "status": a.status}


@r.post("/attempts/{aid}/advance")
def advance(aid: int, u: User = Depends(candidate), db: Session = Depends(get_db)):
    own(db, u, aid); exam.advance(db, aid)
    return state(db, own(db, u, aid))


@r.post("/attempts/{aid}/submit")
def submit(aid: int, u: User = Depends(candidate), db: Session = Depends(get_db)):
    a = own(db, u, aid)
    if a.status == "in_progress":
        a = exam.settle(db, aid, "candidate", force=True); audit(db, u, "attempt.submitted", "attempt", aid); db.commit()
    return {"status": a.status}


@r.get("/attempts/{aid}/result")
def result(aid: int, u: User = Depends(candidate), db: Session = Depends(get_db)):
    a = own(db, u, aid)
    if a.status != "submitted": raise HTTPException(409, "This attempt isn't finished yet.")
    base = {"title": a.test.title, "number": a.number, "submitted_at": a.submitted_at, "released": exam.released(a.test)}
    if not base["released"]: return base
    done = db.scalars(select(Attempt).where(Attempt.user_id == u.id, Attempt.status == "submitted").order_by(Attempt.submitted_at)).all()
    return {**base, "report": exam.report(db, a), "review": exam.review(db, a) if a.test.review_allowed else None,
            "trend": [{"title": x.test.title, "number": x.number, "percent": round(100 * float(x.score) / float(x.max_score), 1)} for x in done if exam.released(x.test) and x.max_score]}


@r.get("/attempts/{aid}/media/{sha}")
def media(aid: int, sha: str, u: User = Depends(candidate), db: Session = Depends(get_db)):
    a = own(db, u, aid)
    st = select(PaperQuestion.snapshot).where(PaperQuestion.paper_id == a.paper_id)
    allowed = False
    if a.status == "in_progress":
        kind, cur = exam.phase(exam.sections(db, aid), now())
        if kind == "section": allowed = db.scalar(select(func.count()).select_from(PaperQuestion).where(PaperQuestion.paper_id == a.paper_id, PaperQuestion.section == cur.section, PaperQuestion.snapshot["images"].contains([sha])))
    elif exam.released(a.test) and a.test.review_allowed:
        allowed = any(sha in s["images"] + s["expl_images"] for s in db.scalars(st))
    m = db.get(MediaBlob, sha) if allowed else None
    if not m: raise HTTPException(404)
    return HttpResponse(m.data, media_type=m.mime, headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"})

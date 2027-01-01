"""Papers, mock tests, candidates, analytics and audit (administrators only)."""
import csv
import io
import secrets
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from statistics import mean, median
from fastapi import APIRouter, Depends, HTTPException, Query, Response as HttpResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, selectinload
from ..config import settings
from ..db import get_db
from ..models import (Assignment, Attempt, AuditLog, DriveRoot, ExamPattern, GenerationRun, Invitation, MockTest, Paper, PaperQuestion, Question,
                      Response, SourceFile, User, now)
from ..security import admin, audit, digest, end_sessions, hash_password, new_token
from ..services import assembly, exam

r = APIRouter(prefix="/api/admin", dependencies=[Depends(admin)])


@r.get("/dashboard")
def dashboard(db: Session = Depends(get_db)):
    cnt = lambda col, *w: {str(k): v for k, v in db.execute(select(col, func.count()).where(*w).group_by(col)).all()}
    done = db.scalars(select(Attempt).where(Attempt.status == "submitted")).all()
    return {"roots": db.scalar(select(func.count(DriveRoot.id)).where(DriveRoot.active)), "files": cnt(SourceFile.status), "questions": cnt(Question.status),
            "approved_by_exam": cnt(Question.exam, Question.status == "approved"), "papers": cnt(Paper.status), "tests": cnt(MockTest.status),
            "candidates": db.scalar(select(func.count(User.id)).where(User.role == "candidate")), "attempts": cnt(Attempt.status),
            "average_percent": round(mean(100 * float(a.score) / float(a.max_score) for a in done if a.max_score), 1) if done else None}


def pat(p: ExamPattern):
    return {"id": p.id, "exam": p.exam, "session": p.session, "version": p.version, "parts": p.parts, "total": p.total, "mark_correct": float(p.mark_correct),
            "mark_wrong": float(p.mark_wrong), "pass_marks": float(p.pass_marks) if p.pass_marks else None, "blueprint": p.blueprint, "reference_url": p.reference_url,
            "notes": p.notes, "verified": p.verified}


@r.get("/patterns")
def patterns(db: Session = Depends(get_db)):
    return [pat(p) for p in db.scalars(select(ExamPattern).order_by(ExamPattern.id.desc()))]


class PatternIn(BaseModel):
    exam: str
    session: str = Field(min_length=2, max_length=60)
    parts: list[dict]
    mark_correct: float
    mark_wrong: float
    pass_marks: float | None = None
    blueprint: dict[str, int]
    reference_url: str = Field(min_length=8, max_length=500)
    notes: str = Field("", max_length=3000)
    confirm_verified: bool = False


@r.post("/patterns")
def add_pattern(b: PatternIn, u: User = Depends(admin), db: Session = Depends(get_db)):
    """Patterns are never edited in place: a change is a new version, so old papers keep their rules."""
    try:
        parts = [{"name": str(p["name"])[:60], "break_after": int(p.get("break_after", 0)), "sections": [
            {"name": str(s["name"])[:60], "questions": int(s["questions"]), "minutes": int(s["minutes"])} for s in p["sections"]]} for p in b.parts]
        assert parts and all(p["sections"] and all(s["questions"] > 0 and s["minutes"] > 0 for s in p["sections"]) for p in parts)
    except (KeyError, ValueError, TypeError, AssertionError): raise HTTPException(422, "Each part needs sections with a name, questions and minutes.")
    total = sum(s["questions"] for p in parts for s in p["sections"])
    if sum(b.blueprint.values()) != total: raise HTTPException(422, f"Subject targets add up to {sum(b.blueprint.values())}, but the sections hold {total}.")
    if b.mark_correct <= 0 or b.mark_wrong > 0: raise HTTPException(422, "Marks for a wrong answer must be zero or negative.")
    v = (db.scalar(select(func.max(ExamPattern.version)).where(ExamPattern.exam == b.exam, ExamPattern.session == b.session)) or 0) + 1
    p = ExamPattern(exam=b.exam, session=b.session, version=v, parts=parts, mark_correct=b.mark_correct, mark_wrong=b.mark_wrong, pass_marks=b.pass_marks,
                    blueprint=b.blueprint, reference_url=b.reference_url, notes=b.notes, verified=b.confirm_verified)
    db.add(p); db.flush(); audit(db, u, "pattern.created", "pattern", p.id, exam=b.exam, session=b.session, version=v); db.commit()
    return pat(p)


@r.get("/coverage")
def coverage(pattern_id: int, db: Session = Depends(get_db)):
    p = db.get(ExamPattern, pattern_id)
    if not p: raise HTTPException(404, "Pattern not found.")
    pool, excluded, waiting, seen = assembly.coverage(db, p)
    subs = sorted(set(p.blueprint) | set(pool), key=lambda s: -p.blueprint.get(s, 0))
    return {"total": p.total, "records": seen, "eligible": sum(assembly.distinct(v) for v in pool.values()), "excluded": dict(excluded.most_common()),
            "subjects": [{"subject": s, "needed": p.blueprint.get(s, 0), "eligible": assembly.distinct(pool.get(s, [])), "waiting": waiting.get(s, 0)} for s in subs],
            "no_subject_waiting": waiting.get("No subject", 0)}


class GenIn(BaseModel):
    pattern_id: int
    paper_number: int | None = None
    full_length: bool = True
    questions: int | None = None
    blueprint: dict[str, int] | None = None
    source_exams: list[str] | None = None
    allow_reuse: bool = False
    title: str | None = Field(None, max_length=200)
    seed: int | None = None


@r.post("/generate")
def generate(b: GenIn, u: User = Depends(admin), db: Session = Depends(get_db)):
    if not db.get(ExamPattern, b.pattern_id): raise HTTPException(404, "Pattern not found.")
    run = assembly.generate(db, u, b.model_dump())
    return {"outcome": run.outcome, "report": run.report, "paper_id": run.paper_id}


def pbrief(p: Paper):
    return {"id": p.id, "title": p.title, "exam": p.exam, "status": p.status, "number": p.paper_number, "full_length": p.full_length, "version": p.version,
            "questions": sum(s["questions"] for x in p.parts for s in x["sections"]), "minutes": sum(s["minutes"] for x in p.parts for s in x["sections"]), "created_at": p.created_at}


@r.get("/papers")
def papers(db: Session = Depends(get_db)):
    return [pbrief(p) for p in db.scalars(select(Paper).order_by(Paper.id.desc()))]


def get_paper(db, pid):
    p = db.get(Paper, pid)
    if not p: raise HTTPException(404, "Paper not found.")
    return p


@r.get("/papers/{pid}")
def paper(pid: int, db: Session = Depends(get_db)):
    p = get_paper(db, pid)
    rows = db.scalars(select(PaperQuestion).where(PaperQuestion.paper_id == pid).order_by(PaperQuestion.position).options(
        *[selectinload(PaperQuestion.question).selectinload(x) for x in (Question.options, Question.media, Question.file)])).all()
    qs = []
    for x in rows:
        s = x.snapshot or assembly.freeze(x.question)
        qs.append({"position": x.position, "section": x.section, "question_id": x.question_id, **{k: s[k] for k in ("stem", "options", "images", "answer", "subject", "source")}})
    return {**pbrief(p), "parts": p.parts, "manifest": p.manifest, "pattern": pat(p.pattern), "validation": assembly.validate(db, p) if p.status == "draft" else p.manifest.get("validation"), "items": qs}


class Act(BaseModel):
    action: str


@r.post("/papers/{pid}")
def paper_act(pid: int, b: Act, u: User = Depends(admin), db: Session = Depends(get_db)):
    p = db.scalar(select(Paper).where(Paper.id == pid).with_for_update())
    if not p: raise HTTPException(404, "Paper not found.")
    if b.action == "approve" and p.status == "draft":
        checks = assembly.validate(db, p)
        if bad := [c for c in checks if not c["ok"]]: raise HTTPException(409, "This paper can't be approved yet: " + "; ".join(f"{c['check']} ({c['detail']})" for c in bad))
        for x in db.scalars(select(PaperQuestion).where(PaperQuestion.paper_id == pid)): x.snapshot = assembly.freeze(x.question)
        p.status, p.approved_by, p.approved_at, p.manifest = "approved", u.id, now(), {**p.manifest, "validation": checks}
    elif b.action == "archive" and p.status != "archived":
        if db.scalar(select(MockTest.id).where(MockTest.paper_id == pid, MockTest.status.in_(["published", "paused"])).limit(1)): raise HTTPException(409, "Close the mock tests that use this paper first.")
        p.status = "archived"
    elif b.action == "delete" and p.status == "draft":
        audit(db, u, "paper.deleted", "paper", pid, title=p.title); db.execute(delete(Paper).where(Paper.id == pid)); db.commit()
        return {"ok": True}
    else: raise HTTPException(409, "That can't be done to this paper now.")
    audit(db, u, f"paper.{b.action}", "paper", pid, title=p.title); db.commit()
    return pbrief(p)


class TestIn(BaseModel):
    title: str = Field(min_length=2, max_length=200)
    paper_id: int
    opens_at: datetime
    closes_at: datetime
    max_attempts: int = Field(1, ge=1, le=20)
    strict_timing: bool = True
    release_policy: str = "immediate"
    review_allowed: bool = True
    candidate_ids: list[int] = []


def tbrief(db, t: MockTest):
    ids = db.scalars(select(Assignment.user_id).where(Assignment.test_id == t.id)).all()
    st = Counter(db.scalars(select(Attempt.status).where(Attempt.test_id == t.id)))
    return {"id": t.id, "title": t.title, "paper_id": t.paper_id, "paper": t.paper.title, "status": t.status, "opens_at": t.opens_at, "closes_at": t.closes_at,
            "max_attempts": t.max_attempts, "strict_timing": t.strict_timing, "release_policy": t.release_policy, "review_allowed": t.review_allowed,
            "released": exam.released(t), "candidate_ids": ids, "in_progress": st["in_progress"], "submitted": st["submitted"]}


@r.get("/tests")
def tests(db: Session = Depends(get_db)):
    return [tbrief(db, t) for t in db.scalars(select(MockTest).order_by(MockTest.id.desc()))]


def assign(db, u, t, ids):
    have = set(db.scalars(select(Assignment.user_id).where(Assignment.test_id == t.id))); want = set(ids)
    good = set(db.scalars(select(User.id).where(User.id.in_(want))))
    started = set(db.scalars(select(Attempt.user_id).where(Attempt.test_id == t.id)))
    for i in good - have: db.add(Assignment(test_id=t.id, user_id=i))
    gone = have - want - started
    if gone: db.execute(delete(Assignment).where(Assignment.test_id == t.id, Assignment.user_id.in_(gone)))
    if good - have or gone: audit(db, u, "test.assigned", "test", t.id, added=sorted(good - have), removed=sorted(gone))


@r.post("/tests")
def add_test(b: TestIn, u: User = Depends(admin), db: Session = Depends(get_db)):
    p = get_paper(db, b.paper_id)
    if p.status != "approved": raise HTTPException(409, "Approve the paper before scheduling it.")
    if b.opens_at.tzinfo is None or b.closes_at.tzinfo is None or b.closes_at <= b.opens_at: raise HTTPException(422, "The closing time must be after the opening time.")
    if b.release_policy not in ("immediate", "after_close", "manual"): raise HTTPException(422, "Unknown release setting.")
    t = MockTest(**b.model_dump(exclude={"candidate_ids"})); db.add(t); db.flush()
    audit(db, u, "test.published", "test", t.id, title=t.title); assign(db, u, t, b.candidate_ids); db.commit()
    return tbrief(db, t)


class TestEdit(BaseModel):
    action: str | None = None
    candidate_ids: list[int] | None = None
    closes_at: datetime | None = None


@r.patch("/tests/{tid}")
def edit_test(tid: int, b: TestEdit, u: User = Depends(admin), db: Session = Depends(get_db)):
    t = db.get(MockTest, tid)
    if not t: raise HTTPException(404, "Test not found.")
    if b.candidate_ids is not None: assign(db, u, t, b.candidate_ids)
    if b.closes_at:
        if b.closes_at.tzinfo is None or b.closes_at <= t.opens_at: raise HTTPException(422, "The closing time must be after the opening time.")
        t.closes_at = b.closes_at; audit(db, u, "test.rescheduled", "test", tid, closes_at=b.closes_at.isoformat())
    if b.action:
        new = {"pause": "paused", "resume": "published", "close": "closed", "archive": "archived"}.get(b.action)
        if b.action == "release": t.released_at = now()
        elif b.action == "withhold": t.released_at = None; t.release_policy = "manual"
        elif new: t.status = new
        else: raise HTTPException(422, "Unknown action.")
        audit(db, u, f"test.{b.action}", "test", tid)
    db.commit()
    return tbrief(db, t)


@r.get("/tests/{tid}/analytics")
def analytics(tid: int, db: Session = Depends(get_db)):
    t = db.get(MockTest, tid)
    if not t: raise HTTPException(404, "Test not found.")
    atts = db.scalars(select(Attempt).where(Attempt.test_id == tid).order_by(Attempt.id)).all()
    done = [a for a in atts if a.status == "submitted"]
    pct = [100 * float(a.score) / float(a.max_score) for a in done if a.max_score]
    subj, people = defaultdict(Counter), []
    for a in atts:
        row = {"attempt_id": a.id, "name": a.user.name, "number": a.number, "status": a.status, "started_at": a.started_at, "submitted_at": a.submitted_at, "reason": a.submit_reason}
        if a in done:
            rep = exam.report(db, a)
            row.update({k: rep[k] for k in ("score", "max_score", "percent", "accuracy", "seconds", "blank")}, changes=rep["changes"].get("questions_changed", 0))
            for s in rep["subject"]:
                for k in ("total", "correct", "wrong", "blank", "seconds"): subj[s["name"]][k] += s[k]
        people.append(row)
    started = {a.user_id for a in atts}
    for x in db.scalars(select(User).join(Assignment, Assignment.user_id == User.id).where(Assignment.test_id == tid)):
        if x.id not in started: people.append({"attempt_id": None, "name": x.name, "status": "absent" if now() > t.closes_at else "not started"})
    ids = [a.id for a in done]; items = defaultdict(Counter); info = {}
    for sel, sec, pq in db.execute(select(Response.selected, Response.seconds, PaperQuestion).join(PaperQuestion, PaperQuestion.id == Response.pq_id).where(Response.attempt_id.in_(ids))) if ids else []:
        items[pq.id][sel or "blank"] += 1; items[pq.id]["seconds"] += sec; info[pq.id] = pq
    qs = [{"position": p.position, "question_id": p.question_id, "stem": p.snapshot["stem"][:140], "subject": p.snapshot["subject"], "answer": p.snapshot["answer"],
           "chosen": {o["label"]: items[i][o["label"]] for o in p.snapshot["options"]}, "blank": items[i]["blank"],
           "percent_correct": round(100 * items[i][p.snapshot["answer"]] / len(done)), "average_seconds": round(items[i]["seconds"] / len(done))} for i, p in info.items()]
    pm = t.paper.pattern.pass_marks if t.paper.full_length else None
    return {"test": tbrief(db, t), "submitted": len(done), "small_sample": len(done) < 10,
            "average": round(mean(pct), 1) if pct else None, "median": round(median(pct), 1) if pct else None, "lowest": round(min(pct), 1) if pct else None, "highest": round(max(pct), 1) if pct else None,
            "passed": sum(a.score >= pm for a in done) if pm else None, "timed_out": sum(a.submit_reason == "time_up" for a in done), "people": people,
            "subjects": sorted(({"name": k, **v, "percent": round(100 * v["correct"] / v["total"])} for k, v in subj.items()), key=lambda x: x["percent"]),
            "questions": sorted(qs, key=lambda x: (x["percent_correct"], x["position"]))}


@r.get("/tests/{tid}/export.csv")
def export(tid: int, u: User = Depends(admin), db: Session = Depends(get_db)):
    d = analytics(tid, db); out = io.StringIO(); w = csv.writer(out)
    cols = ["name", "number", "status", "score", "max_score", "percent", "accuracy", "blank", "seconds", "changes", "started_at", "submitted_at"]
    w.writerow(cols)
    safe = lambda v: "'" + v if isinstance(v, str) and v[:1] in "=+-@\t\r" else v
    for p in d["people"]: w.writerow([safe(p.get(c, "")) for c in cols])
    audit(db, u, "test.exported", "test", tid); db.commit()
    return HttpResponse(out.getvalue(), media_type="text/csv", headers={"Content-Disposition": f"attachment; filename=results-{tid}.csv"})


@r.get("/attempts/{aid}")
def attempt(aid: int, db: Session = Depends(get_db)):
    a = db.get(Attempt, aid)
    if not a or a.status != "submitted": raise HTTPException(404, "This attempt isn't finished.")
    return {"title": a.test.title, "name": a.user.name, "number": a.number, "submitted_at": a.submitted_at, "report": exam.report(db, a), "review": exam.review(db, a)}


@r.get("/candidates")
def candidates(db: Session = Depends(get_db)):
    inv = {}
    for i in db.scalars(select(Invitation).order_by(Invitation.id)): inv[i.user_id] = i.state
    n = dict(db.execute(select(Attempt.user_id, func.count()).where(Attempt.status == "submitted").group_by(Attempt.user_id)).all())
    return [{"id": u.id, "name": u.name, "email": u.email, "role": u.role, "disabled": u.disabled, "active": bool(u.password_hash), "invitation": inv.get(u.id), "completed": n.get(u.id, 0)}
            for u in db.scalars(select(User).order_by(User.role, User.name))]


class CandidateIn(BaseModel):
    people: list[dict] = Field(min_length=1, max_length=200)
    method: str = "invite"


def make_invite(db, u, x):
    for i in db.scalars(select(Invitation).where(Invitation.user_id == x.id, Invitation.accepted_at.is_(None), Invitation.revoked_at.is_(None))): i.revoked_at = now()
    t = new_token(); db.add(Invitation(user_id=x.id, token_hash=digest(t), expires_at=now() + timedelta(hours=settings().invite_hours)))
    audit(db, u, "invitation.created", "user", x.id)
    # After '#', so the token never reaches server logs.
    return f"{settings().public_app_url.rstrip('/')}/invite#{t}"


def make_temp(db, u, x):
    t = "-".join(secrets.token_hex(2) for _ in range(4)); x.password_hash, x.must_change_password = hash_password(t), True
    end_sessions(db, x.id); audit(db, u, "credentials.issued", "user", x.id)
    return t


@r.post("/candidates")
def add_candidates(b: CandidateIn, u: User = Depends(admin), db: Session = Depends(get_db)):
    out = []
    for p in b.people:
        name, email = str(p.get("name", "")).strip()[:120], str(p.get("email", "")).strip().lower()[:254]
        if not name or "@" not in email: out.append({"name": name, "email": email, "error": "Needs a name and a valid email."}); continue
        if db.scalar(select(User.id).where(User.email == email)): out.append({"name": name, "email": email, "error": "This email already has an account."}); continue
        x = User(email=email, name=name, role="candidate"); db.add(x); db.flush(); audit(db, u, "candidate.created", "user", x.id)
        out.append({"id": x.id, "name": name, "email": email, **({"link": make_invite(db, u, x)} if b.method == "invite" else {"temporary_password": make_temp(db, u, x)})})
    db.commit()
    return out


@r.post("/candidates/{uid}")
def candidate_act(uid: int, b: Act, u: User = Depends(admin), db: Session = Depends(get_db)):
    x = db.get(User, uid)
    if not x: raise HTTPException(404, "Account not found.")
    if x.role == "admin": raise HTTPException(409, "Administrator accounts can't be changed here.")
    res = {"ok": True}
    if b.action == "invite": res = {"link": make_invite(db, u, x), "name": x.name, "email": x.email}
    elif b.action == "temp": res = {"temporary_password": make_temp(db, u, x), "name": x.name, "email": x.email}
    elif b.action == "revoke":
        for i in db.scalars(select(Invitation).where(Invitation.user_id == uid, Invitation.accepted_at.is_(None), Invitation.revoked_at.is_(None))): i.revoked_at = now()
    elif b.action == "disable": x.disabled = True; end_sessions(db, uid)
    elif b.action == "enable": x.disabled = False
    else: raise HTTPException(422, "Unknown action.")
    audit(db, u, f"candidate.{b.action}", "user", uid); db.commit()
    return res


@r.get("/candidates/{uid}/history")
def history(uid: int, db: Session = Depends(get_db)):
    return [{"attempt_id": a.id, "title": a.test.title, "number": a.number, "at": a.submitted_at, "score": float(a.score), "max_score": float(a.max_score)}
            for a in db.scalars(select(Attempt).where(Attempt.user_id == uid, Attempt.status == "submitted").order_by(Attempt.submitted_at))]


@r.get("/audit")
def audit_log(page: int = Query(1, ge=1), db: Session = Depends(get_db)):
    rows = db.execute(select(AuditLog, User.name).join(User, User.id == AuditLog.user_id, isouter=True).order_by(AuditLog.id.desc()).offset((page - 1) * 50).limit(50)).all()
    return {"total": db.scalar(select(func.count(AuditLog.id))), "items": [{"id": a.id, "by": n or "—", "action": a.action, "entity": a.entity, "entity_id": a.entity_id, "detail": a.detail, "at": a.at} for a, n in rows]}

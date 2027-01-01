"""Timed attempts. The database clock decides everything; the browser only displays it."""
from collections import Counter, defaultdict
from datetime import timedelta
from decimal import Decimal
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from ..models import Attempt, AttemptSection, MockTest, PaperQuestion, Response, ResponseEvent, now

GRACE = timedelta(seconds=5)     # lets an answer already on its way arrive


def released(t: MockTest) -> bool:
    if t.released_at: return True
    return t.release_policy == "immediate" or (t.release_policy == "after_close" and now() >= t.closes_at)


def start(db: Session, test: MockTest, user) -> Attempt:
    live = db.scalar(select(Attempt).where(Attempt.test_id == test.id, Attempt.user_id == user.id, Attempt.status == "in_progress"))
    if live: return live
    t = now()
    if test.status != "published" or not (test.opens_at <= t < test.closes_at): raise HTTPException(409, "This test isn't open right now.")
    n = db.scalar(select(func.count()).select_from(Attempt).where(Attempt.test_id == test.id, Attempt.user_id == user.id))
    if n >= test.max_attempts: raise HTTPException(409, "You've used all your attempts for this test.")
    a = Attempt(test_id=test.id, user_id=user.id, paper_id=test.paper_id, number=n + 1, started_at=t)
    db.add(a); db.flush()
    i = 0
    for pi, p in enumerate(test.paper.parts):
        for s in p["sections"]:
            end = t + timedelta(minutes=s["minutes"])
            db.add(AttemptSection(attempt_id=a.id, section=i, part=pi, name=f"{p['name']}: {s['name']}", opens_at=t, closes_at=end)); t = end; i += 1
        t += timedelta(minutes=p.get("break_after") or 0)
    for pq in db.scalars(select(PaperQuestion.id).where(PaperQuestion.paper_id == test.paper_id)):
        db.add(Response(attempt_id=a.id, pq_id=pq))
    return a


def sections(db, aid):
    return db.scalars(select(AttemptSection).where(AttemptSection.attempt_id == aid).order_by(AttemptSection.section)).all()


def phase(secs, t):
    """('section', s) | ('break', next section) | ('over', None)"""
    for s in secs:
        if s.opens_at <= t < s.closes_at: return "section", s
        if t < s.opens_at: return "break", s
    return "over", None


def settle(db: Session, aid: int, reason="time_up", force=False) -> Attempt:
    """Finish and score an attempt once its time is over. Safe to call any number of times."""
    a = db.scalar(select(Attempt).where(Attempt.id == aid).with_for_update())
    if a.status != "in_progress": db.commit(); return a
    secs = sections(db, aid)
    if not force and now() < secs[-1].closes_at + GRACE: db.commit(); return a
    score(db, a)
    a.status, a.submit_reason = "submitted", reason
    a.submitted_at = now() if force else secs[-1].closes_at
    db.commit()
    return a


def score(db: Session, a: Attempt):
    pat = a.test.paper.pattern
    c = Counter()
    for sel, snap in db.execute(select(Response.selected, PaperQuestion.snapshot).join(PaperQuestion, PaperQuestion.id == Response.pq_id).where(Response.attempt_id == a.id)):
        c["blank" if not sel else "correct" if sel == snap["answer"] else "wrong"] += 1
    a.correct, a.wrong, a.blank = c["correct"], c["wrong"], c["blank"]
    a.score = a.correct * Decimal(pat.mark_correct) + a.wrong * Decimal(pat.mark_wrong)
    a.max_score = sum(c.values()) * Decimal(pat.mark_correct)
    a.scoring = {"pattern_id": pat.id, "version": pat.version, "correct": str(pat.mark_correct), "wrong": str(pat.mark_wrong), "blank": "0"}


def shift(secs, from_section: int, to):
    """Move a section and everything after it earlier."""
    first = next(s for s in secs if s.section == from_section)
    d = first.opens_at - to
    for s in secs:
        if s.section >= from_section: s.opens_at -= d; s.closes_at -= d


def advance(db: Session, aid: int):
    """Start the next part early from a break, or (practice timing only) finish a section early."""
    a = db.scalar(select(Attempt).where(Attempt.id == aid).with_for_update())
    if a.status != "in_progress": return
    t, secs = now(), sections(db, aid)
    kind, s = phase(secs, t)
    if kind == "break": shift(secs, s.section, t)
    elif kind == "section":
        if a.test.strict_timing: raise HTTPException(409, "In this exam the next section opens only when the time runs out.")
        nxt = next((x for x in secs if x.section == s.section + 1), None)
        s.closes_at = t
        if nxt and nxt.part == s.part: shift(secs, nxt.section, t)
    db.commit()


KINDS = {"view", "select", "clear", "review", "guess", "time"}


def save(db: Session, a: Attempt, events: list[dict]) -> dict:
    db.scalar(select(Attempt.id).where(Attempt.id == a.id).with_for_update()); db.refresh(a)
    t = now(); secs = {s.section: s for s in sections(db, a.id)}
    known = set(db.scalars(select(ResponseEvent.client_id).where(ResponseEvent.attempt_id == a.id, ResponseEvent.client_id.in_([e["client_id"] for e in events]))))
    pqs = {p.id: p for p in db.scalars(select(PaperQuestion).where(PaperQuestion.id.in_({e["pq_id"] for e in events}), PaperQuestion.paper_id == a.paper_id))}
    res = {r.pq_id: r for r in db.scalars(select(Response).where(Response.attempt_id == a.id, Response.pq_id.in_(list(pqs))))}
    done, refused = [], []
    for e in events:
        cid, pq, kind, val = e["client_id"], pqs.get(e["pq_id"]), e["kind"], e.get("value")
        if cid in known: done.append(cid); continue
        s = secs.get(pq.section) if pq else None
        ok = a.status == "in_progress" and s and kind in KINDS and s.opens_at <= t < s.closes_at + GRACE
        if ok and kind == "select": ok = val in {o["label"] for o in pq.snapshot["options"]}
        if not ok: refused.append(cid); continue
        r = res[pq.id]; r.updated_at = t
        if kind == "view": r.visited = True
        elif kind == "select": r.selected = val; r.first_selected = r.first_selected or val
        elif kind == "clear": r.selected = None
        elif kind == "review": r.review = val == "1"
        elif kind == "guess": r.guess = val == "1"
        elif kind == "time":
            sec = min(max(int(val or 0), 0), 300)
            r.seconds = min(r.seconds + sec, int((s.closes_at - s.opens_at).total_seconds()))
        db.add(ResponseEvent(attempt_id=a.id, pq_id=pq.id, client_id=cid, kind=kind, value=val, at=t))
        known.add(cid); done.append(cid)
    db.commit()
    return {"saved": done, "refused": refused}


def report(db: Session, a: Attempt) -> dict:
    """Everything derived from stored responses and events, so it can always be recalculated."""
    rows = db.execute(select(Response, PaperQuestion).join(PaperQuestion, PaperQuestion.id == Response.pq_id).where(Response.attempt_id == a.id).order_by(PaperQuestion.position)).all()
    hist = defaultdict(list)
    for pid, kind, v in db.execute(select(ResponseEvent.pq_id, ResponseEvent.kind, ResponseEvent.value).where(ResponseEvent.attempt_id == a.id, ResponseEvent.kind.in_(["select"])).order_by(ResponseEvent.id)):
        if not hist[pid] or hist[pid][-1] != v: hist[pid].append(v)
    names = [(p["name"], s["name"]) for p in a.test.paper.parts for s in p["sections"]]
    dims = {k: defaultdict(lambda: Counter()) for k in ("subject", "topic", "system", "section", "type")}
    ch = Counter(); marks = Counter()
    for r, pq in rows:
        s = pq.snapshot; key = "blank" if not r.selected else "correct" if r.selected == s["answer"] else "wrong"
        typ = "Image-based" if s["images"] else "Clinical case" if s["is_case"] else "Direct"
        for d, v in (("subject", s["subject"]), ("topic", s.get("topic")), ("system", s.get("system")), ("section", ": ".join(names[pq.section])), ("type", typ)):
            if v: dims[d][v][key] += 1; dims[d][v]["total"] += 1; dims[d][v]["seconds"] += r.seconds
        h = hist[pq.id]
        for x, y in zip(h, h[1:]): ch[("correct" if x == s["answer"] else "incorrect") + "_to_" + ("correct" if y == s["answer"] else "incorrect")] += 1
        ch["questions_changed"] += len(h) > 1
        marks["review"] += r.review; marks["guess"] += r.guess; marks["guess_correct"] += r.guess and key == "correct"
    att = (a.correct or 0) + (a.wrong or 0)
    table = lambda d: [{"name": k, **{x: v[x] for x in ("total", "correct", "wrong", "blank", "seconds")}, "percent": round(100 * v["correct"] / v["total"])}
                       for k, v in sorted(d.items(), key=lambda kv: kv[1]["correct"] / kv[1]["total"])]
    pat = a.test.paper.pattern
    return {"score": float(a.score or 0), "max_score": float(a.max_score or 0), "percent": round(100 * float(a.score or 0) / float(a.max_score or 1), 1),
            "correct": a.correct, "wrong": a.wrong, "blank": a.blank, "accuracy": round(100 * a.correct / att, 1) if att else None,
            "pass_marks": float(pat.pass_marks) if pat.pass_marks and a.test.paper.full_length else None,
            "changes": dict(ch), "marks": dict(marks), "seconds": sum(r.seconds for r, _ in rows), **{k: table(v) for k, v in dims.items()}}


def review(db: Session, a: Attempt) -> list[dict]:
    rows = db.execute(select(Response, PaperQuestion).join(PaperQuestion, PaperQuestion.id == Response.pq_id).where(Response.attempt_id == a.id).order_by(PaperQuestion.position)).all()
    return [{"position": p.position, "section": p.section, "selected": r.selected, "seconds": r.seconds, "review": r.review, "guess": r.guess,
             **{k: p.snapshot[k] for k in ("stem", "options", "images", "answer", "answer_origin", "explanation", "expl_images", "subject", "topic")},
             "source": {k: p.snapshot["source"].get(k) for k in ("file", "page", "number", "type", "session")}} for r, p in rows]

"""Knowledge base and question bank (administrators only)."""
import re
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session, selectinload
from ..db import get_db
from ..extract.parser import fingerprint
from ..models import (DriveRoot, ExtractionIssue, Job, MediaBlob, Paper, PaperQuestion, Question, QuestionChange, QuestionMedia, QuestionOption,
                      SourceFile, SyncRun, User)
from ..security import admin, audit
from ..services import ingest
from ..services.drive import FOLDER, Drive, DriveError, load_key
from ..services.subjects import SUBJECTS

r = APIRouter(prefix="/api/admin", dependencies=[Depends(admin)])
SOURCE_TYPES = ["official", "official_key", "reconstructed", "memory_based", "coaching", "textbook", "notes", "other"]
STATUSES = ["pending", "approved", "rejected", "needs_correction", "incomplete", "disputed", "duplicate"]
EXAMS = ["FMGE", "NEET PG", "INI-CET"]


@r.get("/kb")
def kb(db: Session = Depends(get_db)):
    acc, problem = load_key()
    runs = db.scalars(select(SyncRun).order_by(SyncRun.id.desc()).limit(10)).all()
    jobs = db.scalars(select(Job).where(Job.status.in_(["queued", "running"])).order_by(Job.id)).all()
    qn = dict(db.execute(select(Question.file_id, func.count()).group_by(Question.file_id)).all())
    ap = dict(db.execute(select(Question.file_id, func.count()).where(Question.status == "approved").group_by(Question.file_id)).all())
    iss = dict(db.execute(select(ExtractionIssue.file_id, func.count()).group_by(ExtractionIssue.file_id)).all())
    files = db.scalars(select(SourceFile).order_by(SourceFile.role.desc(), SourceFile.path, SourceFile.name)).all()
    return {"connected": bool(acc), "share_with": acc["client_email"] if acc else None, "problem": problem,
            "roots": [{"id": x.id, "name": x.name, "folder_id": x.folder_id} for x in db.scalars(select(DriveRoot).where(DriveRoot.active))],
            "runs": [{"id": x.id, "status": x.status, "counts": x.counts, "error": x.error, "at": x.started_at} for x in runs],
            "jobs": [{"id": j.id, "kind": j.kind, "status": j.status, "file_id": j.payload.get("file_id")} for j in jobs],
            "source_types": SOURCE_TYPES,
            "files": [{"id": f.id, "name": f.name, "path": f.path, "size": f.size, "role": f.role, "source_type": f.source_type, "rights_confirmed": f.rights_confirmed,
                       "status": f.status, "error": f.error, "pages_total": f.pages_total, "pages_done": f.pages_done, "exam": f.exam_hint, "subject": f.subject_hint,
                       "url": f.web_url, "questions": qn.get(f.id, 0), "approved": ap.get(f.id, 0), "issues": iss.get(f.id, 0)} for f in files]}


class RootIn(BaseModel):
    link: str = Field(max_length=500)


@r.post("/roots")
def add_root(b: RootIn, u: User = Depends(admin), db: Session = Depends(get_db)):
    m = re.search(r"(?:folders/|id=)([\w-]{10,})", b.link) or re.fullmatch(r"\s*([\w-]{10,})\s*", b.link)
    if not m: raise HTTPException(422, "Paste the link to a Google Drive folder.")
    try: f = Drive().meta(m.group(1))
    except DriveError as e: raise HTTPException(400, str(e))
    if f["mimeType"] != FOLDER: raise HTTPException(422, "That link is a file. Paste a folder link.")
    root = db.scalar(select(DriveRoot).where(DriveRoot.folder_id == f["id"]))
    if root: root.active, root.name = True, f["name"]
    else: root = DriveRoot(folder_id=f["id"], name=f["name"]); db.add(root)
    db.flush(); audit(db, u, "drive.connected", "root", root.id, name=root.name)
    ingest.enqueue(db, "sync", f"sync:{root.id}", root_id=root.id); db.commit()
    return {"id": root.id, "name": root.name}


@r.post("/roots/{rid}/sync")
def sync(rid: int, u: User = Depends(admin), db: Session = Depends(get_db)):
    if not db.get(DriveRoot, rid): raise HTTPException(404, "Folder not found.")
    ingest.enqueue(db, "sync", f"sync:{rid}", root_id=rid); audit(db, u, "drive.sync", "root", rid); db.commit()
    return {"ok": True}


@r.delete("/roots/{rid}")
def drop_root(rid: int, u: User = Depends(admin), db: Session = Depends(get_db)):
    x = db.get(DriveRoot, rid)
    if x: x.active = False; audit(db, u, "drive.disconnected", "root", rid); db.commit()
    return {"ok": True}


class FilesIn(BaseModel):
    ids: list[int] = Field(max_length=2000)
    action: str
    value: str | None = None


@r.post("/files")
def files(b: FilesIn, u: User = Depends(admin), db: Session = Depends(get_db)):
    fs = db.scalars(select(SourceFile).where(SourceFile.id.in_(b.ids))).all()
    for f in fs:
        if b.action == "extract":
            if f.status == "removed": raise HTTPException(409, f"“{f.name}” is no longer in Drive.")
            f.role, f.status, f.error = "question_source", "pending", None
            ingest.enqueue(db, "extract", f"extract:{f.id}", file_id=f.id)
        elif b.action == "reference":
            f.role, f.status, f.error = "reference", "reference", None
        elif b.action == "rights": f.rights_confirmed = b.value == "1"
        elif b.action == "source_type" and b.value in SOURCE_TYPES: f.source_type = b.value
        elif b.action == "exam" and b.value in EXAMS + [""]: f.exam_hint = b.value or None
        elif b.action == "subject" and (b.value in SUBJECTS or not b.value): f.subject_hint = b.value or None
        else: raise HTTPException(422, "Unknown action.")
    audit(db, u, f"file.{b.action}", "file", fs[0].id if len(fs) == 1 else None, count=len(fs), value=b.value); db.commit()
    return {"changed": len(fs)}


@r.get("/files/{fid}/issues")
def issues(fid: int, db: Session = Depends(get_db)):
    return [{"page": i.page, "kind": i.kind, "message": i.message} for i in
            db.scalars(select(ExtractionIssue).where(ExtractionIssue.file_id == fid).order_by(ExtractionIssue.page.nulls_first(), ExtractionIssue.id))]


def apply_filter(st, q="", status="", exam="", subject="", file_id=0, flag="", source_type="", image="", clean=False, qid=0):
    if q: st = st.where(or_(Question.stem.icontains(q, autoescape=True), Question.topic.icontains(q, autoescape=True),
                            Question.id.in_(select(QuestionOption.question_id).where(QuestionOption.text.icontains(q, autoescape=True)))))
    if qid: st = st.where(Question.id == qid)
    if status == "excluded": st = st.where(Question.excluded)
    elif status: st = st.where(Question.status == status)
    if exam: st = st.where(Question.exam.is_(None) if exam == "none" else Question.exam == exam)
    if subject: st = st.where(Question.subject.is_(None) if subject == "none" else Question.subject == subject)
    if file_id: st = st.where(Question.file_id == file_id)
    if flag == "duplicates": st = st.where(Question.dup_group.is_not(None))
    elif flag == "suggested": st = st.where(Question.subject_origin == "suggested")
    elif flag: st = st.where(Question.flags.contains([flag]))
    if source_type: st = st.where(Question.file_id.in_(select(SourceFile.id).where(SourceFile.source_type == source_type)))
    if image == "1": st = st.where(Question.id.in_(select(QuestionMedia.question_id).where(QuestionMedia.role == "stem")))
    if clean: st = st.where(Question.flags == [], Question.answer.is_not(None))
    return st


def brief(q: Question):
    return {"id": q.id, "stem": q.stem[:260], "exam": q.exam, "session": q.exam_session, "subject": q.subject, "subject_origin": q.subject_origin, "status": q.status,
            "answer": q.answer, "flags": q.flags, "excluded": q.excluded, "dup_group": q.dup_group, "file": q.file.name, "page": q.page_start, "number": q.source_number,
            "images": sum(m.role == "stem" for m in q.media)}


@r.get("/questions")
def questions(q: str = Query("", max_length=200), status: str = "", exam: str = "", subject: str = "", file_id: int = 0, flag: str = "", source_type: str = "",
              image: str = "", clean: bool = False, sort: str = "id", page: int = Query(1, ge=1), db: Session = Depends(get_db)):
    f = dict(q=q, status=status, exam=exam, subject=subject, file_id=file_id, flag=flag, source_type=source_type, image=image, clean=clean)
    total = db.scalar(apply_filter(select(func.count(Question.id)), **f))
    order = {"id": [Question.id], "subject": [Question.subject, Question.id], "group": [Question.dup_group, Question.id], "confidence": [Question.confidence, Question.id]}.get(sort, [Question.id])
    rows = db.scalars(apply_filter(select(Question), **f).options(selectinload(Question.media), selectinload(Question.file)).order_by(*order).offset((page - 1) * 25).limit(25)).all()
    return {"total": total, "page": page, "items": [brief(x) for x in rows], "subjects": list(SUBJECTS), "statuses": STATUSES, "exams": EXAMS}


@r.get("/questions/{qid}")
def question(qid: int, db: Session = Depends(get_db)):
    q = db.get(Question, qid)
    if not q: raise HTTPException(404, "Question not found.")
    dup = db.scalars(select(Question).where(Question.dup_group == q.dup_group, Question.id != q.id).limit(10)).all() if q.dup_group else []
    use = db.execute(select(Paper.id, Paper.title, Paper.status).join(PaperQuestion).where(PaperQuestion.question_id == qid)).all()
    hist = db.execute(select(QuestionChange, User.name).join(User).where(QuestionChange.question_id == qid).order_by(QuestionChange.id.desc())).all()
    return {**brief(q), "stem": q.stem, "explanation": q.explanation, "source_answer": q.source_answer, "answer_origin": q.answer_origin, "topic": q.topic, "system": q.system,
            "difficulty": q.difficulty, "needs_image": q.needs_image, "is_case": q.is_case, "confidence": q.confidence, "year": q.exam_year,
            "options": [{"label": o.label, "source_label": o.source_label, "text": o.text} for o in q.options],
            "media": [{"sha": m.sha, "role": m.role} for m in q.media], "url": q.file.web_url, "source_type": q.file.source_type, "rights_confirmed": q.file.rights_confirmed,
            "duplicates": [brief(d) for d in dup], "papers": [{"id": a, "title": b, "status": c} for a, b, c in use],
            "history": [{"field": h.field, "old": h.old, "new": h.new, "reason": h.reason, "evidence": h.evidence, "by": n, "at": h.at} for h, n in hist]}


TAGS = {"subject", "system", "topic", "difficulty", "exam", "needs_image", "excluded", "status", "answer"}


class Edit(BaseModel):
    changes: dict = {}
    options: dict[str, str] | None = None     # extraction fix only
    stem: str | None = None                   # extraction fix only
    reason: str | None = Field(None, max_length=1000)
    evidence: str | None = Field(None, max_length=1000)


def log(db, q, u, field, old, new, b=None):
    db.add(QuestionChange(question_id=q.id, user_id=u.id, field=field, old=None if old is None else str(old), new=None if new is None else str(new),
                          reason=b.reason if b else None, evidence=b.evidence if b else None))


def block_reasons(q: Question):
    out = []
    if len(q.options) < 4 or any(not o.text for o in q.options): out.append("it doesn't have four complete options")
    if not q.answer: out.append("it has no answer")
    if q.needs_image and not any(m.role == "stem" for m in q.media): out.append("its image is missing")
    if len(q.stem) < 5: out.append("its text is missing")
    return out


@r.patch("/questions/{qid}")
def edit(qid: int, b: Edit, u: User = Depends(admin), db: Session = Depends(get_db)):
    q = db.scalar(select(Question).where(Question.id == qid).with_for_update())
    if not q: raise HTTPException(404, "Question not found.")
    if set(b.changes) - TAGS: raise HTTPException(422, "Unknown field.")
    # Source wording can only be changed to fix a reading error, with a reason, and never once a paper uses it.
    if b.stem is not None or b.options is not None:
        if not (b.reason or "").strip(): raise HTTPException(422, "Say what was read wrongly. Corrections must match the source page.")
        if db.scalar(select(Paper.id).join(PaperQuestion).where(PaperQuestion.question_id == qid, Paper.status == "approved").limit(1)):
            raise HTTPException(409, "An approved paper uses this question, so its wording is locked.")
        if b.stem is not None and b.stem.strip() != q.stem: log(db, q, u, "stem (reading fix)", q.stem, b.stem.strip(), b); q.stem = b.stem.strip()
        if b.options is not None:
            have = {o.label: o for o in q.options}
            for lab, txt in sorted(b.options.items()):
                if lab not in "ABCD" or not txt.strip(): raise HTTPException(422, "Options A to D all need text.")
                if lab not in have:
                    q.options.append(QuestionOption(position="ABCD".index(lab), label=lab, source_label=lab, text=txt.strip())); log(db, q, u, f"option {lab} (reading fix)", None, txt.strip(), b)
                elif have[lab].text != txt.strip(): log(db, q, u, f"option {lab} (reading fix)", have[lab].text, txt.strip(), b); have[lab].text = txt.strip()
        q.fingerprint = fingerprint(q.stem, [(o.label, o.text) for o in q.options])
        q.flags = [f for f in q.flags if f not in ("missing_options", "empty_option", "option_too_long", "repeated_option", "short_or_missing_stem", "unreadable_characters", "ocr_text", "ocr_low_confidence", "check_table_layout")]
    for f, v in b.changes.items():
        if f == "status": continue
        old = getattr(q, f)
        if v == "" : v = None
        if v == old: continue
        if f == "answer":
            if v not in {o.label for o in q.options}: raise HTTPException(422, "The answer must be one of the options.")
            if not (b.evidence or "").strip(): raise HTTPException(422, "Add the reference that supports this answer.")
            q.answer_origin = "admin"; q.flags = [x for x in q.flags if not x.startswith("answer_")]
        if f == "subject" and v is not None and v not in SUBJECTS: raise HTTPException(422, "Unknown subject.")
        if f == "subject": q.subject_origin = "admin" if v else None
        if f == "exam" and v is not None and v not in EXAMS: raise HTTPException(422, "Unknown exam.")
        if f == "difficulty" and v not in (None, "easy", "moderate", "difficult"): raise HTTPException(422, "Unknown difficulty.")
        if f in ("needs_image", "excluded"): v = bool(v)
        if f == "needs_image":
            if not (b.reason or "").strip(): raise HTTPException(422, "Say why this question doesn't need an image.")
            if not v: q.flags = [x for x in q.flags if x != "image_not_found"]
        log(db, q, u, f, old, v, b); setattr(q, f, v)
    if "status" in b.changes: set_status(db, q, u, b.changes["status"], b)
    db.commit()
    return question(qid, db)


def set_status(db, q, u, s, b=None):
    if s not in STATUSES: raise HTTPException(422, "Unknown status.")
    if s == "approved" and (why := block_reasons(q)): raise HTTPException(409, "This question can't be approved because " + " and ".join(why) + ".")
    if s != q.status: log(db, q, u, "status", q.status, s, b); q.status = s


class Bulk(BaseModel):
    action: str
    value: str | None = None
    ids: list[int] | None = Field(None, max_length=500)
    filter: dict | None = None


@r.post("/questions/bulk")
def bulk(b: Bulk, u: User = Depends(admin), db: Session = Depends(get_db)):
    st = select(Question).options(selectinload(Question.options), selectinload(Question.media))
    if b.ids is not None: st = st.where(Question.id.in_(b.ids))
    elif b.filter is not None:
        ok = {"q", "status", "exam", "subject", "file_id", "flag", "source_type", "image", "clean"}
        st = apply_filter(st, **{k: v for k, v in b.filter.items() if k in ok})
    else: raise HTTPException(422, "Choose some questions first.")
    done, skipped = 0, 0
    for q in db.scalars(st).all():
        if b.action == "approve":
            # Bulk approval only ever covers clean records; flagged ones need opening one by one.
            if q.status not in ("pending", "approved") or q.flags or block_reasons(q): skipped += 1; continue
            set_status(db, q, u, "approved"); done += 1
        elif b.action == "reject": set_status(db, q, u, "rejected"); done += 1
        elif b.action == "subject" and b.value in SUBJECTS:
            if q.subject != b.value or q.subject_origin != "admin": log(db, q, u, "subject", q.subject, b.value); q.subject, q.subject_origin = b.value, "admin"
            done += 1
        elif b.action == "confirm_subject":
            if q.subject and q.subject_origin == "suggested": q.subject_origin = "admin"; log(db, q, u, "subject confirmed", q.subject, q.subject); done += 1
        elif b.action == "exam" and b.value in EXAMS:
            if q.exam != b.value: log(db, q, u, "exam", q.exam, b.value); q.exam = b.value
            done += 1
        elif b.action in ("exclude", "include"):
            v = b.action == "exclude"
            if q.excluded != v: log(db, q, u, "excluded", q.excluded, v); q.excluded = v
            done += 1
        else: raise HTTPException(422, "Unknown action.")
    audit(db, u, f"questions.bulk_{b.action}", count=done, value=b.value); db.commit()
    return {"changed": done, "skipped": skipped}


@r.get("/media/{sha}")
def media(sha: str, db: Session = Depends(get_db)):
    m = db.get(MediaBlob, sha)
    if not m: raise HTTPException(404)
    return Response(m.data, media_type=m.mime, headers={"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"})

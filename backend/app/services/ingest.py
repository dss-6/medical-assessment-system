"""Sync, extraction, subject suggestions and duplicate detection."""
import math
import os
import re
from collections import Counter, defaultdict
import numpy as np
from rapidfuzz import fuzz, process
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, selectinload
from ..config import settings
from ..extract.documents import KINDS, Unreadable, open_document
from ..extract.parser import LETTERS, Parser, norm
from ..models import (DriveRoot, ExtractionIssue, Job, MediaBlob, PaperQuestion, Question, QuestionChange, QuestionMedia,
                      QuestionOption, SourceFile, SourceFileVersion, SyncRun, now)
from .drive import Drive, DriveError
from .subjects import exam_in, session_in, subject_in

QUESTIONY = re.compile(r"pyq|recall|exam ?paper|yearwise|question|\bq ?& ?a\b|\bqae\b|\btest\b|answers?\b|mcq", re.I)


def enqueue(db: Session, kind: str, key: str, **payload) -> Job:
    """One live job per key, so pressing a button twice never does the work twice."""
    j = db.scalar(select(Job).where(Job.key == key, Job.status.in_(["queued", "running"])))
    if not j:
        j = Job(kind=kind, key=key, payload=payload); db.add(j); db.flush()
    return j


def guess_type(name: str) -> str:
    n = name.lower()
    if "recall" in n: return "memory_based"
    if re.search(r"yearwise|exam ?paper", n): return "reconstructed"
    if "pyq" in n: return "reconstructed"
    if re.search(r"marrow|arise|test|workbook|day", n): return "coaching"
    return "other"


def sync_root(db: Session, root_id: int, beat):
    root = db.get(DriveRoot, root_id)
    run = SyncRun(root_id=root.id, counts={}); db.add(run); db.commit()
    c = Counter(); seen = set()
    try:
        drive = Drive()
        for f, path in drive.walk(root.folder_id, beat):
            seen.add(f["id"])
            ver = f.get("md5Checksum") or f["modifiedTime"]
            sf = db.scalar(select(SourceFile).where(SourceFile.drive_id == f["id"]))
            base = dict(name=f["name"], path=path, parent_id=(f.get("parents") or [None])[0], mime=f["mimeType"],
                        size=int(f.get("size", 0)), modified_time=f["modifiedTime"], web_url=f.get("webViewLink"), synced_at=now())
            if not sf:
                q = f["mimeType"] in KINDS and bool(QUESTIONY.search(f["name"])) and int(f.get("size", 0)) > 1000
                sf = SourceFile(root_id=root.id, drive_id=f["id"], version_hash=ver, role="question_source" if q else "reference",
                                source_type=guess_type(f["name"]), status="pending" if q else "reference",
                                exam_hint=exam_in(f["name"]) or exam_in(path),
                                subject_hint=subject_in(f["name"]) or subject_in(path.rsplit("/", 1)[-1]), **base)
                db.add(sf); db.flush(); c["new"] += 1
            else:
                if (sf.name, sf.path) != (base["name"], path): c["moved_or_renamed"] += 1
                changed = sf.version_hash != ver
                back = sf.status == "removed"
                for k, v in base.items(): setattr(sf, k, v)
                if changed or back:
                    sf.version_hash = ver
                    same = back and sf.extracted_hash == ver
                    sf.status = "indexed" if same else ("pending" if sf.role == "question_source" else "reference")
                    c["changed" if changed else "restored"] += 1
                else: c["unchanged"] += 1
            db.execute(insert(SourceFileVersion).values(file_id=sf.id, version_hash=ver, modified_time=f["modifiedTime"]).on_conflict_do_nothing())
        for sf in db.scalars(select(SourceFile).where(SourceFile.root_id == root.id, SourceFile.status != "removed")):
            if sf.drive_id not in seen:
                sf.status, sf.error = "removed", "No longer in the connected Drive folder."; c["removed"] += 1
        run.status = "done"
    except DriveError as e:
        db.rollback(); run = db.get(SyncRun, run.id); run.status, run.error = "failed", str(e)
    run.counts, run.finished_at = dict(c), now()
    db.commit()
    if run.status == "failed": raise DriveError(run.error)


def extract_file(db: Session, file_id: int, beat):
    sf = db.get(SourceFile, file_id)
    sf.status, sf.error, sf.pages_done = "processing", None, 0
    db.commit()
    path = None
    try:
        if sf.mime not in KINDS: raise Unreadable(f"Unsupported file type: {sf.mime}. Save it as PDF or DOCX and sync again.")
        if sf.size > settings().max_file_mb * 1024 * 1024:
            raise Unreadable(f"The file is {sf.size // 1048576} MB; the limit on this server is {settings().max_file_mb} MB. Split it and sync again.")
        path = Drive().download(sf.drive_id, sf.mime, beat)
        extract_path(db, sf, path, beat)
    except (Unreadable, DriveError) as e:
        db.rollback(); sf = db.get(SourceFile, file_id)
        sf.status, sf.error = "failed", str(e); db.commit()
    finally:
        if path: os.unlink(path)


def extract_path(db: Session, sf: SourceFile, path: str, beat=lambda: None):
    doc = open_document(path, sf.mime, settings().enable_ocr)
    items, issues, media_dims = [], [], {}
    sf.pages_total = doc.pages; db.commit()
    for i in range(doc.pages):
        its, media, iss = doc.page(i)
        items += its; issues += [(i + 1, k, m) for k, m in iss]
        for sha, (data, w, h) in media.items():
            media_dims[sha] = (w, h)
            db.execute(insert(MediaBlob).values(sha=sha, mime="image/jpeg", width=w, height=h, data=data).on_conflict_do_nothing())
        if i % 5 == 4 or i == doc.pages - 1:
            sf.pages_done = i + 1; db.commit(); beat()
    doc.close()
    ses, year = session_in(sf.name)
    parser = Parser(items, sf.exam_hint, ses, year, sf.subject_hint)
    found = parser.run()
    issues += parser.issues
    store(db, sf, found)
    db.execute(delete(ExtractionIssue).where(ExtractionIssue.file_id == sf.id))
    db.add_all(ExtractionIssue(file_id=sf.id, page=p, kind=k, message=m) for p, k, m in issues)
    if not found:
        db.add(ExtractionIssue(file_id=sf.id, kind="no_questions", message="No multiple-choice questions were found in this file. Nothing was created from its notes."))
    sf.extracted_hash = sf.version_hash
    sf.status = "needs_review" if any(f.flags for f in found) or issues or not found else "indexed"
    db.execute(delete(MediaBlob).where(MediaBlob.sha.in_(list(media_dims)), ~MediaBlob.sha.in_(select(QuestionMedia.sha))))
    db.commit()
    enqueue(db, "analyse", "analyse"); db.commit()


def status_for(flags) -> str:
    if any(f in flags for f in ("missing_options", "short_or_missing_stem", "empty_option", "image_not_found")): return "incomplete"
    if any(f in flags for f in ("answer_letter_text_mismatch", "answer_conflict_in_source")): return "disputed"
    return "pending"


def store(db: Session, sf: SourceFile, found):
    """Re-reading a file keeps every record a person has already reviewed or used."""
    old = {(q.fingerprint, q.source_number, q.exam_session): q for q in
           db.scalars(select(Question).where(Question.file_id == sf.id).options(selectinload(Question.options)))}
    keep = set()
    for p in found:
        key = (p.fingerprint, p.number, p.session)
        if key in old or key in keep:
            keep.add(key); q = old.get(key)
            if q: q.file_version, q.page_start, q.page_end = sf.version_hash, p.page_start, p.page_end
            continue
        keep.add(key)
        q = Question(file_id=sf.id, file_version=sf.version_hash, source_number=p.number, page_start=p.page_start, page_end=p.page_end,
                     locator={"page": p.page_start, "number": p.number}, stem=p.stem, explanation=p.explanation, source_answer=p.source_answer,
                     answer=p.answer, answer_origin=p.answer_origin, exam=p.exam, exam_session=p.session, exam_year=p.year, subject=p.subject,
                     subject_origin="source" if p.subject else None, is_case=p.is_case, needs_image=p.needs_image, flags=p.flags,
                     confidence=p.confidence, status=status_for(p.flags), fingerprint=p.fingerprint)
        q.options = [QuestionOption(position=i, label=LETTERS[i], source_label=l, text=t) for i, (l, t) in enumerate(p.options)]
        q.media = [QuestionMedia(sha=s, position=i, role=r, page=p.page_start)
                   for r, shas in (("stem", p.stem_images), ("explanation", p.expl_images)) for i, s in enumerate(dict.fromkeys(shas))]
        db.add(q)
    used = set(db.scalars(select(PaperQuestion.question_id)))
    for key, q in old.items():
        if key in keep: continue
        touched = db.scalar(select(func.count()).select_from(QuestionChange).where(QuestionChange.question_id == q.id))
        if q.id in used or touched:
            if "not_in_latest_version" not in q.flags: q.flags = q.flags + ["not_in_latest_version"]
            q.excluded = True
        else: db.delete(q)
    db.flush()


def _tokens(q):
    return [w for w in norm(q.stem + " " + " ".join(o.text for o in q.options)).split() if len(w) > 3]


def suggest_subjects(db: Session):
    """Naive Bayes trained only on questions whose subject is printed in the source or set by a person."""
    qs = db.scalars(select(Question).options(selectinload(Question.options))).all()
    train = [q for q in qs if q.subject and q.subject_origin in ("source", "admin")]
    target = [q for q in qs if not q.subject or q.subject_origin == "suggested"]
    if len(train) < 150 or not target: return 0
    counts, docs, total = defaultdict(Counter), Counter(), Counter()
    for q in train:
        ws = set(_tokens(q)); docs[q.subject] += 1; counts[q.subject].update(ws); total[q.subject] += len(ws)
    vocab = len({w for c in counts.values() for w in c})
    n = 0
    for q in target:
        ws = set(_tokens(q))
        sc = {s: math.log(docs[s] / len(train)) + sum(math.log((counts[s][w] + .3) / (total[s] + .3 * vocab)) for w in ws) for s in docs}
        top = sorted(sc.items(), key=lambda x: -x[1])[:2]
        if top and (len(top) < 2 or top[0][1] - top[1][1] > 2.0):
            q.subject, q.subject_origin = top[0][0], "suggested"; n += 1
        else:
            q.subject, q.subject_origin = None, None
    db.flush()
    return n


def group_duplicates(db: Session):
    """Gives likely duplicates the same group number. Nothing is merged or deleted."""
    rows = db.execute(select(Question.id, Question.stem, Question.fingerprint, Question.dup_group,
                             func.string_agg(QuestionOption.text, " ")).join(QuestionOption, isouter=True)
                      .group_by(Question.id).order_by(Question.id)).all()
    if not rows: return
    parent = list(range(len(rows)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]; i = parent[i]
        return i
    stems = [norm(r[1]) for r in rows]
    full = [s + " " + norm(r[4] or "") for s, r in zip(stems, rows)]
    fp = {}
    for i, r in enumerate(rows):
        j = fp.setdefault(r[2], i)
        if j != i: parent[find(i)] = find(j)
    step = 400
    for a in range(0, len(rows), step):
        m = process.cdist(full[a:a + step], full, scorer=fuzz.token_sort_ratio, score_cutoff=86, dtype=np.uint8)
        for x, y in zip(*np.nonzero(m)):
            i, j = a + int(x), int(y)
            if i < j and min(len(stems[i]), len(stems[j])) > 20: parent[find(j)] = find(i)
    size = Counter(find(i) for i in range(len(rows)))
    for i, r in enumerate(rows):
        root = find(i); g = rows[root][0] if size[root] > 1 else None
        if g != r[3]: db.execute(update(Question).where(Question.id == r[0]).values(dup_group=g))


def analyse(db: Session, beat):
    suggest_subjects(db); beat(); group_duplicates(db); db.commit()

"""The paper-building agent. It picks existing approved question IDs; it has no way to write a question.

Steps: validate pattern -> retrieve eligible records -> map to blueprint -> rank for the paper type -> select without
duplicates -> place in sections -> validate -> report. If the pool is short it stops and says exactly what is missing.
"""
import random
import re
from collections import Counter, defaultdict
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload
from ..models import ExamPattern, GenerationRun, Paper, PaperQuestion, Question, SourceFile, User
from ..security import audit

PAPER_TYPES = {1: "PYQ trend-based", 2: "High-yield comprehensive", 3: "Clinical and integrated", 4: "Examiner-style challenging"}
REASONING = re.compile(r"next (?:best )?step|most likely|best (?:initial|investigation|treatment|management)|except|not true|incorrect|false|all of the following|mechanism|gold standard", re.I)


def problems(q: Question, pattern: ExamPattern) -> list[str]:
    """Why a record can't be used. Empty means eligible."""
    out = []
    if q.status != "approved": out.append(f"status: {q.status}")
    if q.excluded: out.append("excluded by admin")
    if not q.file.rights_confirmed: out.append("source file not cleared for use")
    if q.file.status == "removed": out.append("source file removed from Drive")
    if len(q.options) != pattern.option_count: out.append(f"has {len(q.options)} options")
    if not q.answer or q.answer not in {o.label for o in q.options}: out.append("no approved answer")
    if q.needs_image and not any(m.role == "stem" for m in q.media): out.append("image missing")
    if not q.subject: out.append("no subject")
    return out


def scale(blueprint: dict, total: int) -> dict:
    """Largest-remainder scaling so subject targets add up to exactly `total`."""
    s = sum(blueprint.values()) or 1
    raw = {k: v * total / s for k, v in blueprint.items() if v > 0}
    out = {k: int(v) for k, v in raw.items()}
    for k in sorted(raw, key=lambda k: (out[k] - raw[k], k))[:total - sum(out.values())]: out[k] += 1
    return {k: v for k, v in out.items() if v}


def rank(q: Question, kind: int, repeats: Counter, newest: int) -> float:
    words, img = len(q.stem.split()), any(m.role == "stem" for m in q.media)
    hard = len(REASONING.findall(q.stem))
    freq = min(repeats[q.dup_group], 4) if q.dup_group else 0
    if kind == 1: return 2.0 * freq + (1.5 if q.file.source_type in ("official", "reconstructed", "memory_based") else 0) + (1 - min(newest - (q.exam_year or 0), 8) / 8)
    if kind == 2: return 0.8 * freq + (0.6 if words < 45 else 0)
    if kind == 3: return (2.5 if q.is_case else 0) + (2 if img else 0) + min(hard, 2) * .6
    if kind == 4: return min(words, 90) / 45 + min(hard, 3) * .8 + (1 if q.is_case else 0) + (.8 if img else 0)
    return 0


def used_elsewhere(db: Session, full_only=True):
    st = select(PaperQuestion.question_id, Question.dup_group).join(Paper).join(Question).where(Paper.status != "archived")
    if full_only: st = st.where(Paper.full_length)
    ids, groups = set(), set()
    for i, g in db.execute(st):
        ids.add(i)
        if g: groups.add(g)
    return ids, groups


def coverage(db: Session, pattern: ExamPattern, exams=None, allow_reuse=False):
    exams = exams or [pattern.exam]
    qs = db.scalars(select(Question).where(Question.exam.in_(exams)).options(
        selectinload(Question.options), selectinload(Question.media), selectinload(Question.file))).all()
    ids, groups = (set(), set()) if allow_reuse else used_elsewhere(db)
    pool, excluded, waiting = defaultdict(list), Counter(), Counter()
    for q in qs:
        why = problems(q, pattern)
        if not why and (q.id in ids or q.dup_group in groups): why = ["already in another full-length paper"]
        if why:
            excluded.update(why)
            if q.status == "pending": waiting[q.subject or "No subject"] += 1
        else: pool[q.subject].append(q)
    return pool, excluded, waiting, len(qs)


def distinct(qs):
    return len({q.dup_group or -q.id for q in qs})


def generate(db: Session, user: User, req: dict) -> GenerationRun:
    pattern = db.get(ExamPattern, req["pattern_id"])
    kind, full = req.get("paper_number") or 2, req.get("full_length", True)
    report = {"assumptions": [], "errors": []}

    def finish(outcome, paper=None):
        run = GenerationRun(user_id=user.id, request=req, outcome=outcome, report=report, paper_id=paper.id if paper else None)
        db.add(run); audit(db, user, f"paper.generate.{outcome}", "paper", paper.id if paper else None, exam=pattern.exam, number=kind); db.commit()
        return run

    if not pattern.verified: report["errors"].append("This exam pattern hasn't been checked against an official bulletin yet.")
    if full:
        if kind not in PAPER_TYPES: report["errors"].append("Full-length papers are numbered 1 to 4.")
        elif db.scalar(select(Paper.id).where(Paper.exam == pattern.exam, Paper.paper_number == kind, Paper.full_length, Paper.status != "archived")):
            report["errors"].append(f"{pattern.exam} Paper {kind} already exists. Archive it first to build a new version.")
        parts, total = pattern.parts, pattern.total
    else:
        total = int(req.get("questions") or 50)
        if not 5 <= total <= 150: report["errors"].append("A practice test can have 5 to 150 questions.")
        mpq = sum(s["minutes"] for p in pattern.parts for s in p["sections"]) / pattern.total
        parts = [{"name": "Practice", "break_after": 0, "sections": [{"name": "Practice section", "questions": total, "minutes": max(1, round(total * mpq))}]}]
    blueprint = {k: int(v) for k, v in (req.get("blueprint") or pattern.blueprint).items() if int(v) > 0}
    if full and sum(blueprint.values()) != total: report["errors"].append(f"Subject targets add up to {sum(blueprint.values())}; this paper needs {total}.")
    if report["errors"]: return finish("rejected")

    targets = blueprint if sum(blueprint.values()) == total else scale(blueprint, total)
    reuse = bool(req.get("allow_reuse"))
    exams = req.get("source_exams") or [pattern.exam]
    pool, excluded, waiting, seen = coverage(db, pattern, exams, reuse)
    newest = max((q.exam_year or 0 for qs in pool.values() for q in qs), default=0)
    repeats = Counter(q.dup_group for qs in pool.values() for q in qs if q.dup_group)
    seed = req.get("seed") or random.SystemRandom().randrange(1, 10 ** 9)
    rng = random.Random(seed)
    chosen, groups, short = [], set(), []
    for subj, need in targets.items():
        cands = sorted(pool.get(subj, []), key=lambda q: q.id)
        cands = sorted(cands, key=lambda q: -(rank(q, kind, repeats, newest) + rng.random() * 1.2))
        got = []
        for q in cands:
            if len(got) == need: break
            if q.dup_group and q.dup_group in groups: continue
            if q.dup_group: groups.add(q.dup_group)
            got.append(q)
        if len(got) < need:
            short.append({"subject": subj, "needed": need, "available": len(got), "short_by": need - len(got), "waiting_for_review": waiting.get(subj, 0)})
        chosen += got
    report.update(required=total, selected=len(chosen), records_checked=seen, excluded_reasons=dict(excluded.most_common()), shortages=short,
                  waiting_for_review=dict(waiting), seed=seed)
    if short:
        report["remedies"] = ["Approve questions that are waiting for review.", "Connect or switch on more question files.",
                              "Change the subject targets, if the official pattern allows it.", "Build a shorter practice test instead."]
        return finish("blocked")

    flat = [(pi, s) for pi, p in enumerate(parts) for s in p["sections"]]
    by = defaultdict(list)
    for q in chosen: by[q.subject].append(q)
    buckets, room, k = [[] for _ in flat], [s["questions"] for _, s in flat], 0
    for subj in sorted(by, key=lambda s: -len(by[s])):        # deal each subject round the sections
        rng.shuffle(by[subj])
        for q in by[subj]:
            while len(buckets[k % len(flat)]) >= room[k % len(flat)]: k += 1
            buckets[k % len(flat)].append(q); k += 1
    ids, _ = used_elsewhere(db, False)
    title = req.get("title") or (f"{pattern.exam} Mock Paper {kind}: {PAPER_TYPES[kind]}" if full else f"{pattern.exam} practice test ({total} questions)")
    version = 1 + len(db.scalars(select(Paper.id).where(Paper.exam == pattern.exam, Paper.paper_number == kind, Paper.full_length)).all()) if full else 1
    paper = Paper(title=title[:200], exam=pattern.exam, pattern_id=pattern.id, paper_number=kind if full else None, full_length=full, parts=parts,
                  version=version, created_by=user.id)
    db.add(paper); db.flush()
    pos = 0
    for si, b in enumerate(buckets):
        rng.shuffle(b)
        for q in b:
            pos += 1; db.add(PaperQuestion(paper_id=paper.id, question_id=q.id, section=si, position=pos))
    db.flush()
    sug = sum(q.subject_origin == "suggested" for q in chosen)
    if sug: report["assumptions"].append(f"{sug} questions use a suggested subject that nobody has confirmed.")
    report["assumptions"].append("Difficulty isn't balanced, because the source files don't state it.")
    cnt = lambda f: dict(Counter(f(q) for q in chosen).most_common())
    report.update(
        reused_question_ids=sorted(q.id for q in chosen if q.id in ids),
        sections=[{"part": parts[pi]["name"], "name": s["name"], "required": s["questions"], "selected": len(buckets[i]), "minutes": s["minutes"]} for i, (pi, s) in enumerate(flat)],
        by_subject=cnt(lambda q: q.subject), by_source_type=cnt(lambda q: q.file.source_type), by_file=cnt(lambda q: q.file.name),
        by_session=cnt(lambda q: q.exam_session or "Not stated"), image_questions=sum(any(m.role == "stem" for m in q.media) for q in chosen),
        case_questions=sum(q.is_case for q in chosen), linked_to_source_percent=100)
    report["validation"] = validate(db, paper)
    paper.manifest = report
    return finish("created", paper)


def validate(db: Session, paper: Paper) -> list[dict]:
    rows = db.scalars(select(PaperQuestion).where(PaperQuestion.paper_id == paper.id).options(
        selectinload(PaperQuestion.question).selectinload(Question.options), selectinload(PaperQuestion.question).selectinload(Question.media),
        selectinload(PaperQuestion.question).selectinload(Question.file))).all()
    secs = [s["questions"] for p in paper.parts for s in p["sections"]]
    have = Counter(r.section for r in rows)
    bad = {r.question_id: w for r in rows if (w := problems(r.question, paper.pattern))}
    groups = Counter(r.question.dup_group for r in rows if r.question.dup_group)
    checks = [("Question count", len(rows) == sum(secs), f"{len(rows)} of {sum(secs)}"),
              ("Every section is full", all(have[i] == n for i, n in enumerate(secs)), ", ".join(f"{have[i]}/{n}" for i, n in enumerate(secs))),
              ("Every question is approved, answered and complete", not bad, f"{len(bad)} with problems" + (f": {list(bad.items())[:5]}" if bad else "")),
              ("No duplicates inside the paper", not [g for g, c in groups.items() if c > 1], f"{sum(c > 1 for c in groups.values())} likely duplicate pairs"),
              ("Every question links to its source page", all(r.question.file.drive_id and r.question.page_start for r in rows), "Drive file and page recorded"),
              ("Pattern checked against the official bulletin", paper.pattern.verified, paper.pattern.session)]
    return [{"check": a, "ok": bool(b), "detail": c} for a, b, c in checks]


def freeze(q: Question) -> dict:
    """What candidates see from now on, whatever happens to the record later."""
    return {"stem": q.stem, "options": [{"label": o.label, "text": o.text} for o in q.options], "answer": q.answer, "answer_origin": q.answer_origin,
            "explanation": q.explanation, "images": [m.sha for m in q.media if m.role == "stem"], "expl_images": [m.sha for m in q.media if m.role == "explanation"],
            "subject": q.subject, "topic": q.topic, "system": q.system, "difficulty": q.difficulty, "is_case": q.is_case,
            "source": {"file": q.file.name, "url": q.file.web_url, "page": q.page_start, "number": q.source_number, "type": q.file.source_type, "session": q.exam_session}}

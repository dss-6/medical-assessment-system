from app.extract.documents import PdfReader
from app.extract.parser import Item, Parser
from app.models import Question, SourceFile
from app.services import ingest
from sqlalchemy import select, func
from conftest import add_file, make_pdf


def parse(lines, **k):
    p = Parser([Item(1, l) for l in lines], **k); return p.run(), p


def test_book_style_question_is_copied_exactly():
    q, _ = parse(["Examination Paper July 2024", "Anatomy", "1. Which placeholder is", "listed first?", "(A) Alpha one", "(B) Beta", "(C) Gamma", "(D) Delta",
                  "Ans : (A) Alpha oneThis text explains it. See (Option B) too.", "2. Second?", "(A) w", "(B) x", "(C) y", "(D) z", "Ans : (D) z"])
    assert [x.stem for x in q] == ["Which placeholder is\nlisted first?", "Second?"]
    assert q[0].options == [("A", "Alpha one"), ("B", "Beta"), ("C", "Gamma"), ("D", "Delta")]
    assert (q[0].answer, q[0].subject, q[0].session, q[1].answer) == ("A", "Anatomy", "July 2024", "D")
    assert q[0].explanation.startswith("This text explains it")


def test_statement_lists_inside_a_question_are_not_new_questions():
    q, _ = parse(["1. First?", "A. a1", "B. b1", "C. c1", "D. d1", "Answer: B", "2. Which are true?", "1. one thing", "2. two thing", "3. three thing", "A. 1 and 2", "B. 2 and 3",
                  "C. 1 and 3", "D. All", "Answer: C"] + [x for n in range(3, 9) for x in (f"{n}. Item {n} text?", "A. a", "B. b", "C. c", "D. d", "Answer: A")])
    assert len(q) == 8 and "two thing" in q[1].stem and q[1].options[0][1] == "1 and 2"


def test_numeric_options_and_text_answer():
    q, _ = parse([x for n in range(1, 9) for x in (f"{n}) Item {n}?", "1. red", "2. green", "3. blue", "4. pink", "Explanation: blue")])
    assert len(q) == 8 and all(x.answer == "C" and x.answer_origin == "source_text" for x in q)


def test_missing_answer_and_missing_image_are_flagged_not_guessed():
    q, _ = parse(["Q1. Identify the structure marked in the image shown below?", "A. a", "B. b", "C. c", "D. d"])
    assert q[0].answer is None and {"answer_missing", "image_not_found"} <= set(q[0].flags)
    assert ingest.status_for(q[0].flags) == "incomplete"


def test_separate_answer_section_is_attached():
    ls = ["Examination Paper 2025"] + [x for n in range(1, 8) for x in (f"{n}. Item {n}?", "(A) a", "(B) b", "(C) c", "(D) d")]
    ls += ["Examination Paper 2025 Solutions"] + [f"{n}. (B) b" for n in range(1, 8)]
    q, _ = parse(ls); assert len(q) == 7


def test_notes_create_no_questions(db, tmp_path, boss):
    make_pdf(tmp_path / "n.pdf", ["Notes on placeholders", "1. First fact about things.", "2. Second fact.", "A. Causes", "B. Features", "The system generates heat."] * 6)
    f = add_file(db, tmp_path / "n.pdf", "notes.pdf")
    assert db.scalar(select(func.count(Question.id)).where(Question.file_id == f.id)) == 0


def test_picture_goes_with_its_question(db, tmp_path, boss):
    ls = ["Examination Paper January 2025"] + [x for n in range(1, 9) for x in (f"{n}. Look at the picture given below {n}?", "(A) a", "(B) b", "(C) c", "(D) d", "Ans : (A)")]
    make_pdf(tmp_path / "p.pdf", ls, {1 + 6 * 2: True})
    f = add_file(db, tmp_path / "p.pdf", "pics.pdf")
    qs = db.scalars(select(Question).where(Question.file_id == f.id).order_by(Question.source_number)).all()
    assert [len(q.media) for q in qs] == [0, 0, 1, 0, 0, 0, 0, 0] and qs[2].status == "pending" and qs[0].status == "incomplete"


def test_reextract_keeps_reviewed_records(db, tmp_path, stocked):
    boss, f = stocked
    f = db.get(SourceFile, f.id); ids = db.scalars(select(Question.id).order_by(Question.id)).all()
    assert boss.post("/api/admin/questions/bulk", json={"action": "approve", "ids": ids[:5]}).json()["changed"] == 5
    db.expire_all(); ingest.extract_path(db, f, str(tmp_path / "a.pdf"))
    assert db.scalars(select(Question.id).order_by(Question.id)).all() == ids
    assert db.scalar(select(func.count(Question.id)).where(Question.status == "approved")) == 5


def test_password_protected_pdf_is_reported(tmp_path):
    import pymupdf, pytest
    from app.extract.documents import Unreadable
    d = pymupdf.open(); d.new_page(); d.save(tmp_path / "x.pdf", encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="a", owner_pw="b")
    with pytest.raises(Unreadable, match="password"): PdfReader(tmp_path / "x.pdf")

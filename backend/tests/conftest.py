import os
os.environ.update(DATABASE_URL=os.environ.get("TEST_DATABASE_URL", "postgresql://postgres@localhost:5433/test"), SETUP_CODE="setup-code-for-tests",
                  COOKIE_SECURE="false", WORKER_ENABLED="false", ENABLE_OCR="false")
import pymupdf
import pytest
from fastapi.testclient import TestClient
from app import security
from app.db import Base, SessionLocal, engine
from app.main import app
from app.models import DriveRoot, SourceFile
from app.services import ingest
from app.services.patterns import FMGE_BLUEPRINT

H = {"x-app": "medexam"}


@pytest.fixture(autouse=True)
def clean():
    Base.metadata.drop_all(engine); Base.metadata.create_all(engine); security._hits.clear()
    yield


@pytest.fixture
def db():
    with SessionLocal() as s: yield s


def client():
    return TestClient(app, headers=H)


@pytest.fixture
def boss():
    with client() as c:
        assert c.post("/api/auth/setup", json={"code": "setup-code-for-tests", "name": "Owner", "email": "owner@example.com", "password": "correct-horse-9"}).status_code == 200
        yield c


def make_pdf(path, lines, images=None):
    """Plain PDF, one text line per entry; images = {line index: True} draws a coloured picture after that line."""
    d = pymupdf.open(); p = d.new_page(); y = 60
    for i, l in enumerate(lines):
        if y > 760: p = d.new_page(); y = 60
        p.insert_text((50, y), l, fontsize=9); y += 12
        if images and i in images:
            if y > 620: p = d.new_page(); y = 60
            pm = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 200, 120), 0); pm.set_rect(pm.irect, (40 + i % 200, 120, 160))
            p.insert_image(pymupdf.Rect(60, y, 260, y + 110), pixmap=pm); y += 122
    d.save(path); d.close()


WORDS = "amber birch cedar delta ember fjord grove hazel inlet jetty knoll lotus maple nylon ocean pearl quartz raven slate tulip umber vivid willow xenon yield zephyr".split()


def unique(n):
    return " ".join(WORDS[(n // 26 ** k + 7 * k) % 26] + str(n * (k + 3) % 97) for k in range(6))


def bank_lines(per_subject, start=0):
    """Invented, non-medical placeholder questions: enough to exercise the software only."""
    out, n = ["Examination Paper January 2025"], 0
    for s, k in per_subject.items():
        out.append(s)
        for _ in range(k):
            n += 1; u = unique(n + start)
            out += [f"{n}. Placeholder item {u} belongs to which group?", f"(A) {u} first", f"(B) {u} second", f"(C) {u} third", f"(D) {u} fourth", f"Ans : ({'ABCD'[n % 4]})"]
    return out


def add_file(db, path, name="FMGE Yearwise Exam Papers.pdf", rights=True):
    root = db.query(DriveRoot).first()
    if not root: root = DriveRoot(folder_id="folder-for-tests", name="KB"); db.add(root); db.flush()
    f = SourceFile(root_id=root.id, drive_id="drv-" + name, name=name, path="/", mime="application/pdf", size=1, version_hash="v1", role="question_source", exam_hint="FMGE",
                   source_type="reconstructed", rights_confirmed=rights, web_url="https://drive.google.com/file/d/x/view")
    db.add(f); db.commit()
    ingest.extract_path(db, f, str(path)); return f


@pytest.fixture
def stocked(db, tmp_path, boss):
    make_pdf(tmp_path / "a.pdf", bank_lines({k: v + 1 for k, v in FMGE_BLUEPRINT.items()}))
    f = add_file(db, tmp_path / "a.pdf")
    return boss, f

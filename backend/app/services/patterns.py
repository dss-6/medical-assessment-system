from sqlalchemy import select
from ..models import ExamPattern

BULLETIN = "https://nbe.edu.in/IB/FMGE%20october%202026%20information%20bulletin%20v2.2.pdf"
FMGE_BLUEPRINT = {
    "Anatomy": 17, "Physiology": 17, "Biochemistry": 17, "Pathology": 13, "Microbiology": 13, "Pharmacology": 13, "Forensic Medicine": 10,
    "Medicine": 33, "Psychiatry": 5, "Dermatology": 5, "Radiotherapy": 5, "Surgery": 32, "Anaesthesiology": 5, "Orthopaedics": 5,
    "Radiodiagnosis": 5, "Paediatrics": 15, "Ophthalmology": 15, "ENT": 15, "Obstetrics & Gynaecology": 30, "Community Medicine": 30,
}


def seed(db):
    if db.scalar(select(ExamPattern.id).limit(1)): return
    sec = lambda p: [{"name": f"Section {x}", "questions": 50, "minutes": 50} for x in "ABC"]
    db.add(ExamPattern(
        exam="FMGE", session="October 2026", version=1, option_count=4, mark_correct=1, mark_wrong=0, pass_marks=150, verified=True,
        parts=[{"name": "Part I", "break_after": 150, "sections": sec(1)}, {"name": "Part II", "break_after": 0, "sections": sec(2)}],
        blueprint=FMGE_BLUEPRINT, reference_url=BULLETIN,
        notes="From the NBEMS FMGE October 2026 information bulletin v2.2: 300 questions with 4 options, two parts of 150, no negative marking, "
              "pass mark 150. Each part is split into time-bound sections; the next section opens only when time runs out, and a closed section "
              "can't be reopened. Three sections of 50 questions and 50 minutes is the bulletin's own example, and it says the split may vary. "
              "Subject marks are from its section 12. The bulletin doesn't say which subjects fall in which part, so subjects are spread evenly."))
    db.commit()

"""Canonical subjects and the spellings that appear in file names, folders and headings."""
import re

SUBJECTS = {
    "Anatomy": ["anatomy", "anat"],
    "Physiology": ["physiology", "physio"],
    "Biochemistry": ["biochemistry", "biochem", "biochemsitry"],
    "Pathology": ["pathology", "patho"],
    "Microbiology": ["microbiology", "micro"],
    "Pharmacology": ["pharmacology", "pharma", "pharmac"],
    "Forensic Medicine": ["forensic medicine", "forensic medicine and toxicology", "forensic", "fmt", "fmt toxicology"],
    "Medicine": ["medicine", "general medicine", "internal medicine", "med", "nephrology", "neurology", "pulmonology", "cardiology"],
    "Psychiatry": ["psychiatry"],
    "Dermatology": ["dermatology", "derma", "skin", "dermatology and std", "dermatology and venereology"],
    "Radiotherapy": ["radiotherapy"],
    "Surgery": ["surgery", "general surgery", "sx"],
    "Anaesthesiology": ["anaesthesiology", "anesthesiology", "anesthesia", "anaesthesia"],
    "Orthopaedics": ["orthopaedics", "orthopedics", "ortho"],
    "Radiodiagnosis": ["radiodiagnosis", "radiology"],
    "Paediatrics": ["paediatrics", "pediatrics", "pedia", "pediatric", "paediatric"],
    "Ophthalmology": ["ophthalmology", "ophthal", "eye"],
    "ENT": ["ent", "otorhinolaryngology"],
    "Obstetrics & Gynaecology": ["obstetrics and gynaecology", "obstetrics and gynecology", "obstetrics gynaecology", "gynaecology and obstetrics",
                                 "gynecology and obstetrics", "obg", "obgyn", "obs and gynae", "obs and gyne", "obs gyne", "obs gynae", "obstetrics", "gynaecology", "gynecology", "ob gyn"],
    "Community Medicine": ["community medicine", "preventive and social medicine", "psm", "spm", "psm community medicine", "social and preventive medicine"],
}
_LOOK = {a: s for s, al in SUBJECTS.items() for a in al + [s.lower()]}


def _norm(t: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z ]", " ", t.lower().replace("&", " and "))).strip()


def heading_subject(line: str):
    """Subject when the whole line is just a subject name."""
    n = _norm(line)
    return _LOOK.get(n) if 2 < len(n) < 45 else None


def subject_in(text: str):
    """Subject named somewhere in a file or folder name (longest alias wins)."""
    n = f" {_norm(text)} "
    hits = [(len(a), s) for a, s in _LOOK.items() if f" {a} " in n]
    return max(hits)[1] if hits else None


def exam_in(text: str):
    t = text.lower()
    if "fmge" in t or "mci" in t.split():
        return "FMGE"
    if re.search(r"ini[\s-]?cet|inicet|\bini\b", t):
        return "INI-CET"
    if re.search(r"neet", t):
        return "NEET PG"
    return None


_MON = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"


def session_in(text: str):
    """('December 2021', 2021) from a heading or file name."""
    m = re.search(_MON + r"[\s,\-']*(20\d\d)", text, re.I)
    if m:
        full = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
        mon = next(f for f in full if f.lower().startswith(m.group(1).lower()[:3]))
        return f"{mon} {m.group(2)}", int(m.group(2))
    m = re.search(r"(?<!\d)(20[12]\d)(?!\d)(?!\s*[-–]\s*(?:20)?\d\d)", text)
    return (m.group(1), int(m.group(1))) if m else (None, None)

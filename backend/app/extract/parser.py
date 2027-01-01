"""Turns ordered document lines into question records.

It only ever copies text that is on the page. Anything it cannot read with certainty becomes a flag for a
person to review; nothing is filled in.
"""
import hashlib
import re
from dataclasses import dataclass, field
from ..services.subjects import exam_in, heading_subject, session_in

LETTERS = "ABCDEFGH"


@dataclass
class Item:
    page: int
    text: str = ""
    image: str | None = None       # media sha when this item is a picture
    y: float = 0
    conf: float | None = None      # OCR confidence 0-100
    header: bool = False           # running header/footer: read for exam/session only


@dataclass
class Parsed:
    number: int | None
    page_start: int
    page_end: int
    stem: str
    options: list                  # [(source_label, text)]
    source_answer: str | None = None
    answer: str | None = None
    answer_origin: str = "missing"
    explanation: str | None = None
    stem_images: list = field(default_factory=list)
    expl_images: list = field(default_factory=list)
    flags: list = field(default_factory=list)
    exam: str | None = None
    session: str | None = None
    year: int | None = None
    subject: str | None = None
    needs_image: bool = False
    is_case: bool = False
    confidence: int = 0
    fingerprint: str = ""


STYLES = {
    "Qn": re.compile(r"^\W{0,3}Q(?:uestion|ues)?\s*(?:No\.?)?\s*[.\-:]?\s*(\d{1,3})\s*[).:\-]?\s*(.*)$", re.I),
    "Q": re.compile(r"^Q\s*[.:]()\s*(\S.*)$"),
    "n)": re.compile(r"^(\d{1,3})\s*\)\s*(.*)$"),
    "n.": re.compile(r"^(\d{1,3})\s*\.(?!\d)\s*(.*)$"),
}
ANSWER = re.compile(r"^\W{0,3}(?:correct\s+)?(?:ans(?:wer)?)(?:\s*key)?(?:\s+is)?\s*(?:[:.\-–]|(?=\())\s*[:\-–]?\s*(.*)$", re.I)
EXPLAIN = re.compile(r"^\W{0,3}(?:explanation|solution|rationale)\s*[:.\-–]\s*(.*)$", re.I)
JUNK = re.compile(r"^(?:nodia|medink|downloaded from\b.*|click here to\b.*|www\.\S+|page\s*\d+|\d{1,4}|qid\s*[:\-]?\s*\d+|total questions\s*:?\s*\d+)$", re.I)
RESET = re.compile(r"question|paper|test|exam|recall|section|part|pyq|day\b|answers?", re.I)
IMAGE_CUE = re.compile(
    r"\b(?:image|picture|photograph|figure|diagram|photo)s?\b|(?:shown|given|depicted|marked|labell?ed|seen)\s+(?:in the\s+\w+\s+)?(?:below|here|above)"
    r"|\b(?:marked|labell?ed)\s+(?:structure|as|area|part|point|muscle|'|\")|\bas shown\b|\bshown in the\b|\bidentify the\b.*\b(?:instrument|structure|marked)\b", re.I)
CASE_CUE = re.compile(r"\b\d{1,3}\s*[- ]?\s*(?:year|yr|month|week|day)s?\b.{0,25}?\b(?:old|male|female|man|woman|boy|girl|child|patient|infant|neonate)\b|\bpresents?\b|\bbrought to\b", re.I)


def opt_marker(style: str, label: str) -> re.Pattern:
    if style == "num":
        return re.compile(rf"(?:^|(?<=\s))\(?{label}\s*[.)](?!\d)\s*")
    return re.compile(rf"(?:^|(?<=\s))(?:\({label}\)|{label}\s*[.)])\s*", re.I if style == "alpha_ci" else 0)


def norm(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", t.lower()).strip()


SOLUTION = re.compile(r"^\(?([A-Da-d])\)(?:\s|$|[.:])")


def detect_styles(lines: list[str]) -> list[str]:
    """Numbering styles used by the file, most specific first. Some files mix two."""
    hits = {k: [m for m in (rx.match(t) for t in lines) if m] for k, rx in STYLES.items()}
    # Numbers above 5 cannot be option or list markers, so they show which style numbers the questions.
    big = {k: len({int(m.group(1)) for m in hits[k] if int(m.group(1)) > 5}) for k in ("Qn", "n)", "n.")}
    out = []
    if len(hits["Qn"]) >= 3 or (hits["Qn"] and not big["n)"] and not big["n."]): out.append("Qn")
    if len(hits["Q"]) >= 2: out.append("Q")
    if big["n)"] >= 2 or (big["n)"] and not out): out.append("n)")
    if big["n."] >= 2 and big["n."] > 2 * sum(big[k] for k in ("Qn", "n)")) and len(hits["Q"]) < len(hits["n."]): out.append("n.")
    if not out:
        for k in ("n)", "n."):
            if any(int(m.group(1)) == 1 for m in hits[k]): return [k]
    return out


def find_options(text: str, styles=("alpha", "alpha_ci", "num")):
    """Last complete run of option markers A..D (or 1..4). Returns (start, [(label, text)])."""
    best = None
    for style in styles:
        labels = "1234" if style == "num" else LETTERS[:4]
        firsts = [m for m in opt_marker(style, labels[0]).finditer(text)]
        for first in reversed(firsts):
            marks, pos = [first], first.end()
            for lab in labels[1:] + ("5" if style == "num" else "E"):
                m = opt_marker(style, lab).search(text, pos)
                if not m:
                    break
                if lab in "5E" and "\n" not in text[pos - 1:m.start() + 1]:
                    break
                marks.append(m); pos = m.end()
            if len(marks) >= 4:
                labs = (labels + ("5" if style == "num" else "E"))[:len(marks)]
                opts = [(labs[i], " ".join(text[marks[i].end():(marks[i + 1].start() if i + 1 < len(marks) else len(text))].split()))
                        for i in range(len(marks))]
                return first.start(), opts
            if best is None or len(marks) > len(best[1]):
                best = (first.start(), [(labels[i], " ".join(text[marks[i].end():(marks[i + 1].start() if i + 1 < len(marks) else len(text))].split()))
                                        for i in range(len(marks))])
    return best if best and len(best[1]) >= 2 else (None, [])


def fingerprint(stem: str, options) -> str:
    return hashlib.sha256((norm(stem) + "|" + "|".join(sorted(norm(o) for _, o in options))).encode()).hexdigest()


class Parser:
    def __init__(self, items: list[Item], exam=None, session=None, year=None, subject=None):
        self.items = items
        self.exam, self.session, self.year, self.subject = exam, session, year, subject
        self.issues: list[tuple[int | None, str, str]] = []

    def run(self) -> list[Parsed]:
        lines = [i.text for i in self.items if not i.image and not i.header]
        styles = detect_styles(lines)
        if not styles:
            return []
        style = None
        blocks, cur, last, recent, answered = [], None, 0, [], True
        subj_from_heading = None
        for idx, it in enumerate(self.items):
            t = it.text.strip()
            if it.image:
                if cur: cur["items"].append(it)
                continue
            if not t:
                continue
            ses, yr = session_in(t) if len(t) < 110 else (None, None)
            heading_like = len(t) < 110 and RESET.search(t) and not t.endswith("?")
            if it.header or (heading_like and ses and not self._match(styles, t)[1] and (answered or not cur)):
                if ses and (RESET.search(t) or it.header):
                    changed = ses != self.session
                    self.session, self.year = ses, yr
                    self.exam = exam_in(t) or self.exam
                    if changed: subj_from_heading = None
                    if heading_like and not it.header:
                        recent.append(t); subj = None
                        for piece in re.split(r"[-–:|]", t):
                            subj = subj or heading_subject(re.sub(_SES, "", piece))
                        if subj: subj_from_heading = subj
                continue
            if JUNK.match(t):
                continue
            hs = heading_subject(t) if (answered or not cur) else None
            if hs:
                subj_from_heading = hs; recent.append(t)
                continue
            st, m = self._match(styles, t)
            if m and self._is_start(st, m, idx, STYLES[st], last if st == style else 0, recent, cur, answered):
                if st != style: last, style = 0, st
                num = int(m.group(1)) if m.group(1) else None
                if num and last and num > last + 1 and not (num == 1):
                    self.issues.append((it.page, "missing_numbers", f"Question numbers {last + 1}–{num - 1} were not found before question {num}."))
                if cur: blocks.append(cur)
                cur = {"num": num, "items": [Item(it.page, m.group(2).strip(), y=it.y, conf=it.conf)], "exam": self.exam,
                       "session": self.session, "year": self.year, "subject": subj_from_heading or self.subject,
                       "subject_src": bool(subj_from_heading)}
                last, answered, recent = num or last, False, []
                continue
            if heading_like: recent.append(t)
            if ANSWER.match(t) or EXPLAIN.match(t): answered = True
            if cur: cur["items"].append(it)
        if cur: blocks.append(cur)
        out = []
        for b in blocks:
            first = b["items"][0].text
            if b["num"] and SOLUTION.match(first):
                self._solution(b, out)
            elif (p := self._build(b)):
                if len(p.options) < 3 and not p.source_answer:
                    self.issues.append((p.page_start, "not_a_question", f"Item {p.number or ''} looks like notes or an incomplete question, so it was not added: “{p.stem[:90]}”"))
                else: out.append(p)
        for p in out: self._score(p)
        return out

    def _solution(self, b, out):
        """An answers-section entry: attach it to the question with the same number, never make a question of it."""
        q = next((p for p in reversed(out) if p.number == b["num"] and (p.year == b["year"] or not b["year"])), None)
        text = "\n".join(i.text.strip() for i in b["items"] if not i.image)
        if not q:
            self.issues.append((b["items"][0].page, "unmatched_answer", f"Answer {b['num']} has no matching question in this file."))
            return
        lab = SOLUTION.match(text).group(1).upper()
        if not q.answer and LETTERS.index(lab) < len(q.options):
            extra = []
            q.flags = [f for f in q.flags if f != "answer_missing"]
            self._answer(q, text, extra)
            q.explanation = q.explanation or "\n".join(extra) or None
        elif q.answer and q.answer != lab and "answer_conflict_in_source" not in q.flags:
            q.flags.append("answer_conflict_in_source")
        q.expl_images += [i.image for i in b["items"] if i.image]

    @staticmethod
    def _match(styles, t):
        for k in styles:
            m = STYLES[k].match(t)
            if m: return k, m
        return None, None

    def _is_start(self, style, m, idx, rx, last, recent, cur, answered):
        if style in ("Q", "Qn") and not m.group(1):
            return True
        n = int(m.group(1))
        if n == 0:
            return False
        if n == 1 and last != 0:
            if not (answered or recent): return False
            if not recent: return False
        elif last and not (last < n <= last + 6):
            return False
        if SOLUTION.match(m.group(2)):      # "12. (B) ..." in an answers section
            return answered or not cur
        if cur and not answered and n > 1 and style in ("n.", "n)"):
            # Still inside a question whose own numbered statements (1, 2, ...) lead up to this number.
            body = [i.text.strip() for i in cur["items"][1:] if not i.image]
            listed = {int(x.group(1)) for x in (STYLES[style].match(t) for t in body) if x}
            if n - 1 in listed and 1 in listed and not any(re.match(r"^\(?[Aa]\s*[.)]", t) for t in body): return False
        # A real question is followed by an option A before the next number in sequence.
        opt_a = re.compile(r"(?:^|\s)(?:\(?[Aa]\)|[Aa]\s*[.])\s*\S|^\(?1\s*[.)]\s" if style == "n)" or style == "Qn" else r"(?:^|\s)(?:\(?[Aa]\)|[Aa]\s*[.])\s*\S")
        inner = set()
        for it in self.items[idx:idx + 45]:
            if it.image or it.header: continue
            t = it.text.strip()
            if it is not self.items[idx]:
                mm = rx.match(t)
                if mm and mm.group(1):
                    k = int(mm.group(1))
                    if k == n + 1 and not (n > 1 and set(range(1, n + 1)) <= inner): return False
                    inner.add(k)
                if ANSWER.match(t): return False
            body = m.group(2) if it is self.items[idx] else t
            if opt_a.search(body): return True
        return False

    def _build(self, b) -> Parsed | None:
        q_lines, q_imgs, e_lines, e_imgs = [], [], [], []
        ans_raw, mode, confs = None, "q", []
        for it in b["items"]:
            if it.image:
                (q_imgs if mode == "q" else e_imgs).append(it.image); continue
            if it.conf is not None: confs.append(it.conf)
            t = it.text.strip()
            a, e = ANSWER.match(t), EXPLAIN.match(t)
            if a and ans_raw is None:
                ans_raw, mode = a.group(1).strip(), "a"
            elif e and mode != "e":
                mode = "e"
                if e.group(1): e_lines.append(e.group(1))
            elif mode == "q":
                q_lines.append(t)
            else:
                e_lines.append(t)
        text = "\n".join(q_lines)
        start, opts = find_options(text)
        if not opts:
            if not text.strip(): return None
            stem = text
        else:
            stem = text[:start]
        stem = re.sub(r"[ \t]+", " ", stem).strip()
        p = Parsed(b["num"], b["items"][0].page, b["items"][-1].page, stem, opts, exam=b["exam"], session=b["session"],
                   year=b["year"], subject=b["subject"])
        flags = p.flags
        if len(stem) < 12: flags.append("short_or_missing_stem")
        if len(opts) < 4: flags.append("missing_options")
        if len(opts) > 4: flags.append("more_than_four_options")
        if any(not t for _, t in opts): flags.append("empty_option")
        if len({norm(t) or t for _, t in opts}) < len(opts): flags.append("repeated_option")
        if any(len(t) > 320 for _, t in opts): flags.append("option_too_long")
        self._answer(p, ans_raw, e_lines)
        p.explanation = "\n".join(e_lines).strip() or None
        p.stem_images, p.expl_images = list(dict.fromkeys(q_imgs)), list(dict.fromkeys(e_imgs))
        p.needs_image = bool(p.stem_images) or bool(IMAGE_CUE.search(stem))
        if p.needs_image and not p.stem_images: flags.append("image_not_found")
        if re.search(r"\bmatch\b.{0,40}\bfollowing\b|column\s+(?:a|i)\b|\blist[\s-]i\b", stem, re.I): flags.append("check_table_layout")
        p.is_case = bool(CASE_CUE.search(stem)) and len(stem) > 90
        if confs and sum(confs) / len(confs) < 90: flags.append("ocr_low_confidence")
        elif confs: flags.append("ocr_text")
        if re.search(r"[\ufffd\ue000-\uf8ff]|\(cid:", stem + " ".join(t for _, t in opts)): flags.append("unreadable_characters")
        p.fingerprint = fingerprint(stem, opts)
        return p

    @staticmethod
    def _score(p):
        f = p.flags
        p.confidence = max(0, 100 - 22 * len([x for x in f if x != "answer_missing"]) - (12 if "answer_missing" in f else 0))

    def _answer(self, p: Parsed, raw, e_lines):
        opts = p.options
        if raw is not None:
            p.source_answer = raw[:300]
            m = re.match(r"^\(?([A-Ea-e1-5])\)?(?:\s*[.):\-–]\s*|\s+|$)(.*)$", raw, re.S) or re.match(r"^\(([A-Ea-e1-5])\)(.*)$", raw, re.S)
            if m:
                lab = m.group(1).upper()
                idx = int(lab) - 1 if lab.isdigit() else LETTERS.index(lab)
                rest = m.group(2).strip()
                if idx < len(opts):
                    p.answer, p.answer_origin = LETTERS[idx], "source"
                    want, got = norm(opts[idx][1]), norm(rest)
                    if got and want:
                        if got.startswith(want) or want.startswith(got):
                            rest = self._strip(rest, opts[idx][1])
                        elif any(got.startswith(norm(o)) for _, o in opts if norm(o)):
                            p.flags.append("answer_letter_text_mismatch")
                    if rest: e_lines.insert(0, rest)
                    return
            if self._by_text(p, raw): return
            e_lines.insert(0, raw)
        elif e_lines and self._by_text(p, e_lines[0]):
            p.source_answer = e_lines[0][:300]
            return
        p.flags.append("answer_missing")

    @staticmethod
    def _by_text(p, raw):
        n = norm(raw)
        hits = [i for i, (_, t) in enumerate(p.options) if norm(t) and (norm(t) == n or (len(norm(t)) > 25 and norm(t).startswith(n) and len(n) > 25))]
        if len(hits) == 1:
            p.answer, p.answer_origin = LETTERS[hits[0]], "source_text"
            return True
        return False

    @staticmethod
    def _strip(rest, opt):
        """Remove the repeated option text from the front of the explanation."""
        i = j = 0
        a = re.sub(r"\s+", "", opt)
        while i < len(rest) and j < len(a):
            if rest[i].isspace(): i += 1; continue
            if rest[i].lower() != a[j].lower(): break
            i += 1; j += 1
        return rest[i:].strip(" .-–:") if j >= len(a) - 1 else rest


_SES = re.compile(r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*[\s,\-']*20\d\d|20\d\d", re.I)

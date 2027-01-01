"""Reads files into ordered lines and pictures, page by page."""
import csv
import hashlib
import io
import re
import shutil
import subprocess
from collections import Counter, defaultdict
import pymupdf
from .parser import Item

pymupdf.TOOLS.mupdf_display_errors(False)


class Unreadable(Exception):
    pass


def jpeg(doc, xref=None, page=None, rect=None):
    """Small JPEG of a picture as it appears on the page (keeps rotation, masks and any labels drawn over it)."""
    w = rect.width or 1
    zoom = min(3.0, max(1.0, 900 / w)) if w < 900 else 1
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=rect, colorspace=pymupdf.csRGB)
    return pix.tobytes("jpeg", jpg_quality=72), pix.width, pix.height


def order_lines(lines, width):
    """Reading order for one- or two-column pages. Each line: (x0, y0, x1, y1, payload)."""
    mid = width / 2
    left = [l for l in lines if l[2] <= mid + 12]
    right = [l for l in lines if l[0] >= mid - 12]
    span = [l for l in lines if l not in left and l not in right]
    two = len(left) >= 8 and len(right) >= 8 and len(span) <= 0.25 * len(lines)
    if not two:
        return sorted(lines, key=lambda l: (round(l[1] / 3), l[0]))
    out, top = [], float("-inf")
    for s in sorted(span, key=lambda l: l[1]) + [None]:
        y = s[1] if s else float("inf")
        for col in (left, right):
            out += sorted((l for l in col if top <= l[1] < y), key=lambda l: (round(l[1] / 3), l[0]))
        if s: out.append(s)
        top = y
    return out


def ocr_page(page) -> list:
    pix = page.get_pixmap(dpi=200, colorspace=pymupdf.csGRAY)
    try:
        r = subprocess.run(["tesseract", "-", "-", "--psm", "3", "tsv"], input=pix.tobytes("png"), capture_output=True, timeout=240)
    except subprocess.TimeoutExpired:
        raise Unreadable("Text recognition took too long on this page.")
    if r.returncode:
        raise Unreadable("Text recognition failed: " + r.stderr.decode(errors="ignore")[:200])
    k, rows = 72 / 200, defaultdict(list)
    for w in csv.DictReader(io.StringIO(r.stdout.decode(errors="ignore")), delimiter="\t", quoting=csv.QUOTE_NONE):
        if w.get("text", "").strip() and float(w["conf"]) >= 0:
            rows[(w["block_num"], w["par_num"], w["line_num"])].append(w)
    out = []
    for ws in rows.values():
        x0, y0 = min(int(w["left"]) for w in ws) * k, min(int(w["top"]) for w in ws) * k
        x1 = max(int(w["left"]) + int(w["width"]) for w in ws) * k
        y1 = max(int(w["top"]) + int(w["height"]) for w in ws) * k
        conf = sum(float(w["conf"]) for w in ws) / len(ws)
        out.append((x0, y0, x1, y1, (" ".join(w["text"] for w in ws), conf)))
    return out


class PdfReader:
    def __init__(self, path, ocr=True):
        try:
            self.doc = pymupdf.open(path)
        except Exception as e:
            raise Unreadable(f"The PDF could not be opened ({e}).")
        if self.doc.needs_pass:
            raise Unreadable("The PDF is password-protected.")
        self.ocr = ocr and shutil.which("tesseract") is not None
        self.pages = len(self.doc)
        self._scan()

    def _scan(self):
        """Find running headers/footers and pictures repeated on many pages (logos, watermarks)."""
        edge, pics = Counter(), Counter()
        sample = range(self.pages) if self.pages <= 120 else range(0, self.pages, max(1, self.pages // 120))
        n = 0
        for i in sample:
            n += 1
            page = self.doc[i]; h = page.rect.height
            for b in page.get_text("blocks"):
                if b[6] == 0 and (b[3] < h * 0.09 or b[1] > h * 0.92):
                    for l in b[4].splitlines():
                        if l.strip(): edge[re.sub(r"\d+", "#", l.strip().lower())] += 1
            for img in {x[0] for x in page.get_images()}: pics[img] += 1
        need = max(3, n * 0.12)
        self.edges = {t for t, c in edge.items() if c >= need}
        self.logos = {x for x, c in pics.items() if c >= max(4, n * 0.08)}

    def page(self, i):
        """Returns (items, media {sha: (bytes, w, h)}, issues [(kind, message)])."""
        page = self.doc[i]; W, H = page.rect.width, page.rect.height
        lines, issues, media = [], [], {}
        for b in page.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)["blocks"]:
            for l in b.get("lines", []):
                if abs(l["dir"][1]) > 0.2: continue       # diagonal watermarks
                t = "".join(s["text"] for s in l["spans"]).strip()
                if t: lines.append((*l["bbox"], (t, None)))
        lines = self._merge(lines)
        chars = sum(len(l[4][0]) for l in lines)
        if chars < 60:
            big = any((x["bbox"][2] - x["bbox"][0]) * (x["bbox"][3] - x["bbox"][1]) > 0.25 * W * H for x in page.get_image_info())
            if big and self.ocr:
                try:
                    lines = ocr_page(page)
                    issues.append(("ocr", "Scanned page read with text recognition; check its questions."))
                except Unreadable as e:
                    issues.append(("ocr_failed", str(e)))
            elif big:
                issues.append(("no_text", "Scanned page with no readable text; text recognition is off."))
        for info in page.get_image_info(xrefs=True):
            r = pymupdf.Rect(info["bbox"]) & page.rect
            if info.get("xref") in self.logos or r.width < 45 or r.height < 35: continue
            if r.width * r.height > 0.6 * W * H: continue
            if r.y1 < H * 0.07 or r.y0 > H * 0.94 or r.width / max(r.height, 1) > 12: continue
            data, w, h = jpeg(self.doc, page=page, rect=r)
            sha = hashlib.sha256(data).hexdigest()
            media[sha] = (data, w, h)
            lines.append((r.x0, r.y0, r.x1, r.y1, sha))
        items = []
        for l in order_lines(lines, W):
            if isinstance(l[4], str):
                items.append(Item(i + 1, image=l[4], y=l[1])); continue
            t, conf = l[4]
            edge = (l[3] < H * 0.1 or l[1] > H * 0.91) and re.sub(r"\d+", "#", t.lower()) in self.edges
            items.append(Item(i + 1, t, y=l[1], conf=conf, header=edge))
        pymupdf.TOOLS.store_shrink(100)      # keep memory flat on small servers
        return items, media, issues

    @staticmethod
    def _merge(lines):
        """Join fragments that sit on the same baseline next to each other."""
        out = []
        for l in sorted(lines, key=lambda l: (round(l[1] / 3), l[0])):
            if out:
                p = out[-1]
                if abs(p[1] - l[1]) < 3 and abs(p[3] - l[3]) < 4 and -2 <= l[0] - p[2] < 14:
                    gap = " " if l[0] - p[2] > 1 and not p[4][0].endswith(" ") else ""
                    out[-1] = (p[0], min(p[1], l[1]), l[2], max(p[3], l[3]), (p[4][0] + gap + l[4][0], None)); continue
            out.append(l)
        return out

    def close(self):
        self.doc.close()


class SimpleReader:
    """Word, PowerPoint, Excel and plain text. 'Page' means section 1, slide number or sheet number."""
    def __init__(self, path, kind):
        self.kind, self.content, self.media = kind, [], {}
        try:
            getattr(self, "_" + kind)(path)
        except Unreadable: raise
        except Exception as e:
            raise Unreadable(f"The file could not be read ({type(e).__name__}).")
        self.pages = max(1, len(self.content))

    def _add_img(self, page, blob, items):
        try:
            pix = pymupdf.Pixmap(blob)
            if pix.alpha or pix.colorspace is None or pix.colorspace.n != 3: pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.Pixmap(pix, 0) if pix.alpha else pix)
            data = pix.tobytes("jpeg", jpg_quality=75)
        except Exception:
            return
        if pix.width < 60 or pix.height < 50: return
        sha = hashlib.sha256(data).hexdigest()
        self.media.setdefault(page, {})[sha] = (data, pix.width, pix.height)
        items.append(Item(page, image=sha))

    def _docx(self, path):
        import docx
        d = docx.Document(path); items = []
        for el in d.iter_inner_content():
            if hasattr(el, "rows"):
                items += [Item(1, " | ".join(dict.fromkeys(c.text.strip() for c in r.cells))) for r in el.rows]
                continue
            items += [Item(1, t) for t in el.text.splitlines() if t.strip()]
            for blip in el._p.xpath(".//a:blip/@r:embed"):
                self._add_img(1, d.part.related_parts[blip].blob, items)
        self.content = [items]

    def _pptx(self, path):
        import pptx
        for n, s in enumerate(pptx.Presentation(path).slides, 1):
            items = []
            for sh in sorted(s.shapes, key=lambda x: (x.top or 0, x.left or 0)):
                if sh.has_text_frame: items += [Item(n, p.text) for p in sh.text_frame.paragraphs if p.text.strip()]
                elif getattr(sh, "has_table", False) and sh.has_table:
                    items += [Item(n, " | ".join(c.text for c in r.cells)) for r in sh.table.rows]
                elif sh.shape_type == 13: self._add_img(n, sh.image.blob, items)
            self.content.append(items)

    def _xlsx(self, path):
        import openpyxl
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        for n, ws in enumerate(wb.worksheets, 1):
            self.content.append([Item(n, str(c)) for r in ws.iter_rows(values_only=True) for c in r if c is not None])

    def _txt(self, path):
        with open(path, encoding="utf-8", errors="replace") as f:
            self.content = [[Item(1, l.strip()) for l in f if l.strip()]]

    def page(self, i):
        return (self.content[i] if self.content else []), self.media.get(i + 1, {}), []

    def close(self): pass


KINDS = {
    "application/pdf": "pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
    "application/vnd.google-apps.document": "docx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": "pptx",
    "application/vnd.google-apps.presentation": "pptx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
    "application/vnd.google-apps.spreadsheet": "xlsx",
    "text/plain": "txt", "text/csv": "txt", "text/markdown": "txt",
}


def open_document(path, mime, ocr=True):
    kind = KINDS.get(mime)
    if not kind:
        raise Unreadable(f"Unsupported file type: {mime}. Save it as PDF or DOCX and sync again.")
    return PdfReader(path, ocr) if kind == "pdf" else SimpleReader(path, kind)

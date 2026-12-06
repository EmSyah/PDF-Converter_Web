"""In-memory PDF editing sessions.

Documents are held only in RAM (never written to disk) with a short undo
history. Coordinates exchanged with the browser are in PDF points of the page
*as displayed* (i.e. after the page's /Rotate is applied); they are mapped to
unrotated page space here before drawing.
"""
from __future__ import annotations

import base64
import math
import secrets
import threading
import time

import pymupdf

from . import fonts
from .pdftools import PdfToolError, _hex_to_rgb, open_pdf, save

MAX_HISTORY = 25
SESSION_TTL_SECONDS = 6 * 3600

def _dir_to_rotate(direction) -> int:
    """Line writing direction (unrotated page space) -> insert_text rotate (0/90/180/270)."""
    dx, dy = direction
    angle = math.degrees(math.atan2(-dy, dx))
    return int(round(angle / 90.0)) * 90 % 360


def _int_to_hex(c: int) -> str:
    return f"#{c:06x}"


class EditSession:
    def __init__(self, data: bytes, name: str):
        self.id = secrets.token_urlsafe(16)
        self.name = name
        self.history: list[bytes] = [data]
        self.touched = time.time()
        self.lock = threading.Lock()

    @property
    def data(self) -> bytes:
        return self.history[-1]

    @property
    def version(self) -> int:
        return len(self.history)

    def push(self, data: bytes) -> None:
        self.history.append(data)
        if len(self.history) > MAX_HISTORY:
            # keep the original, drop the oldest intermediate state
            del self.history[1]
        self.touched = time.time()

    def undo(self) -> bool:
        if len(self.history) > 1:
            self.history.pop()
            return True
        return False

    def doc(self) -> pymupdf.Document:
        return pymupdf.open(stream=self.data, filetype="pdf")

    # ---------- reading ----------
    def describe(self) -> dict:
        with self.doc() as d:
            pages = [{"w": round(p.rect.width, 2), "h": round(p.rect.height, 2)} for p in d]
        return {
            "id": self.id,
            "name": self.name,
            "version": self.version,
            "can_undo": len(self.history) > 1,
            "pages": pages,
        }

    def render(self, page_no: int, scale: float) -> bytes:
        scale = max(0.1, min(scale, 4.0))
        with self.doc() as d:
            if not 0 <= page_no < d.page_count:
                raise PdfToolError("Page out of range.")
            pix = d[page_no].get_pixmap(matrix=pymupdf.Matrix(scale, scale), annots=True)
            return pix.tobytes("png")

    def text_lines(self, page_no: int) -> list[dict]:
        with self.doc() as d:
            page = d[page_no]
            rot = page.rotation_matrix
            lines = []
            raw = page.get_text("dict", flags=pymupdf.TEXT_PRESERVE_WHITESPACE)
            for block in raw["blocks"]:
                if block.get("type") != 0:
                    continue
                for line in block["lines"]:
                    spans = [s for s in line["spans"] if s["text"].strip()]
                    if not spans:
                        continue
                    text = "".join(s["text"] for s in line["spans"]).strip()
                    first = spans[0]
                    bbox = pymupdf.Rect(line["bbox"])
                    vis = bbox * rot
                    lines.append(
                        {
                            "rect": [round(v, 2) for v in vis],
                            "raw_rect": [round(v, 2) for v in bbox],
                            "origin": [round(v, 2) for v in first["origin"]],
                            "dir": [round(v, 4) for v in line["dir"]],
                            "text": text,
                            "size": round(first["size"], 2),
                            "color": _int_to_hex(first["color"]),
                            "font": fonts.match_pdf_font(first["font"]),
                            "bold": bool(first["flags"] & 16) or "bold" in first["font"].lower(),
                            "italic": bool(first["flags"] & 2) or "italic" in first["font"].lower(),
                        }
                    )
            return lines

    # ---------- writing ----------
    def _font(self, e: dict) -> dict:
        kwargs = fonts.resolve(e.get("font", "helv"), bool(e.get("bold")), bool(e.get("italic")))
        if fonts.is_embedded(kwargs):
            self._embedded_font_used = True
        return kwargs

    def _save(self, d: pymupdf.Document) -> bytes:
        """Save, shrinking any newly embedded system fonts down to the characters used."""
        if getattr(self, "_embedded_font_used", False):
            self._embedded_font_used = False
            try:
                d.subset_fonts()
            except Exception:  # noqa: BLE001 - subsetting is only an optimisation
                pass
        return save(d)

    def apply_edits(self, edits: list[dict]) -> None:
        if not edits:
            return
        with self.doc() as d:
            # 1) text replacements and true redactions: need apply_redactions per page
            by_page: dict[int, list[dict]] = {}
            for e in edits:
                by_page.setdefault(int(e["page"]), []).append(e)
            for page_no, items in by_page.items():
                if not 0 <= page_no < d.page_count:
                    raise PdfToolError("Edit refers to a page that does not exist.")
                page = d[page_no]
                redactions = [e for e in items if e["type"] in ("edittext", "redact")]
                for e in redactions:
                    if e["type"] == "edittext":
                        r = pymupdf.Rect(e["raw_rect"])
                        # shrink vertically so neighbouring lines are not touched
                        pad = r.height * 0.2
                        r = pymupdf.Rect(r.x0, r.y0 + pad, r.x1, r.y1 - pad)
                        page.add_redact_annot(r, fill=False)
                    else:
                        r = pymupdf.Rect(e["rect"]) * page.derotation_matrix
                        page.add_redact_annot(r, fill=(0, 0, 0))
                if redactions:
                    has_true_redact = any(e["type"] == "redact" for e in redactions)
                    page.apply_redactions(
                        # a real redaction must also wipe images/graphics beneath it
                        images=pymupdf.PDF_REDACT_IMAGE_PIXELS if has_true_redact else pymupdf.PDF_REDACT_IMAGE_NONE,
                        graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED
                        if has_true_redact
                        else pymupdf.PDF_REDACT_LINE_ART_NONE,
                    )
                for e in items:
                    self._draw(page, e)
            self.push(self._save(d))

    def _draw(self, page: pymupdf.Page, e: dict) -> None:
        kind = e["type"]
        derot = page.derotation_matrix
        if kind == "edittext":
            if not e.get("text", "").strip():
                return  # text deleted
            font = self._font(e)
            page.insert_text(
                pymupdf.Point(e["origin"]),
                e["text"],
                fontsize=float(e.get("size", 11)),
                **font,
                color=_hex_to_rgb(e.get("color")),
                rotate=_dir_to_rotate(e.get("dir", (1, 0))),
            )
        elif kind == "text":
            rect = pymupdf.Rect(e["rect"]) * derot
            size = float(e.get("size", 12))
            kwargs = dict(
                fontsize=size,
                **self._font(e),
                color=_hex_to_rgb(e.get("color")),
                rotate=page.rotation,
                align={"left": 0, "center": 1, "right": 2}.get(e.get("align", "left"), 0),
            )
            # Grow the box downward until the text fits, rather than silently dropping it.
            box = pymupdf.Rect(e["rect"])
            for _ in range(20):
                rc = page.insert_textbox(box * derot, e.get("text", ""), **kwargs)
                if rc >= 0:
                    break
                box.y1 += max(-rc, size) + 2
        elif kind == "whiteout":
            rect = pymupdf.Rect(e["rect"]) * derot
            c = _hex_to_rgb(e.get("color", "#ffffff"))
            page.draw_rect(rect, color=None, fill=c, overlay=True)
        elif kind == "rect":
            rect = pymupdf.Rect(e["rect"]) * derot
            fill = _hex_to_rgb(e["fill"]) if e.get("fill") else None
            page.draw_rect(
                rect, color=_hex_to_rgb(e.get("color")), fill=fill, width=float(e.get("width", 1.5))
            )
        elif kind == "highlight":
            rect = pymupdf.Rect(e["rect"]) * derot
            annot = page.add_highlight_annot(rect)
            annot.set_colors(stroke=_hex_to_rgb(e.get("color", "#ffff00")))
            annot.update()
        elif kind == "ink":
            pts = [pymupdf.Point(p) * derot for p in e.get("points", [])]
            if len(pts) >= 2:
                page.draw_polyline(
                    pts, color=_hex_to_rgb(e.get("color")), width=float(e.get("width", 2)),
                    lineCap=1, lineJoin=1,
                )
        elif kind == "image":
            data_url = e.get("data", "")
            raw = base64.b64decode(data_url.split(",", 1)[-1])
            rect = pymupdf.Rect(e["rect"]) * derot
            page.insert_image(rect, stream=raw, rotate=page.rotation, keep_proportion=False)
        elif kind == "redact":
            pass  # handled before drawing
        else:
            raise PdfToolError(f"Unknown edit type '{kind}'.")

    def page_op(self, op: str, page_no: int | None = None, target: int | None = None,
                order: list[int] | None = None) -> None:
        with self.doc() as d:
            n = d.page_count
            if op == "reorder":
                if sorted(order or []) != list(range(n)):
                    raise PdfToolError("Invalid page order.")
                d.select(order)
            else:
                if page_no is None or not 0 <= page_no < n:
                    raise PdfToolError("Page out of range.")
                page = d[page_no]
                if op == "rotate_cw":
                    page.set_rotation((page.rotation + 90) % 360)
                elif op == "rotate_ccw":
                    page.set_rotation((page.rotation - 90) % 360)
                elif op == "delete":
                    if n == 1:
                        raise PdfToolError("A PDF must keep at least one page.")
                    d.delete_page(page_no)
                elif op == "duplicate":
                    d.fullcopy_page(page_no, page_no + 1)
                elif op == "insert_blank":
                    r = page.rect
                    d.new_page(page_no + 1, width=r.width, height=r.height)
                else:
                    raise PdfToolError(f"Unknown page operation '{op}'.")
            self.push(save(d))

    def insert_pdf(self, data: bytes, after: int) -> None:
        with self.doc() as d, open_pdf(data) as other:
            d.insert_pdf(other, start_at=after + 1)
            self.push(save(d))

    def find_replace(self, find: str, replace: str, match_case: bool = False) -> int:
        if not find:
            raise PdfToolError("Enter the text to find.")
        count = 0
        with self.doc() as d:
            for page in d:
                hits = page.search_for(find)
                if not hits:
                    continue
                # search_for is case-insensitive; for match_case verify the actual text
                spans = [
                    dict(s, line_dir=l["dir"])
                    for b in page.get_text("dict")["blocks"]
                    if b.get("type") == 0
                    for l in b["lines"]
                    for s in l["spans"]
                ]
                todo = []
                for r in hits:
                    if match_case and page.get_textbox(r).strip() != find:
                        # textbox may include neighbouring glyphs; fall back to containment test
                        if find not in page.get_textbox(r + (-1, 0, 1, 0)):
                            continue
                    span = next(
                        (s for s in spans if pymupdf.Rect(s["bbox"]).intersects(r)), None
                    )
                    size = span["size"] if span else r.height * 0.8
                    color = _int_to_hex(span["color"]) if span else "#000000"
                    fam = fonts.match_pdf_font(span["font"]) if span else "helv"
                    bold = bool(span and (span["flags"] & 16 or "bold" in span["font"].lower()))
                    italic = bool(span and (span["flags"] & 2 or "italic" in span["font"].lower()))
                    origin_y = span["origin"][1] if span else r.y1 - r.height * 0.2
                    rot = _dir_to_rotate(span["line_dir"]) if span else 0
                    todo.append((r, size, color, fam, bold, italic, origin_y, rot))
                for r, *_ in todo:
                    page.add_redact_annot(r, fill=False)
                page.apply_redactions(
                    images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE
                )
                for r, size, color, fam, bold, italic, origin_y, rot in todo:
                    if replace:
                        page.insert_text(
                            pymupdf.Point(r.x0, origin_y),
                            replace,
                            fontsize=size,
                            **self._font({"font": fam, "bold": bold, "italic": italic}),
                            color=_hex_to_rgb(color),
                            rotate=rot,
                        )
                    count += 1
            if count:
                self.push(self._save(d))
        return count


class SessionStore:
    def __init__(self):
        self._sessions: dict[str, EditSession] = {}
        self._lock = threading.Lock()

    def create(self, data: bytes, name: str, password: str | None = None) -> EditSession:
        with open_pdf(data, password) as d:
            if d.is_encrypted:
                data = save(d, encryption=pymupdf.PDF_ENCRYPT_NONE)  # editing needs a decrypted copy
            else:
                data = save(d)
        s = EditSession(data, name)
        with self._lock:
            self._purge()
            self._sessions[s.id] = s
        return s

    def get(self, sid: str) -> EditSession:
        with self._lock:
            s = self._sessions.get(sid)
        if not s:
            raise KeyError(sid)
        s.touched = time.time()
        return s

    def close(self, sid: str) -> None:
        with self._lock:
            s = self._sessions.pop(sid, None)
        if s:
            s.history.clear()

    def close_all(self) -> None:
        with self._lock:
            for s in self._sessions.values():
                s.history.clear()
            self._sessions.clear()

    def _purge(self) -> None:
        now = time.time()
        for sid in [k for k, v in self._sessions.items() if now - v.touched > SESSION_TTL_SECONDS]:
            self._sessions.pop(sid).history.clear()

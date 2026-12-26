import base64
import io
import sys
import zipfile
from pathlib import Path

import pymupdf
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pdfstudio import convert, pdftools  # noqa: E402
from pdfstudio.editor import SessionStore  # noqa: E402
from pdfstudio.pdftools import PdfToolError  # noqa: E402


def make_pdf(pages=3, text="Hello World", rotation=0) -> bytes:
    d = pymupdf.open()
    for i in range(pages):
        p = d.new_page()
        p.insert_text((72, 100), f"{text} page {i + 1}", fontsize=14, fontname="helv")
        p.insert_text((72, 140), "Second line stays", fontsize=12, fontname="tiro")
        if rotation:
            p.set_rotation(rotation)
    return d.tobytes()


def page_text(data: bytes, n=0) -> str:
    with pymupdf.open(stream=data) as d:
        return d[n].get_text()


PNG = base64.b64encode(
    pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 4, 4), False).tobytes("png")
).decode()


# ------------------------------------------------------------------ tools
def test_parse_ranges():
    assert pdftools.parse_ranges("1-3, 5, 7-", 8) == [[0, 1, 2], [4], [6, 7]]
    assert pdftools.parse_ranges("", 2) == [[0], [1]]
    assert pdftools.parse_ranges("3-1", 3) == [[2, 1, 0]]
    with pytest.raises(PdfToolError):
        pdftools.parse_ranges("9", 3)
    with pytest.raises(PdfToolError):
        pdftools.parse_ranges("a-b", 3)


def test_merge_split_extract():
    merged = pdftools.merge([make_pdf(2), make_pdf(3)])
    assert pdftools.info(merged)["pages"] == 5
    with zipfile.ZipFile(io.BytesIO(pdftools.split(merged, "1-2,5"))) as z:
        assert z.namelist() == ["pages_1-2.pdf", "pages_5.pdf"]
    assert pdftools.info(pdftools.extract_pages(merged, "5,1"))["pages"] == 2
    with pytest.raises(PdfToolError):
        pdftools.merge([make_pdf(1)])


def test_protect_unlock():
    locked = pdftools.protect(make_pdf(1), "s3cret")
    with pytest.raises(PdfToolError):
        pdftools.open_pdf(locked)
    with pytest.raises(PdfToolError):
        pdftools.unlock(locked, "wrong")
    opened = pdftools.unlock(locked, "s3cret")
    assert not pymupdf.open(stream=opened).needs_pass
    assert "Hello World" in page_text(opened)


def test_watermark_numbers_rotate_compress():
    for rot in (0, 90):
        src = make_pdf(2, rotation=rot)
        assert "CONFIDENTIAL" in page_text(pdftools.watermark(src, "CONFIDENTIAL"))
        assert "2 / 2" in page_text(pdftools.page_numbers(src), 1)
    rotated = pdftools.rotate_all(make_pdf(1), 90)
    assert pymupdf.open(stream=rotated)[0].rotation == 90
    src = make_pdf(2)
    assert len(pdftools.compress(src)) <= len(src)


def test_images_roundtrip():
    z = pdftools.pdf_to_images(make_pdf(2), dpi=50)
    with zipfile.ZipFile(io.BytesIO(z)) as zf:
        imgs = [zf.read(n) for n in zf.namelist()]
    assert len(imgs) == 2
    assert pdftools.info(pdftools.images_to_pdf(imgs))["pages"] == 2
    assert pdftools.info(pdftools.images_to_pdf(imgs, "a4"))["pages"] == 2


def test_invalid_pdf():
    with pytest.raises(PdfToolError):
        pdftools.open_pdf(b"not a pdf")


# ------------------------------------------------------------------ conversions
def test_pdf_to_word():
    from docx import Document

    docx = convert.pdf_to_word(make_pdf(1))
    text = "\n".join(p.text for p in Document(io.BytesIO(docx)).paragraphs)
    assert "Hello World" in text


def test_simultaneous_conversions_do_not_mix():
    from concurrent.futures import ThreadPoolExecutor
    from docx import Document

    names = [f"Customer{i}" for i in range(4)]
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda n: convert.pdf_to_word(make_pdf(1, n)), names))
    for name, data in zip(names, results):
        text = "\n".join(p.text for p in Document(io.BytesIO(data)).paragraphs)
        assert name in text and not any(n in text for n in names if n != name)


@pytest.mark.skipif(not convert.find_libreoffice(), reason="LibreOffice not installed")
def test_word_to_pdf():
    from docx import Document

    buf = io.BytesIO()
    doc = Document()
    doc.add_paragraph("Converted locally")
    doc.save(buf)
    pdf = convert.word_to_pdf(buf.getvalue(), "x.docx")
    assert "Converted locally" in page_text(pdf)


def test_word_to_pdf_rejects_other_types():
    with pytest.raises(convert.ConversionError):
        convert.word_to_pdf(b"x", "evil.exe")


# ------------------------------------------------------------------ editor
@pytest.mark.parametrize("rotation", [0, 90])
def test_edit_existing_text(rotation):
    store = SessionStore()
    s = store.create(make_pdf(1, rotation=rotation), "a.pdf")
    line = next(l for l in s.text_lines(0) if l["text"].startswith("Hello"))
    s.apply_edits([dict(line, type="edittext", page=0, text="Goodbye Moon")])
    text = page_text(s.data)
    assert "Goodbye Moon" in text
    assert "Hello World" not in text
    assert "Second line stays" in text  # neighbouring line untouched
    # the new text sits where the old one was
    new = next(l for l in s.text_lines(0) if l["text"].startswith("Goodbye"))
    assert abs(new["rect"][0] - line["rect"][0]) < 2 and abs(new["rect"][1] - line["rect"][1]) < 4


@pytest.mark.parametrize("rotation", [0, 90])
def test_add_objects(rotation):
    store = SessionStore()
    s = store.create(make_pdf(1, rotation=rotation), "a.pdf")
    s.apply_edits(
        [
            {"type": "text", "page": 0, "rect": [100, 300, 300, 320], "text": "Added text", "size": 12},
            {"type": "whiteout", "page": 0, "rect": [10, 10, 50, 50]},
            {"type": "rect", "page": 0, "rect": [10, 60, 50, 90], "color": "#ff0000"},
            {"type": "highlight", "page": 0, "rect": [70, 85, 200, 105], "color": "#ffff00"},
            {"type": "ink", "page": 0, "points": [[10, 10], [40, 40], [80, 20]], "color": "#0000ff"},
            {"type": "image", "page": 0, "rect": [200, 400, 260, 460], "data": "data:image/png;base64," + PNG},
        ]
    )
    with pymupdf.open(stream=s.data) as d:
        page = d[0]
        assert "Added text" in page.get_text()
        added = page.search_for("Added text")[0] * page.rotation_matrix
        # added text appears where the user clicked, in displayed coordinates
        assert abs(added.x0 - 100) < 3 and 295 < added.y0 < 315
        assert len(page.get_images()) == 1
        assert any(a.type[1] == "Highlight" for a in page.annots())
        # the text box reads horizontally on screen
        line = next(l for l in s.text_lines(0) if l["text"] == "Added text")
        assert line["rect"][2] - line["rect"][0] > line["rect"][3] - line["rect"][1]


def test_long_text_box_grows():
    store = SessionStore()
    s = store.create(make_pdf(1), "a.pdf")
    long_text = "word " * 80
    s.apply_edits([{"type": "text", "page": 0, "rect": [72, 300, 200, 310], "text": long_text, "size": 11}])
    assert page_text(s.data).count("word") == 80


def test_redaction_removes_text():
    store = SessionStore()
    s = store.create(make_pdf(1), "a.pdf")
    r = pymupdf.open(stream=s.data)[0].search_for("Hello World")[0]
    s.apply_edits([{"type": "redact", "page": 0, "rect": list(r)}])
    assert "Hello World" not in page_text(s.data)


def test_find_replace_and_undo():
    store = SessionStore()
    s = store.create(make_pdf(2), "a.pdf")
    assert s.find_replace("World", "Earth") == 2
    assert "Hello Earth page 1" in page_text(s.data).replace("\n", " ") or "Earth" in page_text(s.data)
    assert "World" not in page_text(s.data, 1)
    assert s.find_replace("world", "X", match_case=True) == 0
    assert s.undo()
    assert "World" in page_text(s.data)


def test_page_ops():
    store = SessionStore()
    s = store.create(make_pdf(3), "a.pdf")
    s.page_op("delete", 1)
    assert len(s.describe()["pages"]) == 2
    s.page_op("duplicate", 0)
    s.page_op("insert_blank", 0)
    assert len(s.describe()["pages"]) == 4
    s.page_op("rotate_cw", 0)
    assert pymupdf.open(stream=s.data)[0].rotation == 90
    s.page_op("reorder", order=[3, 2, 1, 0])
    assert "page 3" in page_text(s.data, 0)
    with pytest.raises(PdfToolError):
        s.page_op("reorder", order=[0, 0, 1, 2])
    s.insert_pdf(make_pdf(2), after=-1)
    assert len(s.describe()["pages"]) == 6


def test_encrypted_open():
    store = SessionStore()
    locked = pdftools.protect(make_pdf(1), "pw")
    with pytest.raises(PdfToolError):
        store.create(locked, "x.pdf")
    s = store.create(locked, "x.pdf", "pw")
    assert "Hello" in page_text(s.data)


# ------------------------------------------------------------------ http
@pytest.fixture
def client():
    import app as appmod

    appmod.ALLOWED_HOSTS.clear()
    appmod.ALLOWED_HOSTS.add("localhost")
    appmod.app.config["TESTING"] = True
    return appmod.app.test_client()


def test_http_security(client):
    r = client.get("/", base_url="http://localhost")
    assert r.status_code == 200
    assert "default-src 'self'" in r.headers["Content-Security-Policy"]
    # DNS rebinding / foreign host is rejected
    assert client.get("/", base_url="http://evil.example").status_code == 403
    # non-local clients are rejected
    assert client.get("/", base_url="http://localhost", environ_base={"REMOTE_ADDR": "10.0.0.5"}).status_code == 403


def test_http_editor_flow(client):
    kw = dict(base_url="http://localhost")
    r = client.post("/api/editor/open", data={"file": (io.BytesIO(make_pdf(2)), "doc.pdf")}, **kw)
    doc = r.get_json()
    sid = doc["id"]
    assert len(doc["pages"]) == 2
    assert client.get(f"/api/editor/{sid}/page/0.png?scale=0.5", **kw).data[:4] == b"\x89PNG"
    lines = client.get(f"/api/editor/{sid}/page/0/text", **kw).get_json()["lines"]
    assert lines
    r = client.post(f"/api/editor/{sid}/apply", json={"edits": [{"type": "text", "page": 0, "rect": [50, 50, 200, 70], "text": "Hi"}]}, **kw)
    assert r.get_json()["can_undo"]
    r = client.get(f"/api/editor/{sid}/download", **kw)
    assert r.headers["Content-Disposition"].startswith("attachment") and "doc_edited.pdf" in r.headers["Content-Disposition"]
    assert client.delete(f"/api/editor/{sid}", **kw).status_code == 200
    assert client.get(f"/api/editor/{sid}", **kw).status_code == 404


def test_http_errors_are_json(client):
    r = client.post("/api/tools/merge", data={"files": (io.BytesIO(make_pdf(1)), "a.pdf")}, base_url="http://localhost")
    assert r.status_code == 400 and "at least two" in r.get_json()["error"]


# ------------------------------------------------------------------ fonts
from pdfstudio import fonts  # noqa: E402

needs_calibri = pytest.mark.skipif(
    "calibri" not in {f["id"] for f in fonts.available()}, reason="no Calibri/Carlito font installed"
)


def fonts_on_page(data: bytes, n=0) -> set[str]:
    with pymupdf.open(stream=data) as d:
        return {s["font"] for b in d[n].get_text("dict")["blocks"] if b["type"] == 0
                for l in b["lines"] for s in l["spans"]}


def test_font_matching_and_fallback():
    assert fonts.match_pdf_font("Unknown-Font") == "helv"
    assert fonts.match_pdf_font("ABCDEF+Courier") == "cour"
    # a family that isn't installed falls back to the closest built-in font
    assert fonts.resolve("comic") == {"fontname": "helv"} or "fontfile" in fonts.resolve("comic")
    assert fonts.resolve("nope", bold=True) == {"fontname": "hebo"}
    names = [f["id"] for f in fonts.available()]
    assert names[-3:] == ["helv", "tiro", "cour"]


@needs_calibri
def test_add_text_in_calibri_is_embedded_and_subset():
    s = SessionStore().create(make_pdf(1), "a.pdf")
    before = len(s.data)
    s.apply_edits([{"type": "text", "page": 0, "rect": [72, 300, 400, 320],
                    "text": "Mohamad Shahrir Nizam Bin Mohd Salim", "size": 12, "font": "calibri", "bold": True}])
    used = fonts_on_page(s.data)
    assert any("calibri" in f.lower() or "carlito" in f.lower() for f in used), used
    assert "Mohamad Shahrir Nizam" in page_text(s.data)
    assert len(s.data) - before < 150_000  # font was subset, not embedded whole (~1.5 MB)


@needs_calibri
def test_edit_calibri_line_keeps_calibri():
    path = fonts._available_system()["calibri"][0]
    d = pymupdf.open()
    p = d.new_page()
    p.insert_text((72, 100), "Bin Mohd Salim", fontsize=14, fontname="Fcal", fontfile=path)
    s = SessionStore().create(d.tobytes(), "a.pdf")
    line = s.text_lines(0)[0]
    assert line["font"] == "calibri"
    s.apply_edits([dict(line, type="edittext", page=0, text="Bin Mohd Salleh")])
    assert "Bin Mohd Salleh" in page_text(s.data)
    assert any("calibri" in f.lower() or "carlito" in f.lower() for f in fonts_on_page(s.data))
    # find & replace keeps the font too
    s.find_replace("Salleh", "Salim")
    assert any("calibri" in f.lower() or "carlito" in f.lower() for f in fonts_on_page(s.data))


def test_fonts_endpoint(client):
    r = client.get("/api/fonts", base_url="http://localhost")
    assert {"helv", "tiro", "cour"} <= {f["id"] for f in r.get_json()["fonts"]}

"""Local PDF Studio — offline Word<->PDF converter and PDF editor.

Run:  python app.py            (opens http://127.0.0.1:8765 in your browser)

Security model
  * The server only listens on 127.0.0.1, so no other computer can reach it.
  * Requests whose Host header is not localhost are rejected (blocks DNS-rebinding
    attacks from web pages you have open).
  * The page loads no external scripts, fonts or CDNs (enforced by a strict CSP),
    so your documents are never sent anywhere.
  * Editor documents live in RAM only; conversions use temporary folders that are
    deleted immediately. "Quit" wipes everything.
"""
from __future__ import annotations

import argparse
import io
import os
import re
import threading
import webbrowser
from pathlib import Path

from flask import Flask, abort, jsonify, request, send_file, send_from_directory

from pdfstudio import convert, fonts, pdftools
from pdfstudio.editor import SessionStore
from pdfstudio.pdftools import PdfToolError

BASE = Path(__file__).resolve().parent
STATIC = BASE / "static"

app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = 500 * 1024 * 1024  # 500 MB
store = SessionStore()
ALLOWED_HOSTS: set[str] = set()


# ---------------------------------------------------------------- security
@app.before_request
def only_localhost():
    if ALLOWED_HOSTS and request.host not in ALLOWED_HOSTS:
        abort(403)
    if request.remote_addr not in ("127.0.0.1", "::1"):
        abort(403)


@app.after_request
def security_headers(resp):
    resp.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data: blob:; style-src 'self'; "
        "script-src 'self'; connect-src 'self'; object-src 'none'; frame-ancestors 'none'; "
        "base-uri 'none'; form-action 'self'"
    )
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.errorhandler(PdfToolError)
@app.errorhandler(convert.ConversionError)
def user_error(exc):
    return jsonify(error=str(exc)), 400


@app.errorhandler(KeyError)
def missing_session(exc):
    return jsonify(error="This document is no longer open. Please open it again."), 404


@app.errorhandler(413)
def too_large(exc):
    return jsonify(error="File too large (limit 500 MB)."), 413


# ---------------------------------------------------------------- helpers
def _file(field: str = "file"):
    f = request.files.get(field)
    if not f or not f.filename:
        raise PdfToolError("Please choose a file.")
    return f


def _stem(name: str) -> str:
    stem = Path(name).stem or "document"
    return re.sub(r"[^\w\- .()]+", "_", stem)[:120]


def _send(data: bytes, filename: str, mimetype: str):
    return send_file(io.BytesIO(data), mimetype=mimetype, as_attachment=True, download_name=filename)


def _pdf(data: bytes, filename: str):
    return _send(data, filename, "application/pdf")


def _zip(data: bytes, filename: str):
    return _send(data, filename, "application/zip")


# ---------------------------------------------------------------- pages
@app.get("/")
def index():
    return send_from_directory(STATIC, "index.html")


@app.get("/static/<path:name>")
def static_files(name):
    return send_from_directory(STATIC, name)


@app.get("/api/status")
def status():
    return jsonify(word_engines=convert.available_word_engines())


@app.get("/api/fonts")
def font_list():
    return jsonify(fonts=fonts.available())


# ---------------------------------------------------------------- conversions
@app.post("/api/word-to-pdf")
def word_to_pdf():
    f = _file()
    out = convert.word_to_pdf(f.read(), f.filename, request.form.get("engine", "auto"))
    return _pdf(out, _stem(f.filename) + ".pdf")


@app.post("/api/pdf-to-word")
def pdf_to_word():
    f = _file()
    data = f.read()
    pw = request.form.get("password") or None
    with pdftools.open_pdf(data, pw) as d:  # validates + handles passwords
        if d.is_encrypted:
            data = pdftools.save(d, encryption=pdftools.pymupdf.PDF_ENCRYPT_NONE)
    out = convert.pdf_to_word(data)
    return _send(
        out,
        _stem(f.filename) + ".docx",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )


# ---------------------------------------------------------------- tools
@app.post("/api/tools/merge")
def tool_merge():
    files = [f.read() for f in request.files.getlist("files") if f.filename]
    return _pdf(pdftools.merge(files), "merged.pdf")


@app.post("/api/tools/split")
def tool_split():
    f = _file()
    mode = request.form.get("mode", "zip")
    ranges = request.form.get("ranges", "")
    if mode == "extract":
        return _pdf(pdftools.extract_pages(f.read(), ranges), _stem(f.filename) + "_extract.pdf")
    return _zip(pdftools.split(f.read(), ranges), _stem(f.filename) + "_split.zip")


@app.post("/api/tools/compress")
def tool_compress():
    f = _file()
    level = request.form.get("level", "medium")
    dpi, q = {"low": (150, 85), "medium": (120, 70), "high": (90, 55)}.get(level, (120, 70))
    data = f.read()
    out = pdftools.compress(data, dpi, q)
    resp = _pdf(out, _stem(f.filename) + "_compressed.pdf")
    resp.headers["X-Original-Size"] = str(len(data))
    resp.headers["X-New-Size"] = str(len(out))
    return resp


@app.post("/api/tools/protect")
def tool_protect():
    f = _file()
    out = pdftools.protect(f.read(), request.form.get("password", ""))
    return _pdf(out, _stem(f.filename) + "_protected.pdf")


@app.post("/api/tools/unlock")
def tool_unlock():
    f = _file()
    out = pdftools.unlock(f.read(), request.form.get("password", ""))
    return _pdf(out, _stem(f.filename) + "_unlocked.pdf")


@app.post("/api/tools/watermark")
def tool_watermark():
    f = _file()
    out = pdftools.watermark(
        f.read(),
        request.form.get("text", ""),
        opacity=float(request.form.get("opacity", 0.15)),
        fontsize=int(request.form.get("fontsize", 60)),
        color=request.form.get("color", "#ff0000"),
    )
    return _pdf(out, _stem(f.filename) + "_watermarked.pdf")


@app.post("/api/tools/page-numbers")
def tool_page_numbers():
    f = _file()
    out = pdftools.page_numbers(
        f.read(),
        position=request.form.get("position", "bottom-center"),
        start=int(request.form.get("start", 1)),
        fmt=request.form.get("format", "{n} / {total}"),
    )
    return _pdf(out, _stem(f.filename) + "_numbered.pdf")


@app.post("/api/tools/rotate")
def tool_rotate():
    f = _file()
    out = pdftools.rotate_all(f.read(), int(request.form.get("degrees", 90)))
    return _pdf(out, _stem(f.filename) + "_rotated.pdf")


@app.post("/api/tools/pdf-to-images")
def tool_pdf_to_images():
    f = _file()
    out = pdftools.pdf_to_images(
        f.read(), dpi=int(request.form.get("dpi", 150)), fmt=request.form.get("format", "png")
    )
    return _zip(out, _stem(f.filename) + "_images.zip")


@app.post("/api/tools/images-to-pdf")
def tool_images_to_pdf():
    files = [f.read() for f in request.files.getlist("files") if f.filename]
    return _pdf(pdftools.images_to_pdf(files, request.form.get("pagesize", "fit")), "images.pdf")


# ---------------------------------------------------------------- editor
@app.post("/api/editor/open")
def editor_open():
    f = _file()
    s = store.create(f.read(), f.filename, request.form.get("password") or None)
    return jsonify(s.describe())


@app.get("/api/editor/<sid>")
def editor_info(sid):
    return jsonify(store.get(sid).describe())


@app.get("/api/editor/<sid>/page/<int:n>.png")
def editor_page(sid, n):
    png = store.get(sid).render(n, float(request.args.get("scale", 1.5)))
    return send_file(io.BytesIO(png), mimetype="image/png")


@app.get("/api/editor/<sid>/page/<int:n>/text")
def editor_text(sid, n):
    return jsonify(lines=store.get(sid).text_lines(n))


@app.post("/api/editor/<sid>/apply")
def editor_apply(sid):
    s = store.get(sid)
    with s.lock:
        s.apply_edits((request.get_json(force=True) or {}).get("edits", []))
    return jsonify(s.describe())


@app.post("/api/editor/<sid>/pages")
def editor_pages(sid):
    s = store.get(sid)
    body = request.get_json(force=True) or {}
    with s.lock:
        s.page_op(body.get("op", ""), body.get("page"), order=body.get("order"))
    return jsonify(s.describe())


@app.post("/api/editor/<sid>/insert-pdf")
def editor_insert_pdf(sid):
    s = store.get(sid)
    with s.lock:
        s.insert_pdf(_file().read(), int(request.form.get("after", -1)))
    return jsonify(s.describe())


@app.post("/api/editor/<sid>/replace")
def editor_replace(sid):
    s = store.get(sid)
    body = request.get_json(force=True) or {}
    with s.lock:
        count = s.find_replace(body.get("find", ""), body.get("replace", ""), bool(body.get("match_case")))
    return jsonify(dict(s.describe(), replaced=count))


@app.post("/api/editor/<sid>/undo")
def editor_undo(sid):
    s = store.get(sid)
    with s.lock:
        s.undo()
    return jsonify(s.describe())


@app.get("/api/editor/<sid>/download")
def editor_download(sid):
    s = store.get(sid)
    return _pdf(s.data, _stem(s.name) + "_edited.pdf")


@app.delete("/api/editor/<sid>")
def editor_close(sid):
    store.close(sid)
    return jsonify(ok=True)


@app.post("/api/quit")
def quit_app():
    store.close_all()
    threading.Timer(0.5, lambda: os._exit(0)).start()
    return jsonify(ok=True)


# ---------------------------------------------------------------- main
def main():
    parser = argparse.ArgumentParser(description="Local PDF Studio (offline)")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    ALLOWED_HOSTS.update({f"127.0.0.1:{args.port}", f"localhost:{args.port}"})
    url = f"http://127.0.0.1:{args.port}"
    engines = convert.available_word_engines()
    print(f"\n  Local PDF Studio running at {url}  (only reachable from this computer)")
    print(f"  Word->PDF engines found: {', '.join(engines) or 'NONE - install LibreOffice'}")
    print("  Press Ctrl+C or click 'Quit' in the app to stop.\n")
    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        from waitress import serve  # production-grade server if installed

        serve(app, host="127.0.0.1", port=args.port, threads=8, max_request_body_size=app.config["MAX_CONTENT_LENGTH"])
    except ImportError:
        app.run(host="127.0.0.1", port=args.port, threaded=True)


if __name__ == "__main__":
    main()

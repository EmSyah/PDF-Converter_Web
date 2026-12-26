# 🔄 Universal PDF & Word Converter

This repository has two apps:

| App | File | Where it runs | Use it for |
|---|---|---|---|
| **Local PDF Studio** (new) | `app.py` | Only on your own computer | Confidential documents: convert, **edit** and manage PDFs fully offline |
| Streamlit web tool | `main.py` | Streamlit Cloud ([live link](https://pdf-converterweb-sgx2oa6mknu8srvs2dq4pb.streamlit.app/)) | Quick conversions of non-confidential files |

---

## 🔒 Local PDF Studio (offline, like iLovePDF but private)

### Features
**Convert**
- Word → PDF (`.docx`, `.doc`, `.odt`, `.rtf`) using LibreOffice or Microsoft Word
- PDF → Word (`.docx`)

**PDF editor**
- **Edit existing text**: click a line and retype it (keeps position, size, colour and font style)
- Find & replace across the whole document
- Add text boxes (font, size, bold/italic, alignment, colour)
- Uses the fonts installed on your computer: Calibri, Aptos, Arial, Times New Roman, Cambria, Segoe UI and more. Edited text automatically uses the same font as the original when it's installed, and fonts are embedded (subset) in the PDF so it looks the same everywhere
- Draw or upload a **signature**, insert images
- Highlight, white-out, rectangles, freehand drawing
- **Redact**: permanently removes the text/images underneath (not just a black box on top)
- Pages: rotate, delete, duplicate, insert blank, drag to reorder, insert another PDF
- Undo, password-protected PDFs supported

**Tools**: merge, split / extract pages, compress, add / remove password (AES-256), watermark, page numbers, rotate, PDF → images, images → PDF.

### Why it's safe for confidential files
- The server listens on `127.0.0.1` only, so other devices on your network can't reach it.
- Requests with a non-localhost `Host` header are refused (protects against DNS-rebinding from websites).
- The page loads **no** external scripts, fonts or CDNs, enforced by a strict Content-Security-Policy, so nothing is sent to the internet.
- Documents open in the editor live in memory only. Conversions use temp folders that are deleted right away. **Quit & wipe** clears everything.

### Setup

1. Install **Python 3.10+**.
2. For Word → PDF, install **LibreOffice** (free, recommended: <https://www.libreoffice.org/download/>).
   On Windows/macOS, Microsoft Word is used if LibreOffice isn't installed.
3. Start the app:
   - **Windows:** double-click `run_local.bat`
   - **macOS / Linux:** `./run_local.sh`

   The first run creates `.venv` and installs the dependencies. Your browser then opens at <http://127.0.0.1:8765>.

Manual start (any OS):
```cmd
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-local.txt
.\.venv\Scripts\python.exe app.py
```
Options: `--port 9000`, `--no-browser`.

### Run the tests
```cmd
.\.venv\Scripts\python.exe -m pytest tests
```

### Project layout
```
app.py                  Flask server (localhost only) + API
pdfstudio/convert.py    Word <-> PDF (LibreOffice / MS Word / pdf2docx)
pdfstudio/pdftools.py   merge, split, compress, protect, watermark, ...
pdfstudio/editor.py     in-memory editing sessions (PyMuPDF)
pdfstudio/fonts.py      finds installed fonts (Calibri, Arial, ...) for the editor
static/                 the web UI (plain HTML/CSS/JS, no external assets)
tests/                  pytest suite
main.py                 Streamlit web app (uses pdfstudio/convert.py)
```

### Limitations
- Text editing works on real text. Scanned PDFs (images of text) can't be edited as text; use white-out + Add text.
- Edited text uses the original font only if it's installed on your computer (e.g. Calibri on Windows); otherwise the closest standard font (Helvetica / Times / Courier) is used.
- PDF → Word layout quality depends on the PDF; complex layouts may need touch-ups.

---

## ☁️ Streamlit web version (`main.py`)
```cmd
.\.venv\Scripts\python.exe -m streamlit run main.py
```

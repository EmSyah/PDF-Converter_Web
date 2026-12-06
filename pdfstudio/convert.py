"""Offline Word <-> PDF conversion.

Word -> PDF tries, in order:
  1. LibreOffice (free, works on Windows / macOS / Linux) if it is installed.
  2. Microsoft Word via docx2pdf (Windows / macOS only).

PDF -> Word uses pdf2docx (pure Python, works everywhere).

Nothing here touches the network.
"""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
import tempfile
from pathlib import Path

WORD_EXTS = {".doc", ".docx", ".odt", ".rtf"}


class ConversionError(RuntimeError):
    pass


def find_libreoffice() -> str | None:
    """Return the path to the LibreOffice executable, or None."""
    for name in ("soffice", "libreoffice"):
        found = shutil.which(name)
        if found:
            return found
    candidates = []
    system = platform.system()
    if system == "Windows":
        for env in ("PROGRAMFILES", "PROGRAMFILES(X86)"):
            base = os.environ.get(env)
            if base:
                candidates.append(Path(base) / "LibreOffice" / "program" / "soffice.exe")
    elif system == "Darwin":
        candidates.append(Path("/Applications/LibreOffice.app/Contents/MacOS/soffice"))
    for c in candidates:
        if c.exists():
            return str(c)
    return None


def has_ms_word() -> bool:
    if platform.system() not in ("Windows", "Darwin"):
        return False
    try:
        import docx2pdf  # noqa: F401
    except ImportError:
        return False
    return True


def available_word_engines() -> list[str]:
    engines = []
    if find_libreoffice():
        engines.append("libreoffice")
    if has_ms_word():
        engines.append("msword")
    return engines


def _libreoffice_to_pdf(soffice: str, src: Path, out_dir: Path) -> Path:
    # A private profile dir lets this run even while the user has LibreOffice open.
    profile = Path(tempfile.mkdtemp(prefix="lo_profile_"))
    try:
        cmd = [
            soffice,
            f"-env:UserInstallation={profile.as_uri()}",
            "--headless",
            "--norestore",
            "--convert-to",
            "pdf",
            "--outdir",
            str(out_dir),
            str(src),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        out = out_dir / (src.stem + ".pdf")
        if not out.exists():
            raise ConversionError(
                "LibreOffice could not convert the file. " + (proc.stderr or proc.stdout).strip()
            )
        return out
    finally:
        shutil.rmtree(profile, ignore_errors=True)


def _msword_to_pdf(src: Path, out_dir: Path) -> Path:
    from docx2pdf import convert  # imported lazily: Windows/macOS only

    if platform.system() == "Windows":
        import pythoncom  # provided by pywin32, a docx2pdf dependency

        pythoncom.CoInitialize()
    out = out_dir / (src.stem + ".pdf")
    convert(str(src), str(out))
    if not out.exists():
        raise ConversionError("Microsoft Word could not convert the file.")
    return out


def word_to_pdf(data: bytes, filename: str, engine: str = "auto") -> bytes:
    ext = Path(filename).suffix.lower()
    if ext not in WORD_EXTS:
        raise ConversionError(f"Unsupported file type '{ext}'. Use .docx, .doc, .odt or .rtf.")
    with tempfile.TemporaryDirectory(prefix="w2p_") as tmp:
        tmp = Path(tmp)
        src = tmp / ("input" + ext)
        src.write_bytes(data)
        soffice = find_libreoffice()
        if engine in ("auto", "libreoffice") and soffice:
            return _libreoffice_to_pdf(soffice, src, tmp).read_bytes()
        if engine in ("auto", "msword") and has_ms_word():
            if ext != ".docx":
                raise ConversionError("The Microsoft Word engine only accepts .docx files.")
            return _msword_to_pdf(src, tmp).read_bytes()
        raise ConversionError(
            "No Word engine found. Install LibreOffice (free, https://www.libreoffice.org) "
            "or, on Windows/macOS, Microsoft Word plus the 'docx2pdf' package."
        )


def pdf_to_word(data: bytes, start_page: int = 0, end_page: int | None = None) -> bytes:
    from pdf2docx import Converter

    with tempfile.TemporaryDirectory(prefix="p2w_") as tmp:
        src = Path(tmp) / "input.pdf"
        out = Path(tmp) / "output.docx"
        src.write_bytes(data)
        cv = Converter(str(src))
        try:
            cv.convert(str(out), start=start_page, end=end_page)
        finally:
            cv.close()
        if not out.exists():
            raise ConversionError("Could not convert this PDF to Word.")
        return out.read_bytes()

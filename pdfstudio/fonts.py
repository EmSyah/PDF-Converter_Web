"""Fonts for the editor: the PDF base-14 fonts plus common fonts installed on this computer.

System fonts (Calibri, Arial, Times New Roman, ...) are found in the usual font
folders and embedded (subset) into the PDF when used. Free metric-compatible
look-alikes are used where the original is missing (e.g. Carlito for Calibri on Linux).
"""
from __future__ import annotations

import os
import platform
import re
from functools import lru_cache
from pathlib import Path

# id -> (display name, CSS font-family, base-14 fallback, [regular, bold, italic, bold-italic] candidates)
# Each style lists candidate file names (case-insensitive); the first one found wins.
SYSTEM_FAMILIES: dict[str, tuple[str, str, str, list[list[str]]]] = {
    "calibri": ("Calibri", '"Calibri", "Carlito", sans-serif', "helv", [
        ["calibri.ttf", "Calibri.ttf", "Carlito-Regular.ttf"],
        ["calibrib.ttf", "Calibri Bold.ttf", "Carlito-Bold.ttf"],
        ["calibrii.ttf", "Calibri Italic.ttf", "Carlito-Italic.ttf"],
        ["calibriz.ttf", "Calibri Bold Italic.ttf", "Carlito-BoldItalic.ttf"]]),
    "aptos": ("Aptos", '"Aptos", sans-serif', "helv", [
        ["aptos.ttf"], ["aptos-bold.ttf"], ["aptos-italic.ttf"], ["aptos-bold-italic.ttf"]]),
    "arial": ("Arial", 'Arial, "Liberation Sans", sans-serif', "helv", [
        ["arial.ttf", "LiberationSans-Regular.ttf"],
        ["arialbd.ttf", "Arial Bold.ttf", "LiberationSans-Bold.ttf"],
        ["ariali.ttf", "Arial Italic.ttf", "LiberationSans-Italic.ttf"],
        ["arialbi.ttf", "Arial Bold Italic.ttf", "LiberationSans-BoldItalic.ttf"]]),
    "times": ("Times New Roman", '"Times New Roman", "Liberation Serif", serif', "tiro", [
        ["times.ttf", "Times New Roman.ttf", "LiberationSerif-Regular.ttf"],
        ["timesbd.ttf", "Times New Roman Bold.ttf", "LiberationSerif-Bold.ttf"],
        ["timesi.ttf", "Times New Roman Italic.ttf", "LiberationSerif-Italic.ttf"],
        ["timesbi.ttf", "Times New Roman Bold Italic.ttf", "LiberationSerif-BoldItalic.ttf"]]),
    "cambria": ("Cambria", '"Cambria", "Caladea", serif', "tiro", [
        ["cambria.ttc", "cambria.ttf", "Caladea-Regular.ttf"],
        ["cambriab.ttf", "Caladea-Bold.ttf"],
        ["cambriai.ttf", "Caladea-Italic.ttf"],
        ["cambriaz.ttf", "Caladea-BoldItalic.ttf"]]),
    "segoe": ("Segoe UI", '"Segoe UI", sans-serif', "helv", [
        ["segoeui.ttf"], ["segoeuib.ttf"], ["segoeuii.ttf"], ["segoeuiz.ttf"]]),
    "verdana": ("Verdana", "Verdana, sans-serif", "helv", [
        ["verdana.ttf"], ["verdanab.ttf", "Verdana Bold.ttf"],
        ["verdanai.ttf", "Verdana Italic.ttf"], ["verdanaz.ttf", "Verdana Bold Italic.ttf"]]),
    "tahoma": ("Tahoma", "Tahoma, sans-serif", "helv", [
        ["tahoma.ttf"], ["tahomabd.ttf", "Tahoma Bold.ttf"], [], []]),
    "trebuchet": ("Trebuchet MS", '"Trebuchet MS", sans-serif', "helv", [
        ["trebuc.ttf", "Trebuchet MS.ttf"], ["trebucbd.ttf", "Trebuchet MS Bold.ttf"],
        ["trebucit.ttf", "Trebuchet MS Italic.ttf"], ["trebucbi.ttf", "Trebuchet MS Bold Italic.ttf"]]),
    "century_gothic": ("Century Gothic", '"Century Gothic", sans-serif', "helv", [
        ["gothic.ttf"], ["gothicb.ttf"], ["gothici.ttf"], ["gothicbi.ttf"]]),
    "georgia": ("Georgia", "Georgia, serif", "tiro", [
        ["georgia.ttf"], ["georgiab.ttf", "Georgia Bold.ttf"],
        ["georgiai.ttf", "Georgia Italic.ttf"], ["georgiaz.ttf", "Georgia Bold Italic.ttf"]]),
    "garamond": ("Garamond", "Garamond, serif", "tiro", [
        ["gara.ttf"], ["garabd.ttf"], ["garait.ttf"], []]),
    "book_antiqua": ("Book Antiqua", '"Book Antiqua", serif', "tiro", [
        ["bkant.ttf"], ["antquab.ttf"], ["antquai.ttf"], ["antquabi.ttf"]]),
    "courier_new": ("Courier New", '"Courier New", "Liberation Mono", monospace', "cour", [
        ["cour.ttf", "Courier New.ttf", "LiberationMono-Regular.ttf"],
        ["courbd.ttf", "Courier New Bold.ttf", "LiberationMono-Bold.ttf"],
        ["couri.ttf", "Courier New Italic.ttf", "LiberationMono-Italic.ttf"],
        ["courbi.ttf", "Courier New Bold Italic.ttf", "LiberationMono-BoldItalic.ttf"]]),
    "consolas": ("Consolas", "Consolas, monospace", "cour", [
        ["consola.ttf"], ["consolab.ttf"], ["consolai.ttf"], ["consolaz.ttf"]]),
    "comic": ("Comic Sans MS", '"Comic Sans MS", cursive', "helv", [
        ["comic.ttf", "Comic Sans MS.ttf"], ["comicbd.ttf", "Comic Sans MS Bold.ttf"],
        ["comici.ttf"], ["comicz.ttf"]]),
}

BASE14 = {
    "helv": ("Helvetica", 'Helvetica, Arial, "Liberation Sans", sans-serif', ("helv", "hebo", "heit", "hebi")),
    "tiro": ("Times", '"Times New Roman", Times, "Liberation Serif", serif', ("tiro", "tibo", "tiit", "tibi")),
    "cour": ("Courier", '"Courier New", Courier, "Liberation Mono", monospace', ("cour", "cobo", "coit", "cobi")),
}

# substrings of PDF font names (lower-case, spaces/dashes removed) -> family id
_PDF_NAME_HINTS = [
    ("calibri", "calibri"), ("carlito", "calibri"), ("aptos", "aptos"),
    ("cambria", "cambria"), ("caladea", "cambria"), ("segoeui", "segoe"),
    ("verdana", "verdana"), ("tahoma", "tahoma"), ("trebuchet", "trebuchet"),
    ("centurygothic", "century_gothic"), ("georgia", "georgia"),
    ("bookantiqua", "book_antiqua"), ("garamond", "garamond"),
    ("couriernew", "courier_new"), ("liberationmono", "courier_new"),
    ("consolas", "consolas"), ("comicsans", "comic"),
    ("timesnewroman", "times"), ("liberationserif", "times"),
    ("arial", "arial"), ("liberationsans", "arial"),
]


def _font_dirs() -> list[Path]:
    system = platform.system()
    home = Path.home()
    if system == "Windows":
        windir = os.environ.get("WINDIR", r"C:\Windows")
        dirs = [Path(windir) / "Fonts"]
        local = os.environ.get("LOCALAPPDATA")
        if local:
            dirs.append(Path(local) / "Microsoft" / "Windows" / "Fonts")  # per-user + Office cloud fonts
    elif system == "Darwin":
        dirs = [Path("/System/Library/Fonts"), Path("/System/Library/Fonts/Supplemental"),
                Path("/Library/Fonts"), home / "Library" / "Fonts",
                Path("/Applications/Microsoft Word.app/Contents/Resources/DFonts")]
    else:
        dirs = [Path("/usr/share/fonts"), Path("/usr/local/share/fonts"),
                home / ".fonts", home / ".local" / "share" / "fonts"]
    return [d for d in dirs if d.is_dir()]


@lru_cache(maxsize=1)
def _font_index() -> dict[str, str]:
    """lower-case file name -> full path, for every font file in the font folders."""
    index: dict[str, str] = {}
    for d in _font_dirs():
        for root, _dirs, files in os.walk(d):
            for f in files:
                if f.lower().endswith((".ttf", ".otf", ".ttc")):
                    index.setdefault(f.lower(), os.path.join(root, f))
    return index


def _find(candidates: list[str]) -> str | None:
    idx = _font_index()
    for c in candidates:
        path = idx.get(c.lower())
        if path:
            return path
    return None


@lru_cache(maxsize=1)
def _available_system() -> dict[str, list[str | None]]:
    """family id -> [regular, bold, italic, bold-italic] paths, for families whose regular style exists."""
    found = {}
    for fid, (_name, _css, _fb, styles) in SYSTEM_FAMILIES.items():
        paths = [_find(c) for c in styles]
        if paths[0]:
            found[fid] = paths
    return found


def available() -> list[dict]:
    """Fonts for the editor's font menu: installed system fonts first, then the PDF built-ins."""
    out = [
        {"id": fid, "name": SYSTEM_FAMILIES[fid][0], "css": SYSTEM_FAMILIES[fid][1], "system": True}
        for fid in SYSTEM_FAMILIES
        if fid in _available_system()
    ]
    out += [{"id": k, "name": v[0], "css": v[1], "system": False} for k, v in BASE14.items()]
    return out


def resolve(family: str, bold: bool = False, italic: bool = False) -> dict:
    """Keyword arguments for page.insert_text / insert_textbox for this font and style."""
    style = (1 if bold else 0) + (2 if italic else 0)
    paths = _available_system().get(family)
    if paths:
        # missing style -> nearest one we have (bold-italic -> bold -> regular)
        for s in (style, style & 1, 0):
            if paths[s]:
                alias = "F" + re.sub(r"\W", "", family) + str(s)
                return {"fontname": alias, "fontfile": paths[s]}
    if family in SYSTEM_FAMILIES:  # not installed: use the closest built-in
        family = SYSTEM_FAMILIES[family][2]
    variants = BASE14.get(family, BASE14["helv"])[2]
    return {"fontname": variants[style]}


def is_embedded(kwargs: dict) -> bool:
    return "fontfile" in kwargs


def match_pdf_font(pdf_font_name: str) -> str:
    """Best editor font for a font name found in a PDF, e.g. 'ABCDEF+Calibri-Bold' -> 'calibri'."""
    n = (pdf_font_name or "").split("+")[-1].lower()
    compact = re.sub(r"[\s_\-,]", "", n)
    for hint, fid in _PDF_NAME_HINTS:
        if hint in compact and fid in _available_system():
            return fid
    if any(k in n for k in ("times", "serif", "roman", "georgia", "cambria", "garamond", "antiqua")) and "sans" not in n:
        return "tiro"
    if any(k in n for k in ("courier", "mono", "consol")):
        return "cour"
    return "helv"

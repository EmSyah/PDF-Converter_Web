"""Whole-document PDF tools built on PyMuPDF. All in-memory, no network."""
from __future__ import annotations

import io
import zipfile

import pymupdf


class PdfToolError(ValueError):
    pass


def open_pdf(data: bytes, password: str | None = None) -> pymupdf.Document:
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:  # noqa: BLE001
        raise PdfToolError("This file is not a valid PDF.") from exc
    if doc.needs_pass:
        if not password or not doc.authenticate(password):
            doc.close()
            raise PdfToolError("This PDF is password protected. Enter the correct password.")
    return doc


def save(doc: pymupdf.Document, **kwargs) -> bytes:
    opts = {"garbage": 3, "deflate": True}
    opts.update(kwargs)
    return doc.tobytes(**opts)


def parse_ranges(spec: str, page_count: int) -> list[list[int]]:
    """'1-3, 5, 7-' -> [[0,1,2],[4],[6..last]] (0-based). Empty spec -> one group per page."""
    spec = (spec or "").strip()
    if not spec:
        return [[i] for i in range(page_count)]
    groups = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            if "-" in part:
                a, b = part.split("-", 1)
                start = int(a) if a.strip() else 1
                end = int(b) if b.strip() else page_count
            else:
                start = end = int(part)
        except ValueError as exc:
            raise PdfToolError(f"Invalid page range '{part}'.") from exc
        if not (1 <= start <= page_count and 1 <= end <= page_count):
            raise PdfToolError(f"Page range '{part}' is outside 1-{page_count}.")
        step = 1 if end >= start else -1
        groups.append(list(range(start - 1, end - 1 + step, step)))
    if not groups:
        raise PdfToolError("No pages selected.")
    return groups


def merge(files: list[bytes]) -> bytes:
    if len(files) < 2:
        raise PdfToolError("Select at least two PDFs to merge.")
    out = pymupdf.open()
    for data in files:
        with open_pdf(data) as src:
            out.insert_pdf(src)
    return save(out)


def split(data: bytes, ranges: str = "") -> bytes:
    """Returns a ZIP containing one PDF per range."""
    with open_pdf(data) as src:
        groups = parse_ranges(ranges, src.page_count)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for group in groups:
                part = pymupdf.open()
                for p in group:
                    part.insert_pdf(src, from_page=p, to_page=p)
                name = f"pages_{group[0] + 1}" + (f"-{group[-1] + 1}" if len(group) > 1 else "")
                zf.writestr(name + ".pdf", save(part))
                part.close()
        return buf.getvalue()


def extract_pages(data: bytes, ranges: str) -> bytes:
    """Returns a single PDF made of the selected pages (in the given order)."""
    with open_pdf(data) as src:
        pages = [p for g in parse_ranges(ranges, src.page_count) for p in g]
        src.select(pages)
        return save(src)


def compress(data: bytes, image_dpi: int = 120, image_quality: int = 70) -> bytes:
    with open_pdf(data) as doc:
        try:
            doc.rewrite_images(
                dpi_threshold=image_dpi + 30,
                dpi_target=image_dpi,
                quality=image_quality,
                lossy=True,
                lossless=True,
                bitonal=True,
                color=True,
                gray=True,
            )
        except AttributeError:  # very old PyMuPDF: just do structural compression
            pass
        doc.subset_fonts()
        out = save(doc, garbage=4, clean=True, deflate_images=True, deflate_fonts=True)
    # never hand back something bigger than the original
    return out if len(out) < len(data) else data


def protect(data: bytes, user_password: str, owner_password: str | None = None) -> bytes:
    if not user_password:
        raise PdfToolError("Enter a password.")
    with open_pdf(data) as doc:
        perms = (
            pymupdf.PDF_PERM_PRINT
            | pymupdf.PDF_PERM_COPY
            | pymupdf.PDF_PERM_ACCESSIBILITY
            | pymupdf.PDF_PERM_PRINT_HQ
        )
        return save(
            doc,
            encryption=pymupdf.PDF_ENCRYPT_AES_256,
            user_pw=user_password,
            owner_pw=owner_password or user_password,
            permissions=perms,
        )


def unlock(data: bytes, password: str) -> bytes:
    with open_pdf(data, password) as doc:
        return save(doc, encryption=pymupdf.PDF_ENCRYPT_NONE)


def _hex_to_rgb(color: str) -> tuple[float, float, float]:
    color = (color or "#000000").lstrip("#")
    if len(color) != 6:
        return (0, 0, 0)
    return tuple(int(color[i : i + 2], 16) / 255 for i in (0, 2, 4))


def watermark(
    data: bytes, text: str, opacity: float = 0.15, fontsize: int = 60, color: str = "#ff0000"
) -> bytes:
    if not text.strip():
        raise PdfToolError("Enter watermark text.")
    rgb = _hex_to_rgb(color)
    with open_pdf(data) as doc:
        for page in doc:
            r = page.rect
            width = pymupdf.get_text_length(text, fontname="helv", fontsize=fontsize)
            center = pymupdf.Point(r.width / 2, r.height / 2)
            start = pymupdf.Point(center.x - width / 2, center.y + fontsize / 3)
            page.insert_text(
                start * page.derotation_matrix,
                text,
                fontsize=fontsize,
                fontname="helv",
                color=rgb,
                fill_opacity=opacity,
                stroke_opacity=opacity,
                rotate=page.rotation,
                morph=(center * page.derotation_matrix, pymupdf.Matrix(45)),
                overlay=True,
            )
        return save(doc)


def page_numbers(
    data: bytes, position: str = "bottom-center", start: int = 1, fmt: str = "{n} / {total}",
    fontsize: int = 10,
) -> bytes:
    with open_pdf(data) as doc:
        total = doc.page_count + start - 1
        for i, page in enumerate(doc):
            label = fmt.replace("{n}", str(i + start)).replace("{total}", str(total))
            r = page.rect
            w = pymupdf.get_text_length(label, fontname="helv", fontsize=fontsize)
            margin = 28
            vert, horiz = (position.split("-") + ["center"])[:2]
            x = {"left": margin, "right": r.width - margin - w}.get(horiz, (r.width - w) / 2)
            y = margin + fontsize if vert == "top" else r.height - margin
            page.insert_text(
                pymupdf.Point(x, y) * page.derotation_matrix,
                label,
                fontsize=fontsize,
                fontname="helv",
                rotate=page.rotation,
            )
        return save(doc)


def rotate_all(data: bytes, degrees: int) -> bytes:
    with open_pdf(data) as doc:
        for page in doc:
            page.set_rotation((page.rotation + degrees) % 360)
        return save(doc)


def pdf_to_images(data: bytes, dpi: int = 150, fmt: str = "png") -> bytes:
    fmt = "jpg" if fmt.lower() in ("jpg", "jpeg") else "png"
    with open_pdf(data) as doc:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for i, page in enumerate(doc):
                pix = page.get_pixmap(dpi=dpi)
                img = pix.tobytes("jpeg", jpg_quality=90) if fmt == "jpg" else pix.tobytes("png")
                zf.writestr(f"page_{i + 1:03d}.{fmt}", img)
        return buf.getvalue()


def images_to_pdf(images: list[bytes], page_size: str = "fit") -> bytes:
    if not images:
        raise PdfToolError("Select at least one image.")
    out = pymupdf.open()
    for data in images:
        try:
            img = pymupdf.open(stream=data)
        except Exception as exc:  # noqa: BLE001
            raise PdfToolError("One of the files is not a supported image.") from exc
        rect = img[0].rect
        img.close()
        if page_size == "a4":
            page = out.new_page(width=595, height=842)
            target = page.rect + (36, 36, -36, -36)
        else:
            page = out.new_page(width=rect.width, height=rect.height)
            target = page.rect
        page.insert_image(target, stream=data, keep_proportion=True)
    return save(out)


def info(data: bytes) -> dict:
    with open_pdf(data) as doc:
        return {"pages": doc.page_count, "metadata": doc.metadata, "encrypted": doc.is_encrypted}

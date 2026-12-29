"""Checking uploaded papers, joining them into one PDF, and printing a letter on our letterhead."""

import io
import threading
from html import escape
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps, UnidentifiedImageError
from pypdf import PdfReader, PdfWriter
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

from app.errors import AppError

PDF, JPEG, PNG = "application/pdf", "image/jpeg", "image/png"
IMAGES = {"JPEG": JPEG, "MPO": JPEG, "PNG": PNG}  # many phones save a JPG with a second picture: MPO
MAX_PIXELS = {JPEG: 120_000_000, PNG: 30_000_000}  # a JPG can be opened at a smaller size, a PNG cannot
PRINT_SIZE = (2500, 3500)  # an A4 page at about 300 dots per inch
_FONTS = Path(__file__).parent / "fonts"
pdf_lock = threading.Lock()  # pdfium, which reads the text of PDFs, must not be used by two threads at once


def inspect(data: bytes, images_only: bool = False) -> tuple[str, int]:
    """(content type, pages) of an uploaded paper, decided from its content and not its name."""
    if b"%PDF-" in data[:1024] and not images_only:
        try:
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                raise AppError("This PDF is password protected. Save a copy without the password.")
            pages = len(reader.pages)
        except AppError:
            raise
        except Exception:
            raise AppError("This PDF could not be opened. It may be damaged.") from None
        if pages == 0:
            raise AppError("This PDF has no pages.")
        return PDF, pages
    try:
        with Image.open(io.BytesIO(data), formats=("JPEG", "PNG")) as image:
            kind = IMAGES.get(image.format or "")
            if kind and image.width * image.height > MAX_PIXELS[kind]:
                raise AppError("This picture is too large. Save it smaller, or as a PDF.")
            if kind:
                image.verify()
                return kind, 1
    except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError):
        pass
    raise AppError(f"Only {'' if images_only else 'PDF, '}JPG and PNG files can be used here.")


def _image_page(data: bytes) -> bytes:
    """One A4 page with the picture fitted inside the margins."""
    with Image.open(io.BytesIO(data), formats=("JPEG", "PNG")) as opened:
        opened.draft("RGB", (PRINT_SIZE[0], PRINT_SIZE[0]))  # square: a phone picture may lie on its side
        small = opened.convert("RGB")
        small.thumbnail(PRINT_SIZE)
        picture = ImageOps.exif_transpose(small)
    width, height = A4
    scale = min((width - 20 * mm) / picture.width, (height - 20 * mm) / picture.height)
    w, h = picture.width * scale, picture.height * scale
    out = io.BytesIO()
    page = canvas.Canvas(out, pagesize=A4)
    page.drawImage(ImageReader(picture), (width - w) / 2, (height - h) / 2, w, h)
    page.save()
    return out.getvalue()


def join(papers: list[tuple[str, bytes, str]]) -> tuple[bytes, list[int]]:
    """Join (title, data, content type) into one PDF, unchanged and in order. Also the pages of each."""
    writer, pages = PdfWriter(), []
    for title, data, content_type in papers:
        try:
            reader = PdfReader(io.BytesIO(data if content_type == PDF else _image_page(data)))
            start = len(writer.pages)
            writer.append(reader, import_outline=False)
            writer.add_outline_item(title=title, page_number=start)
            pages.append(len(reader.pages))
        except Exception:
            raise AppError(
                f"'{title}' could not be added. Open it, save a new copy and upload that."
            ) from None
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue(), pages


def _fonts() -> None:
    if "Letter" not in pdfmetrics.getRegisteredFontNames():
        for name, file in (("Letter", "Regular"), ("Letter-Bold", "Bold")):
            path = str(_FONTS / f"NotoSansDevanagari-{file}.ttf")
            pdfmetrics.registerFont(TTFont(name, path, shapable=True))


def letter(head: Any, logo: bytes | None, title: str, body: str) -> bytes:
    """A letter for a person to sign. The signature place is always left empty."""
    _fonts()
    text = ParagraphStyle("text", fontName="Letter", fontSize=10, leading=15, shaping=1)
    bold = ParagraphStyle("bold", parent=text, fontName="Letter-Bold", fontSize=11, leading=16)
    right = ParagraphStyle("right", parent=text, alignment=TA_RIGHT)

    def heading(page: canvas.Canvas, _: Any) -> None:
        width, height = A4
        left = 20 * mm
        page.saveState()
        if logo:
            picture = ImageReader(io.BytesIO(logo))
            w, h = picture.getSize()
            scale = min(35 * mm / w, 20 * mm / h)
            page.drawImage(picture, left, height - 32 * mm, w * scale, h * scale, mask="auto")
            left += w * scale + 5 * mm
        details = " · ".join(filter(None, [head.contact, head.gstin and f"GSTIN {head.gstin}"]))
        small = ParagraphStyle("small", parent=text, fontSize=8, leading=11)
        name = ParagraphStyle("name", parent=bold, fontSize=15, leading=20)
        y = height - 11 * mm
        for style, line in ((name, head.name), (small, head.address), (small, details)):
            if line:
                block = Paragraph(escape(line), style)
                _, used = block.wrap(width - left - 20 * mm, 30 * mm)
                y -= used
                block.drawOn(page, left, y)
        page.line(20 * mm, height - 36 * mm, width - 20 * mm, height - 36 * mm)
        page.setFont("Letter", 8)
        page.drawRightString(width - 20 * mm, 10 * mm, f"Page {page.getPageNumber()}")
        page.restoreState()

    story: list[Any] = [Paragraph(escape(title), bold), Spacer(1, 4 * mm)]
    for line in body.splitlines():
        story.append(Paragraph(escape(line), text) if line.strip() else Spacer(1, 3 * mm))
    story += [
        Spacer(1, 12 * mm),
        Paragraph(escape(f"For {head.name}"), right),
        Spacer(1, 18 * mm),
        Paragraph("Authorised signatory (sign and stamp)", right),
    ]
    out = io.BytesIO()
    SimpleDocTemplate(
        out, pagesize=A4, title=title, author=head.name,
        topMargin=42 * mm, bottomMargin=18 * mm, leftMargin=20 * mm, rightMargin=20 * mm,
    ).build(story, onFirstPage=heading, onLaterPages=heading)  # fmt: skip
    return out.getvalue()

"""The words of a page and where they stand. A page's own text is used when it has any. A scanned page is
read by OCR with Tesseract, a free program that runs on this computer, so no paper is sent anywhere.

Only the worker uses OCR. The app itself starts and works without the program.
"""

import csv
import io
import logging
import shutil
import subprocess
from collections.abc import Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c
from PIL import Image, ImageOps

from app.errors import AppError
from app.pdfs import PDF, PRINT_SIZE, pdf_lock

log = logging.getLogger("ocr")
PROGRAM = "tesseract"
LANGUAGES = "eng+hin"
DOTS = 300  # per inch, which is what Tesseract is made for
SECONDS_A_PAGE = 120
AT_ONCE = 3  # pages; each uses one processor
MOST_PAGES = 200
FEW_LETTERS = 40  # a page with less text than this has no text of its own
STAMP = 250  # over a scan, up to this much is a page number or the note of a digital signature
CLEAR = 60  # Tesseract's own certainty, from 0 to 100
LINE = 2  # points. Anything thinner is a line or a frame, not a letter


class OcrFailed(AppError):
    pass


@dataclass
class Cell:
    x0: float
    x1: float
    text: str


Row = list[Cell]  # what stands side by side


@dataclass
class PageText:
    number: int
    rows: list[Row]
    lines: list[str]  # the same words in reading order: a column at a time, where there are columns
    ocr: bool = False
    clear: bool = True  # False when OCR was not sure, so a person must look

    @property
    def text(self) -> str:
        return "\n".join("   ".join(c.text for c in row) for row in self.rows)


def available() -> bool:
    return shutil.which(PROGRAM) is not None


# --- words to rows ---------------------------------------------------------------------------------


@dataclass
class _Piece:
    x0: float
    x1: float
    middle: float  # from the top of the page
    height: float
    text: str


def _common(a: float, b: float) -> float:
    """A height for both. A hyphen is much lower than the letters beside it, a stamp at the side is higher."""
    return max(min(a, b), 0.5 * max(a, b)) if max(a, b) < 4 * min(a, b) or min(a, b) < 4 else min(a, b)


def _rows(pieces: Iterable[_Piece]) -> list[Row]:
    """Put what stands at the same height into one row, from top to bottom and left to right."""
    rows: list[list[_Piece]] = []
    for piece in sorted((p for p in pieces if p.text), key=lambda p: p.middle):
        first = rows[-1][0] if rows else None
        if first and piece.middle - first.middle < 0.5 * _common(piece.height, first.height):
            rows[-1].append(piece)
        else:
            rows.append([piece])
    out = []
    for row in rows:
        row.sort(key=lambda p: p.x0)
        cells = [Cell(row[0].x0, row[0].x1, row[0].text)]
        for piece in row[1:]:
            gap, size = piece.x0 - cells[-1].x1, max(p.height for p in row)
            if gap < 0.9 * size:  # the same words, only drawn in parts
                cells[-1].text += piece.text if gap < 0.15 * size else f" {piece.text}"
                cells[-1].x1 = max(cells[-1].x1, piece.x1)
            else:
                cells.append(Cell(piece.x0, piece.x1, piece.text))
        out.append(cells)
    return out


def _tidy(text: str) -> str:
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())


# --- OCR -------------------------------------------------------------------------------------------


def _words(picture: bytes) -> list[dict[str, str]]:
    """What Tesseract sees in a PNG: one entry for each word, with its place and its certainty."""
    try:
        done = subprocess.run(  # noqa: S603
            [PROGRAM, "stdin", "stdout", "-l", LANGUAGES, "--psm", "1", "tsv"],
            input=picture,
            capture_output=True,
            timeout=SECONDS_A_PAGE,
            check=True,
        )
    except subprocess.TimeoutExpired:
        raise OcrFailed("A page took too long to read by OCR.") from None
    except subprocess.CalledProcessError as exc:
        log.warning("tesseract: %s", exc.stderr[-300:].decode(errors="replace"))
        raise OcrFailed("A page could not be read by OCR.") from None
    text = done.stdout.decode(errors="replace")
    rows = csv.DictReader(io.StringIO(text), delimiter="\t", quoting=csv.QUOTE_NONE)
    return [r for r in rows if r["level"] == "5" and (r["text"] or "").strip()]


def read_picture(number: int, picture: Image.Image) -> PageText:
    out = io.BytesIO()
    picture.save(out, "PNG", compress_level=1)
    words = _words(out.getvalue())
    pieces: list[_Piece] = []
    lines: list[str] = []
    last = None
    for word in words:
        line = (word["block_num"], word["par_num"], word["line_num"])
        x0, wide, high = float(word["left"]), float(word["width"]), float(word["height"])
        text = _tidy(word["text"])
        if line == last:
            lines[-1] += f" {text}"
        else:
            lines.append(text)
        # A wide gap in a line is the border between two columns of a table.
        if line == last and pieces and x0 - pieces[-1].x1 < 1.2 * max(high, pieces[-1].height):
            pieces[-1].text += f" {text}"
            pieces[-1].x1 = x0 + wide
            pieces[-1].height = max(pieces[-1].height, high)
        else:
            pieces.append(_Piece(x0, x0 + wide, float(word["top"]) + high / 2, high, text))
        last = line
    letters = sum(len(w["text"]) for w in words) or 1
    sure = sum(float(w["conf"]) * len(w["text"]) for w in words) / letters
    return PageText(number, _rows(pieces), lines, ocr=True, clear=len(words) >= 5 and sure >= CLEAR)


# --- pages -----------------------------------------------------------------------------------------


def _own_text(number: int, page: Any) -> PageText:
    words, height = page.get_textpage(), page.get_height()
    try:
        pieces = []
        for index in range(words.count_rects()):
            x0, y0, x1, y1 = words.get_rect(index)
            text = _tidy(words.get_text_bounded(x0, y0, x1, y1))
            pieces.append(_Piece(x0, x1, height - (y0 + y1) / 2, max(y1 - y0, 1), text))
        lines = [t for line in words.get_text_bounded().splitlines() if (t := _tidy(line))]
        return PageText(number, _rows(pieces), lines)
    finally:
        words.close()


def is_scan(page: Any, letters: int) -> bool:
    """Whether the page is a picture of a text. The caller holds pdf_lock."""
    if letters >= STAMP:
        return False
    wide, high = page.get_size()
    drawn = False
    for number, part in enumerate(page.get_objects(max_depth=3)):
        if part.type != pdfium_c.FPDF_PAGEOBJ_TEXT:
            x0, y0, x1, y1 = part.get_bounds()
            drawn = drawn or min(x1 - x0, y1 - y0) > LINE
            if part.type == pdfium_c.FPDF_PAGEOBJ_IMAGE and (x1 - x0) * (y1 - y0) >= 0.5 * wide * high:
                return True
        if number >= 500:
            break
    return drawn and letters < FEW_LETTERS  # letters drawn as shapes. An empty page or frame is not a scan


def _render(page: Any) -> Image.Image:
    wide, high = page.get_size()
    scale = min(DOTS / 72, PRINT_SIZE[1] / max(wide, high, 1))
    bitmap = page.render(scale=scale, grayscale=True)
    try:
        return bitmap.to_pil().copy()  # so that nothing of pdfium is used after the lock is given back
    finally:
        bitmap.close()


@contextmanager
def _opened(data: bytes) -> Iterator[Any]:
    with pdf_lock:
        try:
            document = pdfium.PdfDocument(data)
        except pdfium.PdfiumError:
            raise OcrFailed("The PDF could not be opened. It may be damaged or password protected.") from None
    try:
        yield document
    finally:
        with pdf_lock:
            document.close()


def read_pages(data: bytes, content_type: str) -> list[PageText]:
    """Every page of a PDF, or one JPG or PNG. pdfium is let go between pages, so nothing else waits long."""
    if content_type != PDF:
        with Image.open(io.BytesIO(data), formats=("JPEG", "PNG")) as opened:
            opened.draft("L", (PRINT_SIZE[1], PRINT_SIZE[1]))
            small = ImageOps.exif_transpose(opened).convert("L")
        small.thumbnail((PRINT_SIZE[1], PRINT_SIZE[1]))
        return [read_picture(1, small)]
    pages: list[PageText] = []
    scans: list[int] = []
    with _opened(data) as document:
        for number in range(1, len(document) + 1):
            with pdf_lock:
                page = document[number - 1]
                try:
                    pages.append(_own_text(number, page))
                    if is_scan(page, sum(map(len, pages[-1].lines))):
                        scans.append(number)
                finally:
                    page.close()
        if len(scans) > MOST_PAGES:
            raise OcrFailed(f"This file has {len(scans)} scanned pages. The limit is {MOST_PAGES}.")

        def read(number: int) -> PageText:
            with pdf_lock:
                page = document[number - 1]
                try:
                    picture = _render(page)
                finally:
                    page.close()
            return read_picture(number, picture)

        with ThreadPoolExecutor(AT_ONCE) as pool:
            for found in pool.map(read, scans):
                seen = "".join(found.text.split())
                # A scanner may have put a text of its own under the picture. What it adds is not lost.
                found.lines += [w for w in pages[found.number - 1].lines if "".join(w.split()) not in seen]
                pages[found.number - 1] = found
    return pages

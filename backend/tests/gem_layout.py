"""Invented bid PDFs drawn the way GeM draws its own: a border around every cell, labels in two languages."""

from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Any

from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

import app

FONT = "Test-Devanagari"
pdfmetrics.registerFont(TTFont(FONT, Path(app.__file__).parent / "fonts" / "NotoSansDevanagari-Regular.ttf"))
LEFT, RIGHT, STEP, THIN = 41, 553, 12, 0.75
HEADING = "बिड विवरण/Bid Details"


@dataclass
class Piece:
    """A part of a row that GeM cut at the end of a page. Its border goes on past the edge of the paper."""

    cells: list[str]
    above: bool = False
    below: bool = False


class Drawing:
    def __init__(self) -> None:
        self.buffer = BytesIO()
        self.pdf = canvas.Canvas(self.buffer, pagesize=A4, invariant=1)

    def border(self, x0: float, y0: float, x1: float, y1: float) -> None:
        for box in (
            (x0, y1 - THIN, x1 - x0, THIN), (x0, y0, x1 - x0, THIN),
            (x0, y0, THIN, y1 - y0), (x1 - THIN, y0, THIN, y1 - y0),
        ):  # fmt: skip
            self.pdf.rect(*box, stroke=0, fill=1)

    def text(self, x: float, top: float, text: Any) -> None:
        text, url = text if isinstance(text, tuple) else (text, None)
        for n, line in enumerate(text.split("\n")):
            self.pdf.drawString(x + 4, top - STEP * (n + 1), line)
        if url:
            wide = pdfmetrics.stringWidth(text, FONT, 8)
            self.pdf.linkURL(url, (x + 4, top - STEP - 2, x + 4 + wide, top - 2))

    def row(self, cells: list[Any], top: float, left: float = LEFT, right: float = RIGHT) -> float:
        """Draws the cells side by side. A list in place of a cell is a table inside it."""
        lines = [self._height(c) for c in cells]
        bottom, wide = top - max(lines), (right - left) / len(cells)
        for n, cell in enumerate(cells):
            x0, x1 = left + n * wide, left + (n + 1) * wide
            self.border(x0, bottom, x1, top)
            if isinstance(cell, list):
                at = top - 3
                for inner in cell:
                    at = self.row(inner, at, x0 + 3, x1 - 3) - 1
            else:
                self.text(x0, top, cell)
        return bottom

    def piece(self, piece: Piece, top: float) -> float:
        bottom, middle = top - max(self._height(c) for c in piece.cells), (LEFT + RIGHT) / 2
        y0, y1 = -300 if piece.below else bottom, 1200 if piece.above else top
        self.border(LEFT, y0, middle, y1)
        self.border(middle, y0, RIGHT, y1)
        for x, cell in zip((LEFT, middle), piece.cells, strict=True):
            self.text(x, top, cell)
        if piece.above:  # the heading of the table once more, across the line in the middle
            half = pdfmetrics.stringWidth(HEADING, FONT, 8) / 2
            self.border(LEFT, top - STEP - 4, RIGHT, top)
            self.pdf.drawString(middle - half, top - STEP, HEADING)
        return bottom

    def _height(self, cell: Any) -> float:
        if isinstance(cell, list):
            return 8 + sum(1 + max(self._height(c) for c in row) for row in cell)
        return 8 + STEP * ((cell[0] if isinstance(cell, tuple) else cell).count("\n") + 1)


def gem_pdf(*pages: list[Any]) -> bytes:
    """Each page is a list of lines (text, or text with a link), rows (a list of cells) and pieces of rows."""
    drawing = Drawing()
    for number, page in enumerate(pages, 1):
        drawing.pdf.setFont(FONT, 8)
        top = 800.0
        for part in page:
            if isinstance(part, Piece):
                top = drawing.piece(part, top)
            elif isinstance(part, list):
                top = drawing.row(part, top)
            else:
                drawing.text(LEFT, top, part)
                top -= STEP + 4
        drawing.text(290, 35, f"{number} / {len(pages)}")
        drawing.pdf.showPage()
    drawing.pdf.save()
    return drawing.buffer.getvalue()


EMAILS = "HOD Email id :head@buyer.example\nBuyer Email id: clerk@buyer.example"
NUMBER = "GEM/2026/B/7654321"
CONSIGNEES = "परेषिती/Consignees/Reporting Officer and Quantity"
SPECS = ["विवरण/Specification", "नाम /Specification\nName", "मूल्य /Bid Requirement\n(Allowed Values)"]
HEADS = [
    "क्र.सं./S.N\no.",
    "अधिकारी /Consignee\nReporting/Officer",
    "पता/Address",
    "मात्रा /Quantity",
    "दिन/Delivery\nDays",
]


def first_page(number: str = NUMBER, **changes: str | None) -> list[Any]:
    rows = {
        "Bid End Date/Time": "04-01-2030 15:00:00",
        "Bid Opening\nDate/Time": "05-01-2030 11:30:00",
        "Bid Offer\nValidity (From End Date)": "180 (Days)",
        "Ministry/State Name": "Ministry Of Testing",
        "Department Name": "Department Of Trials",
        "Organisation Name": "N/a",
        "Office Name": "Test Hospital Bhopal",
        "Contact details of\nGrievance redressal": EMAILS,
        "Total Quantity": "30",
        "Item Category": "Revolving Chair (V5) (Q2) , Office Table\n(V2) (Q2)",
        "Minimum Average Annual\nTurnover of the bidder (For the last 3\nFinancial Years)": "45 Lakh (s)",
        "OEM Average Turnover (Last 3 Years)": "1.5 Crore (s)",
        "Years of Past Experience Required for\nsame/similar service": "3 Year (s)",
        "MSE Relaxation for Years Of Experience\nand Turnover": "Yes | Complete",
        **changes,
    }
    return [
        f"बिड संख्या/Bid Number: {number}",
        "दिनांक /Dated: 23-12-2029",
        [HEADING],
        *([f"हिन्दी/{label}", value] for label, value in rows.items() if value is not None),
    ]


PAPERS = (
    "Experience Criteria,Bidder\nTurnover,Certificate (Requested in ATC, if any)\n"
    "*In case any bidder is seeking exemption"
)
SECOND = [
    ["दस्तावेज़/Document required\nfrom seller", PAPERS],
    ["निष्पादन /Past Performance", "80 %"],
    ["बिड से/Bid to RA enabled", "Yes"],
    ["नियम/RA Qualification Rule", "H1-Highest Priced Bid Elimination"],
    ["मूल्य / Estimated Bid Value", "9404023"],
    "ईएमडी विवरण/EMD Detail",
    ["बैंक/Advisory Bank", "State Bank of Testing"],
    ["राशि/EMD Amount", "3,00,000"],
    "ईपीबीजी विवरण /ePBG Detail",
    ["आवश्यकता/Required", "No"],
    "छूट/EMD EXEMPTION: The bidder seeking EMD exemption, must submit the valid supporting document",
    "लाभार्थी /Beneficiary :",
    "Medical Superintendent",
    "Test Hospital, Bhopal",
    "बिड विभाजन/ Bid splitting not applied.",
    ["वरीयता/MSE Purchase Preference", "Yes"],
    "1. A general note that is printed in every bid.",
    ["समय/Pre-Bid\nDate and Time", "स्थान/Pre-Bid Venue"],
    ["29-12-2029 11:00:00", "Room 3, Test Hospital"],
]  # fmt: skip
THIRD = [
    "Revolving Chair (V5) ( 25 pieces )",
    "(श्रेणी/Minimum 50% and 20% Local",
    "Content required for qualifying as Class 1 and Class 2 Local Supplier respectively)",
    ["Bis Required", "Yes"],
    "विशिष्टियाँ /Technical Specifications",
    ("* As per GeM Category Specification", "https://bidplus.gem.gov.in/showCatalogue/one"),
    SPECS,
    ["Seat", "Seat width\n(Tolerance 5 mm)", "450 mm"],
    ["Seat", "Seat material", "Mesh, Leatherette Or\nhigher"],
    "Additional Specification Parameters - Revolving Chair (V5) ( 25 pieces )",
    ["Specification Parameter\nName", "Bid Requirement (Allowed Values)"],
    ["Warranty", "5 years"],
    CONSIGNEES,
    ["क्र.सं./S.N\no.", "अधिकारी /Consignee\nReporting/Officer", "पता/Address", "अनुसूची /Delivery Schedule"],
    ["1", "A Tester", "462022,Test Hospital,\nBhopal",
     [["मात्रा\n/Quanti\nty", "से\n/Delivery\nto start\nafter", "तक\n/Delivery\nto be\ncompleted\nby"],
      ["25", "30", "90"]]],
    "Office Table (V2) ( 5 pieces )",
]  # fmt: skip
FOURTH = [
    ["Bis Required", "No"],
    "विशिष्टियाँ /Technical Specifications",
    ["Specification Document", ("View File", "https://mkp.gem.gov.in/spec.pdf")],
    CONSIGNEES,
    HEADS,
    ["1", "B Tester", "462001,Test Store, Bhopal", "3", "45"],
    ["2", "C Tester", "452001,Test Store, Indore", "2", "60"],
    "शर्तें/Buyer Added Bid Specific Terms and Conditions",
    "1. Generic",
    "OPTION CLAUSE: The Purchaser may change the quantity",
    "by 25 percent. Write to clerk@buyer.example with questions.",
    "2. Scope of Supply",
    "Scope of supply (Bid price to include all cost components) : Supply Installation Testing",
    "3. Buyer Added Bid Specific ATC",
    ("Buyer uploaded ATC document Click here to view the file.", "https://fulfilment.gem.gov.in/atc.pdf"),
    "अस्वीकरण/Disclaimer",
    "1. A standard paragraph that is not a term of this buyer.",
]


def whole_bid(number: str = NUMBER, **changes: str | None) -> bytes:
    return gem_pdf(first_page(number, **changes), SECOND, THIRD, FOURTH)

"""Two invented price sheets, laid out like the company's own, and a stand-in for Google that serves them in
browser tests: `python -m tests.fake_sheets 4020`, and GOOGLE_SHEETS_URL=http://127.0.0.1:4020.

A sheet id that starts with "floor" or "ceiling" gives that sheet. Any other is private.
"""

import sys
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from typing import Any

import openpyxl

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
FLOOR_ID, CEILING_ID = "floor-0123456789-abcdefgh", "ceiling-0123456789-abcdefgh"
SLABS = ["0-300", "301-500", "501-800", "801-1000"]
WHEN = "If Buyer is state department or PBG is mentioned"
TOWELS = [
    ("Bath Towel", 400, "30*60", 344, "White", [150, 145, 140, 135]),
    ("Bath Towel", 500, "30*60", 431, "White", [190.4, 182, 176, 167]),
    ("Bath Towel", 500, "30*60", 431, "Color", [210, 200, 193, 183]),
    None,
    ("Hand Towel", 100, "16*24", "-", "White", [39.1, 37.8, 35.6, 34]),
    ("Face Towel", 50, "12*12", "-", "White", [23, 20, 19, 18]),
]


def floor_book(towels: list[Any] = TOWELS, slabs: list[Any] = SLABS, title: str = "Floor Price") -> bytes:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Towel"
    sheet.append([None, None, "0-300", "301-500"])  # a small table of notes above the real one
    sheet.append(["White Bath Towel (Mix):", None, 0.29, 0.28])
    n = len(slabs)
    upper = [
        "Date\n of Verification",
        "Product Name",
        "Specification",
        *[None] * 5,
        "Supplier Rate",
        *[None] * (n - 1),
    ]
    lower = [None, None, "Weight (In Gram)", "Size", "GSM\n (grams per Square Meter)", "Brand /\n Unbranded"]
    lower += ["Material", "White/Color", *slabs, WHEN, "Only when told", *slabs]
    sheet.append([*upper, "Small Buffer", "knowledge Buffer", f"Minimum Viable Price\n ({title})"])
    sheet.append(lower)
    for towel in towels:
        if towel is None:
            sheet.append([])
            continue
        name, weight, size, gsm, colour, prices = towel
        cost = [p * 0.7 if isinstance(p, int | float) else p for p in prices]
        row = [datetime(2026, 9, 1), name, weight, size, gsm, "Unbranded", "Cotton", colour]  # noqa: DTZ001
        sheet.append([*row, *cost, 0.02, 0.15, *prices])
    return _bytes(book)


HEADINGS = [
    "Sr. No.", "Bid Number", "Result Status", "Product Type (Branded / Unbranded)", "Quantity",
    "L1 Total Price (INR)", "Per Unit L1 Rate (INR)", "L1 Seller Name", "Bid End Date", "Organization Name",
    "Consignee Name", "Consignee Address", "Category (PDF)", "Concise Specification Summary", "Type",
    "Size (cm)", "Original Bid ID", "Result URL",
]  # fmt: skip
CHAIR, TOWEL = "Revolving Chair (V5) (Q2)", "Cotton Towelling And Towels Conforming To IS 7056 (V4) (Q3)"


def result(number: str, category: str, quantity: Any, rate: Any, **more: Any) -> dict[str, Any]:
    good = isinstance(quantity, int | float) and isinstance(rate, int | float)
    return {
        "Bid Number": number,
        "Result Status": "Awarded",
        "Product Type (Branded / Unbranded)": "Unbranded",
        "Quantity": quantity,
        "L1 Total Price (INR)": quantity * rate if good else None,
        "Per Unit L1 Rate (INR)": rate,
        "L1 Seller Name": "A COMPETITOR LTD",
        "Bid End Date": datetime.combine(date.today() - timedelta(days=40), datetime.min.time()),  # noqa: DTZ011
        "Organization Name": "Test Hospital",
        "Consignee Name": "A PRIVATE PERSON",
        "Consignee Address": "12 Private Street",
        "Category (PDF)": category,
    } | more


def _results() -> dict[str, list[dict[str, Any]]]:
    chairs = [
        result(f"GEM/2026/B/70000{n:02d}", CHAIR, 10 + n, 7000 + 100 * n, Type="High-back") for n in range(8)
    ]
    hands = [
        result(
            f"GEM/2026/B/71000{n:02d}", TOWEL, 200 + n, 60 + n, Type="Hand Towel", **{"Size (cm)": "60 x 40"}
        )
        for n in range(6)
    ]
    waiting = result("GEM/2026/B/7200000", CHAIR, 5, None, **{"Result Status": "Active"})
    return {"Revolving chair V4": [*chairs, waiting], "Towel": hands}


def ceiling_book(
    tabs: dict[str, list[dict[str, Any]]] | None = None, headings: list[str] = HEADINGS
) -> bytes:
    book = openpyxl.Workbook()
    book.active.title = "Insights"
    book.active["C5"] = "A chart, not a price"
    for title, rows in (tabs if tabs is not None else _results()).items():
        sheet = book.create_sheet(title)
        sheet.append(headings)
        for row in rows:
            sheet.append([row.get(h) for h in headings])
    return _bytes(book)


def _bytes(book: openpyxl.Workbook) -> bytes:
    out = BytesIO()
    book.save(out)
    return out.getvalue()


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path.startswith("/file/"):
            data = floor_book() if self.path.startswith("/file/floor") else ceiling_book()
            self.send_response(200)
            self.send_header("Content-Type", XLSX)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        sheet_id = self.path.split("/")[3] if self.path.startswith("/spreadsheets/d/") else ""
        known = sheet_id.startswith(("floor", "ceiling"))
        self.send_response(307 if known else 401)
        if known:
            self.send_header("Location", f"/file/{sheet_id}")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *_: Any) -> None:
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()

"""Gets a Google Sheet that is shared as "Anyone with the link". It asks Google for the file and nothing else:
no login, no key, and no other address, whatever link a person pastes."""

import logging
import re
import time
from urllib.parse import urljoin, urlsplit

import httpx2

from app.config import get_settings
from app.errors import AppError

MAX_BYTES = 15 * 1024 * 1024
MAX_SECONDS = 45
MAX_HOPS = 4
_LINK = re.compile(
    r"https://docs\.google\.com/(?:a/[\w.-]+/)?spreadsheets/(?:u/\d+/)?d/([\w-]{20,100})(?:[/?#].*)?"
)
_FILES = re.compile(r"[\w-]+\.googleusercontent\.com")  # where Google sends us for the file itself
# It writes every address it asks into the log, and with the link anyone can read the prices.
logging.getLogger("httpx2").setLevel(logging.WARNING)


class SheetError(AppError):
    """Says what a person can do about it."""


def id_of(link: str) -> str:
    found = _LINK.fullmatch(link.strip())
    if found is None:
        raise SheetError(
            "This is not the link of a Google Sheet. Open the sheet, press Share, then Copy link, "
            "and paste it here."
        )
    return found[1]


def link_of(sheet_id: str) -> str:
    return f"https://docs.google.com/spreadsheets/d/{sheet_id}/edit"


def _allowed(url: str) -> bool:
    at, home = urlsplit(url), urlsplit(get_settings().google_sheets_url)
    if (at.scheme, at.netloc) == (home.scheme, home.netloc):
        return True
    return at.scheme == "https" and _FILES.fullmatch(at.netloc) is not None


def download(sheet_id: str) -> bytes:
    """The whole sheet with all its tabs, as an XLSX file."""
    url = f"{get_settings().google_sheets_url}/spreadsheets/d/{sheet_id}/export?format=xlsx"
    ends = time.monotonic() + MAX_SECONDS
    try:
        with httpx2.Client(timeout=20, follow_redirects=False) as client:
            for _ in range(MAX_HOPS):
                with client.stream("GET", url) as answer:
                    if answer.is_redirect:
                        url = urljoin(url, answer.headers.get("location", ""))
                        if not _allowed(url):  # a private sheet sends us to Google's login page
                            raise SheetError(_NOT_SHARED)
                        continue
                    if answer.status_code in (401, 403):
                        raise SheetError(_NOT_SHARED)
                    if answer.status_code in (404, 410):
                        raise SheetError("Google does not know this sheet. It may have been deleted.")
                    if answer.status_code != 200:
                        raise SheetError(f"Google answered with error {answer.status_code}. Try again later.")
                    if "spreadsheetml" not in answer.headers.get("content-type", ""):
                        raise SheetError(_NOT_SHARED)
                    data = bytearray()
                    for part in answer.iter_bytes():
                        data += part
                        if len(data) > MAX_BYTES:
                            raise SheetError("The sheet is too large. Keep only the price tabs in it.")
                        if time.monotonic() > ends:
                            raise SheetError("Google took too long to send the sheet. Try again later.")
                    return bytes(data)
    except httpx2.HTTPError as exc:
        raise SheetError("Google could not be reached. Try again later.") from exc
    raise SheetError("Google did not give the sheet. Try again later.")


_NOT_SHARED = (
    "Google says this sheet is private. Open it, press Share, and under General access choose "
    '"Anyone with the link" as Viewer.'
)

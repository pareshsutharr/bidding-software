"""Extra bid facts, kept separately for each source and compared when shown."""

from datetime import datetime, time
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.bids import canonical
from app.db import utcnow
from app.models import Bid, BidSourceDetails
from app.timezone import IST

PDF = "pdf"
MANUAL = "manual"
GEM_LIST = "gem_list"
APIFY = "apify"
TENDER_IQ = "tender_iq"
OCR = "ocr"
MOCK = "mock"
# Most trusted first: a person's correction, then the bid PDF, then GeM's list of bids.
# APIFY: what "Fetch bids" brings, through an unofficial tool that reads GeM and the bid PDF.
# TENDER_IQ: copied from the app used before this one, and never checked against the PDF here.
# OCR: read from a scanned page. It is only ever shown, and used after a person says that it is right.
SOURCE_ORDER = (MANUAL, PDF, GEM_LIST, APIFY, TENDER_IQ, OCR)

# key: (section, label, kind, matching column on bids if there is one)
FACTS: dict[str, tuple[str, str, str, str | None]] = {
    "minimum_turnover": ("eligibility", "Minimum yearly turnover", "money", None),
    "oem_turnover": ("eligibility", "Minimum yearly turnover of the OEM", "money", None),
    "experience_years": ("eligibility", "Past experience needed (years)", "number", None),
    "past_performance_percent": ("eligibility", "Past performance", "percent", None),
    "mse_relaxation": ("eligibility", "MSE relaxation", "text", None),
    "startup_relaxation": ("eligibility", "Startup relaxation", "text", None),
    "mse_preference": ("eligibility", "MSE purchase preference", "yes_no", None),
    "mii_preference": ("eligibility", "Make in India preference", "yes_no", None),
    "reserved_for": ("eligibility", "Reserved for", "text", None),
    "emd_exemption": ("eligibility", "EMD exemption available", "yes_no", None),
    "required_documents": ("eligibility", "Documents the seller must give", "text", None),
    "estimated_value": ("money", "Estimated value", "money", "estimated_value"),
    "emd_required": ("money", "EMD required", "yes_no", None),
    "emd_amount": ("money", "EMD", "money", "emd_amount"),
    "epbg_required": ("money", "ePBG required", "yes_no", None),
    "epbg_percent": ("money", "ePBG", "percent", None),
    "published_at": ("dates", "Start", "date", "published_at"),
    "closes_at": ("dates", "End", "date", "closes_at"),
    "opening_at": ("dates", "Bid opening", "date", None),
    "validity_days": ("dates", "Offer validity (days)", "number", None),
    "pre_bid_meeting": ("dates", "Pre-bid meeting", "text", None),
    "delivery_period": ("delivery", "Delivery period", "text", None),
    "consignees": ("delivery", "Consignees and addresses", "text", None),
    "sample_required": ("conditions", "Sample required", "yes_no", None),
    "bis_required": ("conditions", "BIS certificate compulsory", "yes_no", None),
    "brand_required": ("conditions", "Particular brand asked", "text", None),
    "installation_required": ("conditions", "Installation required", "yes_no", None),
    "state_rule": ("conditions", "Rule about the seller's state", "text", None),
    "office_required": ("conditions", "Office needed at the buyer's location", "yes_no", None),
    "corrigendum": ("conditions", "Re-tender or corrigendum", "text", None),
    "title": ("bid", "Items", "text", "title"),
    "quantity": ("bid", "Quantity", "number", "quantity"),
    "ministry": ("bid", "Ministry", "text", "ministry"),
    "department": ("bid", "Department", "text", "department"),
    "organisation": ("bid", "Organisation", "text", "organisation"),
    "office": ("bid", "Office", "text", None),
    "state": ("bid", "Delivery state", "text", "state"),
    "city": ("bid", "Delivery city", "text", "city"),
    "category": ("bid", "Category", "text", "category"),
    "bid_type": ("bid", "Bid type", "text", "bid_type"),
    "reverse_auction": ("bid", "Can move to reverse auction", "yes_no", "reverse_auction"),
    "packet_type": ("bid", "Bid packets", "text", None),
    "evaluation_method": ("bid", "Evaluation method", "text", None),
    "gem_status": ("bid", "Status on GeM", "text", None),
    "evaluation_stage": ("bid", "Evaluation stage on GeM", "text", None),
}


def save_details(db: Session, bid: Bid, source: str, data: dict[str, Any]) -> None:
    """Merge what a source found. A blank never erases an earlier value."""
    read_document = data.pop("document_read", False)
    row = db.scalar(
        select(BidSourceDetails).where(BidSourceDetails.bid_id == bid.id, BidSourceDetails.source == source)
    )
    if row is None:
        row = BidSourceDetails(company_id=bid.company_id, bid_id=bid.id, source=source, data={})
        db.add(row)
    known = {k: v if isinstance(v, (list, dict)) else canonical(v) for k, v in data.items() if v is not None}
    row.data = {**row.data, **known}
    if read_document:
        row.details_at = utcnow()
    db.flush()


def correct_fact(db: Session, bid: Bid, key: str, value: Any) -> None:
    """What a person says the value is. None takes the correction away again."""
    save_details(db, bid, MANUAL, {})
    row = db.scalars(
        select(BidSourceDetails).where(BidSourceDetails.bid_id == bid.id, BidSourceDetails.source == MANUAL)
    ).one()
    row.data = {k: v for k, v in {**row.data, key: canonical(value)}.items() if v is not None}
    row.updated_at = utcnow()


def proven(row: BidSourceDetails) -> dict[str, Any]:
    """The values we may act on: a value from the PDF only if its quote was found there, and none from OCR."""
    if row.source == OCR:
        return {}
    evidence = row.data.get("evidence", {}) if row.source == PDF else {}
    return {k: v for k, v in row.data.items() if evidence.get(k, {}).get("checked", True)}


def _same(kind: str, a: Any, b: Any) -> bool:
    if kind in ("money", "number", "percent"):
        return Decimal(str(a)) == Decimal(str(b))
    if kind == "text":
        return str(a).casefold().split() == str(b).casefold().split()
    if kind == "date" and a != b:  # a bid PDF gives only the day of its start, and GeM's list the time too
        times = [datetime.fromisoformat(str(v)).astimezone(IST) for v in (a, b)]
        return times[0].date() == times[1].date() and any(t.time() == time.min for t in times)
    return a == b


def compare(bid: Bid, rows: list[BidSourceDetails]) -> list[dict[str, Any]]:
    """Every fact with each source's value. The first value is the one in use."""
    by_source = {r.source: r.data for r in rows}
    out = []
    for key, (section, label, kind, column) in FACTS.items():
        values = [
            {"source": source, "value": by_source[source][key]}
            for source in SOURCE_ORDER
            if by_source.get(source, {}).get(key) is not None
        ]
        for value in values:
            if value["source"] in (PDF, OCR):
                value |= by_source[value["source"]].get("evidence", {}).get(key, {})
        values.sort(key=lambda v: not v.get("checked", True))  # the first one is the one in use
        current = canonical(getattr(bid, column)) if column else None
        if current is not None:
            same = next((v for v in values if _same(kind, current, v["value"])), None)
            if same:
                values.remove(same)
            # Otherwise no source gave this value: someone typed it in or imported it from a list.
            values.insert(0, same or {"source": MOCK if bid.is_mock else MANUAL, "value": current})
        out.append(
            {
                "key": key,
                "section": section,
                "label": label,
                "kind": kind,
                "values": values,
                "in_use": current is not None
                or (column is None and any(v.get("checked", True) for v in values)),
                "differs": any(not _same(kind, values[0]["value"], v["value"]) for v in values[1:]),
            }
        )
    return out

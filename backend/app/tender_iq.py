"""Copy the keywords and tenders of GeM Tender IQ, the app used before this one.

    python -m app.tender_iq < export.json          try it, save nothing
    python -m app.tender_iq --save < export.json   copy

Everything is saved, or nothing. Copying again adds only what is new or changed there: decisions and
corrections made in this app always stay.
"""

import json
import re
import sys
from collections import Counter
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit, jobs, scoring
from app.bids import BidRecord, Outcome, apply_record
from app.db import SessionLocal
from app.details import TENDER_IQ, save_details
from app.errors import AppError
from app.ingestion import explain
from app.models import AuditEvent, Bid, Company, Keyword
from app.routes.tenders import MAX_KEYWORDS, KeywordIn
from app.sources.manual import parse_date
from app.timezone import IST
from app.workflow import TAKEN_OVER, Status, take_over

APP = "GeM Tender IQ"
UNKNOWN = {"", "na", "n/a", "not stated", "unknown"}
EMAIL = re.compile(r"\S+@\S+\.\w+")
BID_TYPES = {"BOQ": "boq", "PRODUCT": "product", "SERVICE": "service"}
RESERVED = ("Make in India products", "MSE sellers")
# What each of its log entries says about where the tender went.
DECIDED = {"REJECTED": Status.FILTERED_OUT, "PACKAGE_SUBMITTED": Status.SUBMITTED}


def _text(value: Any) -> str | None:
    """It writes "Not stated" where a bid says nothing. Addresses of buyers are never kept."""
    text = " ".join(EMAIL.sub("", str(value or "")).split())
    return None if text.casefold() in UNKNOWN else text


def _amount(value: Any) -> Decimal | None:
    return Decimal(str(value)) if value else None  # it writes 0 where the amount is not stated


def keyword(row: dict[str, Any]) -> KeywordIn:
    """`Sofa -Godrej -"Office Table"` means: find Sofa, leave out the other two."""
    leave_out = re.compile(r'(?:^|\s)-(?:"([^"]*)"|(\S+))')
    words = [phrase or word for phrase, word in leave_out.findall(row["term"])]
    text = leave_out.sub(" ", row["term"]).replace('"', "")
    return KeywordIn(text=text, category=_text(row["category"]), exclude=words, enabled=row["enabled"])


def _visit(found: dict[str, Any]) -> str | None:
    """`{"date": "2026-11-27 14:00", "venue": "HQ CWE Lucknow"}` as one line."""
    when, where = _text(found.get("date")), _text(found.get("venue"))
    at = parse_date(when) if when else None
    if isinstance(at, datetime):
        when = f"{at:%d %b %Y, %H:%M IST}" if ":" in str(when) else f"{at:%d %b %Y}"
    return ", ".join(filter(None, (when, where))) or None


def _state_rule(found: dict[str, Any]) -> str:
    place = _text(found.get("state"))
    if found.get("kind") == "STATE_GST":
        return f"The seller needs a GST registration in {place or 'the state of the buyer'}"
    return f"Only local sellers{f' from {place}' if place else ''}"


def tender(row: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """The main fields of a bid, and the extra facts. What is not known is left out."""
    facts, gem, about = row["bid_facts"] or {}, row["gem_info"] or {}, row["description"] or ""
    quantity = gem.get("quantity")
    if quantity is None and (said := re.search(r"Total quantity: ([\d,]+(?:\.\d+)?)", about)):
        quantity = said[1].replace(",", "")
    fields = {
        "title": _text(row["title"]),
        "department": _text(row["department"]),
        "organisation": _text(row["organization"]),
        "state": _text(row["state"]),
        "quantity": quantity,
        "estimated_value": _amount(row["estimated_value"]),
        "emd_amount": _amount(row["emd"]),
        "bid_type": BID_TYPES.get(facts.get("bidKind", "")),
        "reverse_auction": True if row["tender_type"] == "REVERSE_AUCTION" else None,
        "published_at": parse_date(row["published_date"]),
        "closes_at": parse_date(row["closing_date"], end_of_day=True),
    }
    papers = re.search(r"Documents sought from the seller: (.*?)\.(?:\s|$)", about, re.DOTALL)
    status, checked = gem.get("status") or {}, None
    if status:
        checked = datetime.fromisoformat(status["checkedAt"]).astimezone(IST)
    url = row["source_url"] or ""
    extra = {
        "opening_at": parse_date(row["bid_opening_date"]),
        "experience_years": row["required_experience_years"],
        "delivery_period": _text(row["delivery_period"]),
        "required_documents": _text(papers[1]) if papers else None,
        "reserved_for": ", ".join(w for w in RESERVED if f"Reserved for {w}." in about) or None,
        "emd_required": facts.get("emdRequired"),
        "emd_exemption": facts.get("emdExemptionAllowed"),
        "sample_required": facts.get("sampleRequired"),
        "bis_required": facts.get("bisRequired"),
        "installation_required": facts.get("installationRequired"),
        "brand_required": _text(", ".join(dict.fromkeys(facts.get("brands") or []))),
        "state_rule": _state_rule(facts["stateRestriction"]) if facts.get("stateRestriction") else None,
        "office_required": True if "officeRequired" in facts else None,
        "corrigendum": "Re-tender" if facts.get("retender") else None,
        "pre_bid_meeting": _visit(facts["preBid"]) if facts.get("preBid") else None,
        "gem_status": f"{status['label']} (on {checked:%d %b %Y})" if checked else None,
        "document_url": url if url.startswith("https://bidplus.gem.gov.in/showbidDocument/") else None,
        "boq": [
            {"title": _text(i["name"]), "quantity": str(i["quantity"]), "unit": _text(i["unit"])}
            for i in gem.get("items") or []
        ]
        or None,
    }
    known = {k: v for k, v in fields.items() if v is not None}
    return known, {k: v for k, v in extra.items() if v is not None}


def _not_ours_already(bid: Bid, fields: dict[str, Any]) -> dict[str, Any]:
    """Its values fill only the gaps of a bid that was here before. Later changes there are followed."""
    followed = bid.source_values.get(TENDER_IQ, {})
    return {k: v for k, v in fields.items() if k in followed or getattr(bid, k) is None}


def _same_day(bid: Bid | None, key: str, value: Any) -> bool:
    ours = getattr(bid, key) if bid and key in ("published_at", "closes_at") else None
    return ours is not None and ours.astimezone(IST).date() == value.date()


def _decision(row: dict[str, Any], log: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Who last rejected or submitted it there, and when. Auctions were filed by that app, not by a person."""
    if row["tender_type"] == "REVERSE_AUCTION" and not log:
        return {"target": Status.NEW, "at": None, "reason": None, "by": None}
    target = {"REJECTED": Status.FILTERED_OUT, "SUBMITTED": Status.SUBMITTED}.get(row["status"])
    if target is None:
        return None  # still open there, so it is new here
    last = next((e for e in reversed(log) if DECIDED[e["type"]] == target), None)
    if last is None:
        raise AppError("its status is not explained by its history")
    return {
        "target": target,
        "at": datetime.fromisoformat(last["timestamp"]),
        "by": _text(last["actor"]),
        "reason": _text(row["rejected_reason"]),
    }


def copy_tender(
    db: Session, company_id: int, row: dict[str, Any], log: list[dict[str, Any]]
) -> tuple[Outcome, str | None]:
    """What happened to the tender, and what became of the decision made there if it is new to us."""
    fields, extra = tender(row)
    number = BidRecord(bid_number=row["id"]).bid_number
    before = db.scalar(select(Bid).where(Bid.company_id == company_id, Bid.bid_number == number))
    shown = {k: v for k, v in fields.items() if not _same_day(before, k, v)}
    if before:
        fields = _not_ours_already(before, fields)
    record = BidRecord.model_validate({"bid_number": number, **fields})
    bid, outcome = apply_record(db, company_id=company_id, record=record, source=TENDER_IQ)
    checked = BidRecord.model_validate({"bid_number": number, **shown})
    save_details(db, bid, TENDER_IQ, {**{k: getattr(checked, k) for k in shown}, **extra})
    did = None
    copied = select(AuditEvent.id).where(AuditEvent.bid_id == bid.id, AuditEvent.action == TAKEN_OVER)
    if db.scalar(copied.limit(1)) is None and (found := _decision(row, log)):
        details = {"app": APP, "by": found["by"], "filed_under": _text(row["category"])}
        details["note"] = _text(row["description"].partition("\n")[2])  # what a person added below its text
        details |= {"approved_by": _text(row["approved_by"]), "approved_at": row["approved_at"]}
        target = found["target"]
        taken = take_over(db, bid, target, at=found["at"], reason=found["reason"], details=details)
        did = f"now {target}" if taken else f"kept as {bid.status}: {number}"
    return outcome, did


def _copy_keywords(db: Session, company_id: int, rows: list[dict[str, Any]]) -> list[str]:
    here = db.scalars(select(Keyword).where(Keyword.company_id == company_id)).all()
    known = {(k.text.casefold(), tuple(sorted(map(str.casefold, k.exclude)))) for k in here}
    did = []
    for row in rows:
        new = keyword(row)
        same = (new.text.casefold(), tuple(sorted(map(str.casefold, new.exclude))))
        if same in known:
            did.append("keywords unchanged")
            continue
        known.add(same)
        db.add(Keyword(company_id=company_id, **new.model_dump()))
        did += ["keywords created", f"keywords {'on' if new.enabled else 'off'}"]
    if len(known) > MAX_KEYWORDS:
        raise AppError(f"That would be more than {MAX_KEYWORDS} keywords.")
    return did


def copy(db: Session, company_id: int, data: dict[str, Any]) -> tuple[Counter[str], list[str]]:
    """Copy everything and say what was done, and which rows could not be read. The caller commits."""
    done: Counter[str] = Counter()
    problems: list[str] = []
    log: dict[str, list[dict[str, Any]]] = {}
    for entry in sorted(data["activity"], key=lambda e: e["timestamp"]):
        if entry["type"] in DECIDED:
            log.setdefault(entry["tender_id"], []).append(entry)
    for row in data["tenders"]:
        try:
            outcome, did = copy_tender(db, company_id, row, log.get(row["id"], []))
            done.update([f"tenders {outcome}", *([did] if did else [])])
        except ValidationError as exc:
            problems.append(f"{row['id']}: {explain(exc)}")
        except AppError as exc:
            problems.append(f"{row['id']}: {exc.message}")
    try:
        done.update(_copy_keywords(db, company_id, data["keywords"]))
    except ValidationError as exc:
        problems.append(f"Keywords: {exc.error_count()} not valid")
    except AppError as exc:
        problems.append(f"Keywords: {exc.message}")
    if done["tenders created"] or done["tenders updated"] or done["keywords created"]:
        counts = {
            "keywords": done["keywords created"],
            "tenders": done["tenders created"],
            "known": len(data["tenders"]) - done["tenders created"],
        }
        audit.record(
            db,
            company_id=company_id,
            actor_id=None,
            action="tender_iq.copied",
            details={"app": APP, **counts},
        )
    db.flush()
    if done["keywords created"]:
        scoring.rules_changed(db, company_id)
    else:
        jobs.enqueue(db, "rescore", {}, dedupe_key="rescore")
    return done, problems


def main() -> int:
    data = json.load(sys.stdin, parse_float=Decimal)
    save = "--save" in sys.argv[1:]
    with SessionLocal() as db:
        companies = db.scalars(select(Company.id)).all()
        if len(companies) != 1:
            print("This works only where there is exactly one company.")
            return 1
        done, problems = copy(db, companies[0], data)
        for what, count in sorted(done.items()):
            print(f"{count:>6}  {what}")
        for problem in problems:
            print(f"Not readable: {problem}")
        if problems or not save:
            db.rollback()
            print("Nothing was saved." if problems else "This was a try. Nothing was saved.")
            return 1 if problems else 0
        db.commit()
    print("Saved.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Keyword matching and the score out of 100. Plain rules, no AI, so every point can be explained."""

import re
from datetime import datetime
from decimal import Decimal
from fractions import Fraction
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import ColumnElement, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app import jobs
from app.bids import not_hidden
from app.db import utcnow
from app.details import SOURCE_ORDER, proven
from app.models import Bid, BidScore, BidSourceDetails, Keyword, ScoringSettings

HIGH, MEDIUM = 80, 50
BATCH = 500

CRITERIA: dict[str, tuple[str, int]] = {
    "keyword": ("Keyword match", 20),
    "category": ("Product category", 20),
    "location": ("Location", 10),
    "turnover": ("Minimum turnover", 15),
    "experience": ("Past experience", 15),
    "eligibility": ("OEM authorisation", 10),
    "delivery": ("Delivery time", 5),
    "emd": ("EMD amount", 5),
}


def _tidy(values: list[str]) -> list[str]:
    return list(dict.fromkeys(" ".join(v.split()) for v in values if v.strip()))


class Profile(BaseModel):
    """What our company can do. Blank means nobody has entered it, so the rule says "Needs info"."""

    product_lines: list[str] = Field(default_factory=list, max_length=100)
    states: list[str] = Field(default_factory=list, max_length=40)
    yearly_turnover: Decimal | None = Field(None, ge=0, max_digits=18, decimal_places=2)
    experience_years: int | None = Field(None, ge=0, le=200)
    has_oem_authorisation: bool | None = None
    is_mse: bool | None = None
    max_emd: Decimal | None = Field(None, ge=0, max_digits=18, decimal_places=2)
    min_delivery_days: int | None = Field(None, ge=0, le=3650)

    @field_validator("product_lines", "states")
    @classmethod
    def tidy(cls, value: list[str]) -> list[str]:
        return _tidy(value)


class Weights(BaseModel):
    keyword: int = Field(20, ge=0, le=100)
    category: int = Field(20, ge=0, le=100)
    location: int = Field(10, ge=0, le=100)
    turnover: int = Field(15, ge=0, le=100)
    experience: int = Field(15, ge=0, le=100)
    eligibility: int = Field(10, ge=0, le=100)
    delivery: int = Field(5, ge=0, le=100)
    emd: int = Field(5, ge=0, le=100)


class Line(BaseModel):
    key: str
    name: str
    result: Literal["yes", "partly", "no", "unknown"]
    points: int
    weight: int
    note: str


class Score(BaseModel):
    total: int
    level: Literal["high", "medium", "low"]
    matched: list[dict[str, Any]]
    lines: list[Line]


def _squash(text: str) -> str:
    return " ".join(text.casefold().split())


# GeM joins items with a bare comma. "Sheeting, Tickings and Bedsheets" and "1,000 mm" are one item each.
_NEXT_ITEM = re.compile(r"(?<!\d),(?=\S)|,(?=[^\s\d])")
# "Custom Bid for Services - washing of bed sheets": the item is the service, not the bed sheets.
_SERVICE = re.compile(r"([^-]*\bservices?\b[^-]*) - ")


def has_word(text: str, word: str) -> bool:
    """The whole word or phrase, with a plain plural allowed: "bed" finds "beds", not "embedded"."""
    return re.search(rf"(?<!\w){re.escape(_squash(word))}(?:s|es)?(?!\w)", text) is not None


def match_keyword(text: str, keyword: Keyword) -> str | None:
    """Why this keyword matches the (squashed) text, or None."""
    found = has_word(text, keyword.text) if keyword.match == "exact" else _squash(keyword.text) in text
    if not found or any(has_word(text, word) for word in keyword.exclude):
        return None
    how = "exact word" if keyword.match == "exact" else "contains"
    return f'{how} "{keyword.text}"'


def bid_text(bid: Bid, facts: dict[str, Any]) -> str:
    lines = [line.get("title") or "" for line in facts.get("boq") or [] if isinstance(line, dict)]
    return _squash(" ; ".join(filter(None, [bid.title, bid.category, *lines])))


def bid_items(bid: Bid, facts: dict[str, Any]) -> list[str]:
    """Every item the bid lists. GeM cuts a long title short, so longer line items are used instead."""
    title = _squash(bid.title or bid.category or "")
    listed = [item for part in _NEXT_ITEM.split(title) if (item := part.strip(" ,"))]
    boq = [_squash(line.get("title") or "") for line in facts.get("boq") or [] if isinstance(line, dict)]
    return max([item for item in boq if item], listed, key=len)


def score_bid(
    bid: Bid, facts: dict[str, Any], keywords: list[Keyword], profile: Profile, weights: Weights
) -> Score:
    text = bid_text(bid, facts)
    matched = [{"id": k.id, "text": k.text, "why": why} for k in keywords if (why := match_keyword(text, k))]
    ours, share = _category(bid_items(bid, facts), profile)
    checks = {
        "keyword": (
            ("unknown", "Items are not known")
            if not text
            else ("yes", ", ".join(m["text"] for m in matched))
            if matched
            else ("no", "No active keyword matches")
        ),
        "category": ours,
        "location": _location(bid, profile),
        "turnover": _at_least(profile.yearly_turnover, facts.get("minimum_turnover"), "turnover", True),
        "experience": _at_least(profile.experience_years, facts.get("experience_years"), "experience"),
        "eligibility": _oem(facts, profile),
        "delivery": _delivery(facts, profile),
        "emd": _emd(bid, facts, profile),
    }
    lines = [
        Line(
            key=key,
            name=CRITERIA[key][0],
            result=result,
            note=note,
            weight=getattr(weights, key),
            points=_points(getattr(weights, key), result, share),
        )
        for key, (result, note) in checks.items()
    ]
    total = sum(line.points for line in lines)
    level = "high" if total >= HIGH else "medium" if total >= MEDIUM else "low"
    return Score(total=total, level=level, matched=matched, lines=lines)


Check = tuple[str, str]


def _points(weight: int, result: str, share: Fraction) -> int:
    """All the points for "yes". "Partly" earns the share of the items that are ours, to the nearest point."""
    return weight if result == "yes" else int(weight * share + Fraction(1, 2)) if result == "partly" else 0


def _category(items: list[str], profile: Profile) -> tuple[Check, Fraction]:
    """How much of the bid is ours, so a long mixed list with one towel in it ranks below a towel bid."""
    if not profile.product_lines:
        return ("unknown", "Product lines are not entered in the company profile"), Fraction(0)
    if not items:
        return ("unknown", "Items are not known"), Fraction(0)
    names = [service[1] if (service := _SERVICE.match(item)) else item for item in items]
    found = [next((p for p in profile.product_lines if has_word(name, p)), None) for name in names]
    hits = [hit for hit in found if hit]
    if not hits:
        return ("no", "Not one of our product lines"), Fraction(0)
    ours = ", ".join(dict.fromkeys(hits))
    if len(hits) == len(items):
        return ("yes", ours), Fraction(1)
    return ("partly", f"{len(hits)} of the {len(items)} items: {ours}"), Fraction(len(hits), len(items))


def _location(bid: Bid, profile: Profile) -> Check:
    if not profile.states:
        return "unknown", "States we serve are not entered in the company profile"
    if not bid.state:
        return "unknown", "Delivery state is not known"
    served = bid.state.casefold() in {s.casefold() for s in profile.states}
    return ("yes" if served else "no"), bid.state


def rupees(amount: Decimal) -> str:
    """₹17,00,000: the last three digits, then groups of two."""
    whole, dot, part = f"{amount:f}".partition(".")
    head, tail = whole[:-3], whole[-3:]
    head = re.sub(r"(?<=\d)(?=(\d\d)+$)", ",", head)
    return "₹" + (f"{head},{tail}" if head else tail) + (dot + part if part.strip("0") else "")


def _at_least(ours: Any, needed: Any, what: str, money: bool = False) -> Check:
    if needed is None:
        return "unknown", f"The bid's {what} requirement is not known"
    if ours is None:
        return "unknown", f"Our {what} is not entered in the company profile"
    need, have = Decimal(str(needed)), Decimal(str(ours))
    text = [rupees(n) if money else f"{n:f}" for n in (need, have)]
    return ("yes" if have >= need else "no"), f"Needs {text[0]}, we have {text[1]}"


def _oem(facts: dict[str, Any], profile: Profile) -> Check:
    needed = facts.get("required_documents")
    if not needed:
        return "unknown", "Required documents are not known"
    if "oem authori" not in _squash(str(needed)):
        return "yes", "OEM authorisation is not asked for"
    if profile.has_oem_authorisation is None:
        return "unknown", "OEM authorisation is not entered in the company profile"
    return ("yes" if profile.has_oem_authorisation else "no"), "OEM authorisation is asked for"


def _delivery(facts: dict[str, Any], profile: Profile) -> Check:
    days = [
        int(d)
        for line in facts.get("boq") or []
        if isinstance(line, dict) and re.fullmatch(r"[0-9]{1,5}", d := str(line.get("delivery_days") or ""))
    ]
    if not days and (period := re.fullmatch(r"([0-9]{1,4}) days?", str(facts.get("delivery_period") or ""))):
        days = [int(period[1])]
    if not days:
        return "unknown", "Delivery time is not known"
    if profile.min_delivery_days is None:
        return "unknown", "Days we need to deliver are not entered in the company profile"
    return ("yes" if min(days) >= profile.min_delivery_days else "no"), f"{min(days)} days allowed"


def _emd(bid: Bid, facts: dict[str, Any], profile: Profile) -> Check:
    if bid.emd_amount == 0 or (bid.emd_amount is None and facts.get("emd_required") is False):
        return "yes", "No EMD"
    if bid.emd_amount is None:
        return "unknown", "EMD is not known"
    if profile.is_mse and facts.get("emd_exemption") is True:
        return "yes", "MSE exemption is available. Check the bid's exemption terms"
    if profile.max_emd is None:
        return "unknown", "Our EMD limit is not entered in the company profile"
    return ("yes" if bid.emd_amount <= profile.max_emd else "no"), f"EMD {rupees(bid.emd_amount)}"


# Tenders with nothing but our own products come first, even when missing terms keep their score low.
ONLY_OURS = func.coalesce(BidScore.lines.contains([{"key": "category", "result": "yes"}]), False)
OURS_FIRST = (ONLY_OURS.desc(), BidScore.total.desc().nulls_last(), Bid.closes_at.asc().nulls_last(), Bid.id)


# --- keeping saved scores current -------------------------------------------------------------------


def get_scoring(db: Session, company_id: int) -> tuple[Profile, Weights]:
    row = db.scalar(select(ScoringSettings).where(ScoringSettings.company_id == company_id))
    return (
        Profile.model_validate(row.profile if row else {}),
        Weights.model_validate(row.weights if row else {}),
    )


def _facts_changed_at() -> Any:
    return (
        select(func.max(BidSourceDetails.updated_at))
        .where(BidSourceDetails.bid_id == Bid.id)
        .correlate(Bid)
        .scalar_subquery()
    )


def _needs_score() -> ColumnElement[bool]:
    # Compares what was scored with what is there now, so an edit saved during scoring is not missed.
    return or_(
        BidScore.bid_id.is_(None),
        BidScore.stale,
        BidScore.version_no != Bid.version_no,
        BidScore.facts_at.is_distinct_from(_facts_changed_at()),
    )


def is_pending(db: Session, company_id: int) -> bool:
    query = select(Bid.id).outerjoin(BidScore, BidScore.bid_id == Bid.id)
    query = query.where(Bid.company_id == company_id, not_hidden(), _needs_score())
    return db.scalar(query.limit(1)) is not None


def _lock(db: Session, company_id: int) -> None:
    db.execute(select(func.pg_advisory_xact_lock(727002, company_id)))


def rules_changed(db: Session, company_id: int) -> None:
    """Mark every score as out of date and queue the work. The caller commits."""
    _lock(db, company_id)
    db.execute(update(BidScore).where(BidScore.company_id == company_id).values(stale=True))
    jobs.enqueue(db, "rescore", {}, dedupe_key="rescore")


def rescore(db: Session) -> int:
    """Score every bid whose terms, details or rules changed since its last score."""
    done, after = 0, 0
    while True:
        rows = db.execute(
            select(Bid, _facts_changed_at())
            .outerjoin(BidScore, BidScore.bid_id == Bid.id)
            .where(Bid.id > after, not_hidden(), _needs_score())
            .order_by(Bid.id)
            .limit(BATCH)
        ).all()
        if not rows:
            return done
        after = rows[-1][0].id
        _score_batch(db, rows)
        done += len(rows)
        db.commit()
        db.expunge_all()


def _score_batch(db: Session, rows: Any) -> None:
    rules = {}
    for company_id in sorted({bid.company_id for bid, _ in rows}):
        # Rules cannot change between reading them here and saving the scores.
        _lock(db, company_id)
        keywords = db.scalars(
            select(Keyword).where(Keyword.company_id == company_id, Keyword.enabled).order_by(Keyword.id)
        ).all()
        rules[company_id] = (list(keywords), *get_scoring(db, company_id))
    facts: dict[int, dict[str, Any]] = {}
    details = db.scalars(
        select(BidSourceDetails).where(BidSourceDetails.bid_id.in_([bid.id for bid, _ in rows]))
    ).all()
    for source in reversed(SOURCE_ORDER):  # the most trusted source is applied last
        for row in details:
            if row.source == source:
                facts[row.bid_id] = {**facts.get(row.bid_id, {}), **proven(row)}
    values = []
    for bid, facts_at in rows:
        score = score_bid(bid, facts.get(bid.id, {}), *rules[bid.company_id])
        values.append(_row(bid, facts_at, score))
    statement = insert(BidScore).values(values)
    updates = {c: statement.excluded[c] for c in values[0] if c != "bid_id"}
    db.execute(statement.on_conflict_do_update(index_elements=["bid_id"], set_=updates))


def _row(bid: Bid, facts_at: datetime | None, score: Score) -> dict[str, Any]:
    return {
        "bid_id": bid.id,
        "company_id": bid.company_id,
        "total": score.total,
        "level": score.level,
        "matched": score.matched,
        "lines": [line.model_dump() for line in score.lines],
        "version_no": bid.version_no,
        "facts_at": facts_at,
        "stale": False,
        "computed_at": utcnow(),
    }


def save_scoring(db: Session, company_id: int, profile: Profile, weights: Weights) -> None:
    values = {"profile": profile.model_dump(mode="json"), "weights": weights.model_dump()}
    statement = insert(ScoringSettings).values(company_id=company_id, **values)
    db.execute(statement.on_conflict_do_update(index_elements=["company_id"], set_=values))
    rules_changed(db, company_id)

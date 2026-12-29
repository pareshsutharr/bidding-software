"""After the rate is approved: what to submit, what was submitted, and what came of it.

A person submits on GeM and enters the OTP there. Nothing here asks for a GeM login, password or OTP.
"""

import io
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import AfterValidator, AwareDatetime, BaseModel, Field, field_validator, model_validator
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from app import workflow
from app.alerts import Kind, notify, people_with
from app.bids import lock_bid, not_hidden
from app.catalogue import lines_of
from app.db import get_db, utcnow
from app.errors import AppError, Conflict, NotFound
from app.models import AuditEvent, Bid, BidBidder, BidResult, Clarification, RateVersion, Submission, User
from app.pdfs import inspect
from app.permissions import Permission
from app.pricing import money
from app.results import (
    DISQUALIFIED_REASONS,
    FINISHED,
    HAS_BIDDERS,
    LOSS_REASONS,
    bidders_of,
    gap_percent,
    ours,
    save_past_prices,
    warnings,
)
from app.routes.catalogue import tidy
from app.routes.documents import read_upload, uploaded
from app.routes.pricing import Rate, _bid, _log
from app.routes.requirements import PackageOut, _packages
from app.security import require
from app.sources.manual import IST
from app.storage import get_storage, store_original
from app.timezone import only_date_known
from app.workflow import Status

router = APIRouter(prefix="/api", tags=["submissions"])
Viewer = Annotated[User, Depends(require(Permission.VIEW_BIDS))]
Worker = Annotated[User, Depends(require(Permission.WORK_BIDS))]
Db = Annotated[Session, Depends(get_db)]
WAITING = (Status.SUBMITTED, Status.TECHNICAL_EVALUATION, Status.FINANCIAL_EVALUATION)
Total = Annotated[Rate, AfterValidator(money)]  # always two decimals
CLOCK_SLACK = timedelta(minutes=5)


def _tell(
    db: Session, bid: Bid, message: str, actor: User, kind: Kind = Kind.UPDATE, tab: str = "results"
) -> None:
    """The owner and everyone who decides on bids."""
    people = {*people_with(db, bid.company_id, Permission.DECIDE_BIDS), bid.owner_id} - {actor.id}
    text, link = f"{bid.bid_number}: {message}", f"/bids/{bid.id}?tab={tab}"
    notify(db, bid.company_id, people, kind, text, bid=bid, link=link)


# --- the final screen, and the record of the submission ---------------------------------------------


class Check(BaseModel):
    tab: str | None  # where to put it right
    label: str
    ok: bool


class Product(BaseModel):
    title: str
    product: str | None
    code: str | None
    gem_id: str | None
    quantity: Decimal | None
    unit: str | None
    rate: str | None
    amount: str | None
    differences: list[str]


class SubmissionOut(BaseModel):
    submitted_at: datetime
    reference: str
    total: Decimal
    approved_total: Decimal
    note: str | None
    package_version: int | None
    rate_version: int
    not_ready: list[str]
    acknowledgement: str | None  # its file name
    recorded_by: str
    recorded_at: datetime


class SubmittedElsewhere(BaseModel):
    """Marked as submitted in the app used before this one, which kept no reference, price or papers."""

    app: str
    by: str | None
    at: datetime


class SubmitOut(BaseModel):
    checks: list[Check]
    blocked: str | None  # why a submission cannot be recorded now
    package: PackageOut | None
    products: list[Product]
    total: Decimal | None  # the approved total
    record: SubmissionOut | None
    elsewhere: SubmittedElsewhere | None


def _submission(db: Session, bid_id: int) -> Submission | None:
    return db.scalar(select(Submission).where(Submission.bid_id == bid_id))


def _approved_rate(db: Session, bid: Bid) -> RateVersion | None:
    if bid.rate_approved_at is None:
        return None
    latest = db.scalar(
        select(RateVersion)
        .where(RateVersion.bid_id == bid.id)
        .order_by(RateVersion.version_no.desc())
        .limit(1)
    )
    return latest if latest and latest.decision == "approved" else None


def _why_not(bid: Bid, rate: RateVersion | None) -> str | None:
    if bid.status not in workflow.RULES["record_submission"].moves:
        return "A submission is recorded once the bid is ready to submit."
    if rate is None:
        return "No rate was approved for this bid, so a submission cannot be recorded."
    return None


def _checks(bid: Bid, package: PackageOut | None, rate: RateVersion | None) -> list[Check]:
    fresh = bid.documents_ready_at is not None and package is not None and package.current
    now = utcnow()
    return [
        Check(
            tab="package",
            label=f"Submission package version {package.version_no} is up to date"
            if package and fresh
            else "The submission package is not up to date"
            if package
            else "There is no submission package",
            ok=fresh,
        ),
        Check(
            tab="catalogue",
            label="A product is confirmed for every item"
            if bid.catalogue_ready_at
            else "The products are not confirmed",
            ok=bid.catalogue_ready_at is not None,
        ),
        Check(
            tab="rate",
            label="The rate is approved" if rate else "The rate is not approved",
            ok=rate is not None,
        ),
        Check(
            tab=None if not bid.changed_since_approval else "versions",
            label="The buyer changed an important term after approval"
            if bid.changed_since_approval
            else "No important term changed since approval",
            ok=not bid.changed_since_approval,
        ),
        Check(
            tab=None,
            label="The closing time is not known. Check it on GeM"
            if bid.closes_at is None
            else "The closing date has not passed, but its time is not known. Check it on GeM"
            if bid.closes_at > now and only_date_known(bid.closes_at)
            else "The bid is still open"
            if bid.closes_at > now
            else "The closing time has passed",
            ok=bid.closes_at is not None and bid.closes_at > now,
        ),
    ]


def _elsewhere(db: Session, bid: Bid) -> SubmittedElsewhere | None:
    if bid.submission_recorded_at is None:
        return None
    query = select(AuditEvent.details).where(
        AuditEvent.bid_id == bid.id, AuditEvent.action == workflow.TAKEN_OVER
    )
    found = db.scalar(query.order_by(AuditEvent.id.desc()).limit(1)) or {}
    return SubmittedElsewhere(
        app=found.get("app", "another app"), by=found.get("by"), at=bid.submission_recorded_at
    )


def _submit_out(db: Session, bid: Bid) -> SubmitOut:
    record = _submission(db, bid.id)
    elsewhere = None if record else _elsewhere(db, bid)
    rate = record.rate_version if record else _approved_rate(db, bid)
    packages = _packages(db, bid).items
    if record:
        package = next((p for p in packages if p.id == record.package_id), None)
    else:
        package = packages[0] if packages else None
    rated = {r["line_id"]: r for r in rate.lines} if rate else {}
    return SubmitOut(
        checks=[] if record or elsewhere else _checks(bid, package, rate),
        blocked=None if record or elsewhere else _why_not(bid, rate),
        elsewhere=elsewhere,
        package=package,
        products=[
            Product(
                title=ln.title,
                product=ln.item.name if ln.item else None,
                code=ln.item.code if ln.item else None,
                gem_id=ln.item.gem_id if ln.item else None,
                quantity=ln.quantity,
                unit=ln.unit,
                rate=rated.get(ln.id, {}).get("rate"),
                amount=rated.get(ln.id, {}).get("amount"),
                differences=[
                    c["name"] for c in ln.comparison or [] if c["result"] in ("deviates", "unknown")
                ],
            )
            for ln in lines_of(db, bid.id)
        ],
        total=rate.total if rate else None,
        record=SubmissionOut(
            **{k: getattr(record, k) for k in ("submitted_at", "reference", "total", "note", "recorded_at")},
            approved_total=record.rate_version.total,
            package_version=record.package.version_no if record.package else None,
            rate_version=record.rate_version.version_no,
            not_ready=record.not_ready,
            acknowledgement=record.acknowledgement.filename if record.acknowledgement else None,
            recorded_by=record.recorder.name,
        )
        if record
        else None,
    )


@router.get("/bids/{bid_id}/submission")
def get_submission(bid_id: int, user: Viewer, db: Db) -> SubmitOut:
    return _submit_out(db, _bid(db, user, bid_id))


class SubmissionIn(BaseModel):
    submitted_at: AwareDatetime
    reference: str = Field(min_length=3, max_length=120)
    total: Total
    note: str | None = Field(None, max_length=2000)

    _tidy = field_validator("reference", "note", mode="before")(tidy)


def _check_facts(bid: Bid, body: SubmissionIn, rate: RateVersion) -> None:
    if body.submitted_at > utcnow() + CLOCK_SLACK:
        raise AppError("The submission time is in the future.")
    if bid.published_at and body.submitted_at < bid.published_at:
        raise AppError("The submission time is before the bid was published.")
    if bid.closes_at and body.submitted_at > bid.closes_at:
        raise AppError(
            "The submission time is after the closing time saved here. "
            "If GeM extended the bid, correct the closing time with Edit details first."
        )
    if body.total != rate.total and not body.note:
        raise AppError("The total is not the approved total. Write in the note why it is different.")


def _details(row: Submission) -> dict[str, str]:
    return {"reference": row.reference, "submitted_at": row.submitted_at.isoformat(), "total": str(row.total)}


@router.post("/bids/{bid_id}/submission", status_code=201)
def record_submission(bid_id: int, body: SubmissionIn, user: Worker, db: Db) -> SubmitOut:
    """A person submitted this bid on GeM. Keep when, under which reference and exactly what."""
    bid = lock_bid(db, user.company_id, bid_id)
    rate = _approved_rate(db, bid)
    blocked = _why_not(bid, rate)
    if blocked or rate is None or bid.rate_approved_at is None:
        raise Conflict(blocked or "No approved rate yet.")
    _check_facts(bid, body, rate)
    packages = _packages(db, bid).items
    package = packages[0] if packages else None
    not_ready = [c.label for c in _checks(bid, package, rate) if not c.ok and c.tab]
    if body.submitted_at < bid.rate_approved_at.replace(second=0, microsecond=0):
        not_ready.append("It was submitted before the rate was approved")
    row = Submission(
        company_id=bid.company_id,
        bid_id=bid.id,
        package_id=package.id if package else None,
        rate_version_id=rate.id,
        not_ready=not_ready,
        recorded_by=user.id,
        **body.model_dump(),
    )
    db.add(row)
    bid.submission_recorded_at = utcnow()
    _log(
        db, user, bid, "submission.recorded", body.note, **_details(row), rate_version=rate.version_no,
        package_version=package.version_no if package else None, not_ready=not_ready,
    )  # fmt: skip
    workflow.transition(db, bid, "record_submission", user)
    text = "submitted on GeM" + ("." if body.total == rate.total else ", but not at the approved total.")
    _tell(db, bid, text, user, tab="submit")
    db.commit()
    return _submit_out(db, bid)


class CorrectionIn(SubmissionIn):
    reason: str = Field(min_length=3, max_length=2000)

    _tidy_reason = field_validator("reason", mode="before")(tidy)


def _recorded(db: Session, bid: Bid) -> Submission:
    row = _submission(db, bid.id)
    if row is None:
        raise Conflict("No submission is recorded for this bid.")
    return row


@router.put("/bids/{bid_id}/submission")
def correct_submission(bid_id: int, body: CorrectionIn, user: Worker, db: Db) -> SubmitOut:
    """Put a typing mistake right. The old values stay in the history."""
    bid = lock_bid(db, user.company_id, bid_id)
    row = _recorded(db, bid)
    if bid.status in FINISHED:
        raise Conflict("The result is recorded. A manager must first open it again to correct this.")
    _check_facts(bid, body, row.rate_version)
    old = _details(row)
    for key, value in body.model_dump(exclude={"reason"}).items():
        setattr(row, key, value)
    _log(db, user, bid, "submission.corrected", body.reason, old=old, new=_details(row))
    if body.total != row.rate_version.total and old["total"] != str(row.total):
        _tell(db, bid, "the submitted total was corrected and is not the approved total.", user, tab="submit")
    db.commit()
    return _submit_out(db, bid)


@router.post("/bids/{bid_id}/submission/acknowledgement", status_code=201)
async def add_acknowledgement(bid_id: int, request: Request, user: Worker, db: Db) -> SubmitOut:
    def save(file: UploadFile) -> SubmitOut:
        filename, data = read_upload(file)
        content_type, _ = inspect(data)
        stored = store_original(db, user, filename, content_type, io.BytesIO(data))
        bid = lock_bid(db, user.company_id, bid_id)
        row = _recorded(db, bid)
        before = row.acknowledgement.filename if row.acknowledgement else None
        row.acknowledgement = stored
        _log(db, user, bid, "submission.acknowledgement", filename=filename, replaced=before)
        db.commit()
        return _submit_out(db, bid)

    async with uploaded(request) as files:
        return await run_in_threadpool(save, files[0])


@router.get("/bids/{bid_id}/submission/acknowledgement/link")
def acknowledgement_link(bid_id: int, user: Viewer, db: Db) -> dict[str, str]:
    row = _submission(db, _bid(db, user, bid_id).id)
    if row is None or row.acknowledgement is None:
        raise NotFound("No acknowledgement has been added.")
    return {"url": get_storage().link(row.acknowledgement)}


# --- evaluation and the final result ----------------------------------------------------------------


class BidderIn(BaseModel):
    name: str = Field(min_length=2, max_length=300)
    qualified: bool | None = None
    total: Total | None = None
    rank: int | None = Field(None, ge=1, le=500)

    _tidy = field_validator("name", mode="before")(tidy)

    @model_validator(mode="after")
    def only_qualified_are_ranked(self) -> "BidderIn":
        if self.rank is not None and self.qualified is False:
            raise ValueError(f"{self.name} was disqualified, so it has no rank")
        return self


class OurPlace(BaseModel):
    total: Total | None = None
    rank: int | None = Field(None, ge=1, le=500)


class BiddersIn(BaseModel):
    ours: OurPlace
    others: list[BidderIn] = Field(max_length=300)

    @model_validator(mode="after")
    def names_differ(self) -> "BiddersIn":
        names = [b.name.casefold() for b in self.others]
        if len(set(names)) != len(names):
            raise ValueError("The same bidder is in the list twice")
        return self


class BidderOut(BaseModel):
    model_config = {"from_attributes": True}
    name: str
    is_us: bool
    qualified: bool | None
    total: Decimal | None
    rank: int | None


class ClarificationOut(BaseModel):
    model_config = {"from_attributes": True}
    id: int
    question: str
    due_at: datetime
    answered_at: datetime | None
    answer: str | None


class ResultOut(BaseModel):
    qualified: bool | None
    technical_on: date | None
    technical_reason: str | None
    technical_note: str | None
    outcome: Literal["won", "lost"] | None
    result_on: date | None
    loss_reason: str | None
    result_note: str | None
    order_value: Decimal | None
    submitted_total: Decimal | None
    bidders: list[BidderOut]
    our_rank: int | None
    gap_percent: Decimal | None
    warnings: list[str]
    clarifications: list[ClarificationOut]
    disqualified_reasons: dict[str, str]
    loss_reasons: dict[str, str]


def _result_out(db: Session, bid: Bid) -> ResultOut:
    row = db.get(BidResult, bid.id)
    submission = _submission(db, bid.id)
    bidders = bidders_of(db, [bid.id])[bid.id]
    us = ours(bidders)
    asked = select(Clarification).where(Clarification.bid_id == bid.id)
    asked = asked.order_by(Clarification.answered_at.is_not(None), Clarification.due_at, Clarification.id)

    def reason(key: str | None, names: dict[str, str]) -> str | None:
        return names[key] if key else None

    return ResultOut(
        qualified=row.qualified if row else None,
        technical_on=row.technical_on if row else None,
        technical_reason=reason(row.technical_reason, DISQUALIFIED_REASONS) if row else None,
        technical_note=row.technical_note if row else None,
        outcome=bid.status.lower() if bid.status in (Status.WON, Status.LOST) else None,  # type: ignore[arg-type]
        result_on=row.result_on if row else None,
        loss_reason=reason(row.loss_reason, LOSS_REASONS) if row else None,
        result_note=row.result_note if row else None,
        order_value=row.order_value if row else None,
        submitted_total=submission.total if submission else None,
        bidders=[BidderOut.model_validate(b) for b in bidders],
        our_rank=us.rank if us else None,
        gap_percent=gap_percent(bidders),
        warnings=warnings(bid.status, bidders),
        clarifications=[ClarificationOut.model_validate(c) for c in db.scalars(asked)],
        disqualified_reasons=DISQUALIFIED_REASONS,
        loss_reasons=LOSS_REASONS,
    )


@router.get("/bids/{bid_id}/result")
def get_result(bid_id: int, user: Viewer, db: Db) -> ResultOut:
    return _result_out(db, _bid(db, user, bid_id))


def _result_row(db: Session, bid: Bid) -> BidResult:
    row = db.get(BidResult, bid.id)
    if row is None:
        row = BidResult(bid_id=bid.id, company_id=bid.company_id)
        db.add(row)
    return row


def _day(db: Session, bid: Bid, day: date, after: date | None = None) -> date:
    """A result date can be neither in the future nor before the step that came first."""
    submission = _submission(db, bid.id)
    if day > utcnow().astimezone(IST).date():
        raise AppError("The date is in the future.")
    if submission and day < submission.submitted_at.astimezone(IST).date():
        raise AppError("The date is before the bid was submitted.")
    if after and day < after:
        raise AppError("The date is before the technical evaluation was finished.")
    return day


def _why(key: str, names: dict[str, str], note: str | None) -> str:
    if key not in names:
        raise AppError("Choose a reason from the list.")
    if key == "other" and not note:
        raise AppError("Write the reason in the note.")
    return f"{names[key]}: {note}" if note else names[key]


class TechnicalIn(BaseModel):
    qualified: bool
    decided_on: date
    reason: str | None = Field(None, max_length=30)
    note: str | None = Field(None, max_length=2000)

    _tidy = field_validator("note", mode="before")(tidy)


@router.post("/bids/{bid_id}/result/technical")
def technical_result(bid_id: int, body: TechnicalIn, user: Worker, db: Db) -> ResultOut:
    bid = lock_bid(db, user.company_id, bid_id)
    if bid.status not in (Status.SUBMITTED, Status.TECHNICAL_EVALUATION):
        raise Conflict("The technical result is recorded after the bid is submitted, and only once.")
    day = _day(db, bid, body.decided_on)
    if not body.qualified and not body.reason:
        raise AppError("Choose why the bid was disqualified.")
    why = body.note if body.qualified else _why(body.reason or "", DISQUALIFIED_REASONS, body.note)
    if bid.status == Status.SUBMITTED:
        workflow.transition(db, bid, "start_technical", user)
    row = _result_row(db, bid)
    row.qualified, row.technical_on, row.technical_note = body.qualified, day, body.note
    row.technical_reason = None if body.qualified else body.reason
    workflow.transition(db, bid, "qualify" if body.qualified else "disqualify", user, why)
    _tell(db, bid, f"technically {'qualified' if body.qualified else 'disqualified'}.", user)
    _learn(db, bid, user)
    db.commit()
    return _result_out(db, bid)


def _learn(db: Session, bid: Bid, user: User) -> None:
    db.flush()
    save_past_prices(db, bid, user.id)


@router.put("/bids/{bid_id}/result/bidders")
def save_bidders(bid_id: int, body: BiddersIn, user: Worker, db: Db) -> ResultOut:
    """The result as GeM shows it. Prices of other bidders are entered only after GeM published them."""
    bid = lock_bid(db, user.company_id, bid_id)
    if bid.status not in HAS_BIDDERS:
        raise Conflict("Bidders and prices are entered after the technical result.")
    out = bid.status == Status.DISQUALIFIED
    if out and body.ours.rank is not None:
        raise AppError("We were disqualified in this bid, so we have no rank.")
    db.execute(delete(BidBidder).where(BidBidder.bid_id == bid.id))
    common = {"company_id": bid.company_id, "bid_id": bid.id}
    db.add(BidBidder(name="Our company", is_us=True, qualified=not out, **common, **body.ours.model_dump()))
    for other in body.others:
        # GeM ranks only qualified bidders, so a rank says the bidder qualified.
        qualified = True if other.rank is not None else other.qualified
        db.add(BidBidder(is_us=False, **common, **other.model_dump() | {"qualified": qualified}))
    saved = [{"name": "Our company", **body.ours.model_dump()}, *(b.model_dump() for b in body.others)]
    _log(
        db, user, bid, "result.bidders", bidders=len(saved), rank=body.ours.rank,
        list=[{**b, "total": str(b["total"]) if b["total"] is not None else None} for b in saved],
    )  # fmt: skip
    _learn(db, bid, user)
    db.commit()
    return _result_out(db, bid)


class FinalIn(BaseModel):
    won: bool
    decided_on: date
    reason: str | None = Field(None, max_length=30)
    note: str | None = Field(None, max_length=2000)
    order_value: Total | None = None

    _tidy = field_validator("note", mode="before")(tidy)


@router.post("/bids/{bid_id}/result/final")
def final_result(bid_id: int, body: FinalIn, user: Worker, db: Db) -> ResultOut:
    """A person says whether we won. The app never works this out from prices."""
    bid = lock_bid(db, user.company_id, bid_id)
    if bid.status != Status.FINANCIAL_EVALUATION:
        raise Conflict("The final result is recorded once, after the bid is technically qualified.")
    row = _result_row(db, bid)
    day = _day(db, bid, body.decided_on, row.technical_on)
    us = ours(bidders_of(db, [bid.id])[bid.id])
    if us and us.rank and (us.rank == 1) != body.won and not body.note:
        raise AppError(
            f"We were L{us.rank}. Write in the note why the bid was {'won' if body.won else 'lost'} anyway."
        )
    if not body.won and not body.reason:
        raise AppError("Choose why the bid was lost.")
    why = body.note if body.won else _why(body.reason or "", LOSS_REASONS, body.note)
    row.result_on, row.result_note = day, body.note
    row.loss_reason = None if body.won else body.reason
    row.order_value = body.order_value if body.won else None
    workflow.transition(db, bid, "win" if body.won else "lose", user, why)
    _tell(db, bid, "we won this bid." if body.won else "we did not win this bid.", user)
    _learn(db, bid, user)
    db.commit()
    return _result_out(db, bid)


# --- clarifications ---------------------------------------------------------------------------------


class ClarificationIn(BaseModel):
    question: str = Field(min_length=3, max_length=5000)
    due_at: AwareDatetime

    _tidy = field_validator("question", mode="before")(tidy)


@router.post("/bids/{bid_id}/clarifications", status_code=201)
def add_clarification(bid_id: int, body: ClarificationIn, user: Worker, db: Db) -> ResultOut:
    bid = lock_bid(db, user.company_id, bid_id)
    if bid.status not in WAITING:
        raise Conflict("Clarifications are recorded while the bid is being evaluated.")
    db.add(Clarification(company_id=bid.company_id, bid_id=bid.id, created_by=user.id, **body.model_dump()))
    when = body.due_at.astimezone(IST).strftime("%d %b %Y, %H:%M IST")
    _log(db, user, bid, "clarification.added", question=body.question, due_at=body.due_at.isoformat())
    _tell(db, bid, f"the buyer has a question. Answer by {when}.", user, Kind.QUESTION)
    db.commit()
    return _result_out(db, bid)


def _own_clarification(db: Session, user: User, row_id: int) -> tuple[Clarification, Bid]:
    query = select(Clarification).where(
        Clarification.id == row_id, Clarification.company_id == user.company_id
    )
    row = db.scalar(query)
    if row is None:
        raise NotFound("Clarification not found.")
    bid = lock_bid(db, user.company_id, row.bid_id)
    db.refresh(row)
    return row, bid


@router.put("/clarifications/{row_id}")
def change_clarification(row_id: int, body: ClarificationIn, user: Worker, db: Db) -> ResultOut:
    row, bid = _own_clarification(db, user, row_id)
    old = {"question": row.question, "due_at": row.due_at.isoformat()}
    row.question, row.due_at = body.question, body.due_at
    _log(
        db, user, bid, "clarification.changed", old=old, question=row.question,
        due_at=row.due_at.isoformat(),
    )  # fmt: skip
    db.commit()
    return _result_out(db, bid)


class AnswerIn(BaseModel):
    answered: bool
    answer: str | None = Field(None, max_length=5000)

    _tidy = field_validator("answer", mode="before")(tidy)


@router.put("/clarifications/{row_id}/answer")
def answer_clarification(row_id: int, body: AnswerIn, user: Worker, db: Db) -> ResultOut:
    """A person answered on GeM and says so here."""
    row, bid = _own_clarification(db, user, row_id)
    if (row.answered_at is not None) == body.answered:
        raise Conflict("Someone else has already changed this. Refresh to see it.")
    row.answered_at = utcnow() if body.answered else None
    row.answer = body.answer if body.answered else None
    action = "clarification.answered" if body.answered else "clarification.reopened"
    _log(db, user, bid, action, body.answer, question=row.question)
    db.commit()
    return _result_out(db, bid)


# --- lists across bids ------------------------------------------------------------------------------

STAGES = {
    "ready": (Status.READY_TO_SUBMIT,),
    "waiting": WAITING,
    "finished": FINISHED,
}


class SubmissionRow(BaseModel):
    bid_id: int
    bid_number: str
    title: str | None
    organisation: str | None
    status: str
    closes_at: datetime | None
    is_mock: bool
    submitted_at: datetime | None
    marked_at: datetime | None  # submitted before this app was used, so only when it was marked is known
    reference: str | None
    total: Decimal | None
    has_acknowledgement: bool
    question_due: datetime | None  # the soonest unanswered clarification
    decided_on: date | None
    reason: str | None
    our_rank: int | None
    gap_percent: Decimal | None


class SubmissionPage(BaseModel):
    items: list[SubmissionRow]
    total: int
    counts: dict[str, int]


@router.get("/submissions")
def all_submissions(
    user: Viewer,
    db: Db,
    stage: Literal["ready", "waiting", "finished"] = "waiting",
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 50,
) -> SubmissionPage:
    mine = (Bid.company_id == user.company_id, not_hidden())
    by_status: dict[str, int] = dict(
        db.execute(select(Bid.status, func.count()).where(*mine).group_by(Bid.status)).all()  # type: ignore[arg-type]
    )
    counts = {name: sum(by_status.get(s, 0) for s in group) for name, group in STAGES.items()}
    question = (
        select(func.min(Clarification.due_at))
        .where(Clarification.bid_id == Bid.id, Clarification.answered_at.is_(None))
        .scalar_subquery()
    )
    decided = func.coalesce(BidResult.result_on, BidResult.technical_on)
    order: dict[str, Any] = {
        "ready": Bid.closes_at.asc().nulls_last(),
        "waiting": func.coalesce(Submission.submitted_at, Bid.submission_recorded_at).asc(),
        "finished": decided.desc().nulls_last(),
    }
    rows = db.execute(
        select(Bid, Submission, BidResult, question)
        .outerjoin(Submission, Submission.bid_id == Bid.id)
        .outerjoin(BidResult, BidResult.bid_id == Bid.id)
        .where(*mine, Bid.status.in_(STAGES[stage]))
        .order_by(order[stage], Bid.id.desc())
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).all()
    bidders = bidders_of(db, [b.id for b, *_ in rows])
    return SubmissionPage(
        items=[_row(b, s, r, due, bidders[b.id]) for b, s, r, due in rows],
        total=counts[stage],
        counts=counts,
    )


def _row(
    bid: Bid,
    sent: Submission | None,
    result: BidResult | None,
    due: datetime | None,
    bidders: list[BidBidder],
) -> SubmissionRow:
    us = ours(bidders)
    reason = None
    if result and result.loss_reason:
        reason = LOSS_REASONS[result.loss_reason]
    elif result and result.technical_reason:
        reason = DISQUALIFIED_REASONS[result.technical_reason]
    return SubmissionRow(
        bid_id=bid.id,
        **{
            k: getattr(bid, k)
            for k in ("bid_number", "title", "organisation", "status", "closes_at", "is_mock")
        },
        submitted_at=sent.submitted_at if sent else None,
        marked_at=None if sent else bid.submission_recorded_at,
        reference=sent.reference if sent else None,
        total=sent.total if sent else None,
        has_acknowledgement=bool(sent and sent.acknowledgement_id),
        question_due=due if bid.status in WAITING else None,
        decided_on=(result.result_on or result.technical_on) if result and bid.status in FINISHED else None,
        reason=reason,
        our_rank=us.rank if us else None,
        gap_percent=gap_percent(bidders),
    )


class DeadlineOut(BaseModel):
    bid_id: int
    bid_number: str
    title: str | None
    is_mock: bool
    kind: Literal["submit", "clarification"]
    due_at: datetime
    owner: str | None


class DeadlinesOut(BaseModel):
    items: list[DeadlineOut]
    total: int


@router.get("/deadlines")
def deadlines(user: Viewer, db: Db, days: Annotated[int, Query(ge=1, le=60)] = 7) -> DeadlinesOut:
    """Bids to submit, and clarifications to answer, soonest first. A late answer stays on the list."""
    until = utcnow() + timedelta(days=days)
    owner = select(User.name).where(User.id == Bid.owner_id).scalar_subquery()
    mine = (Bid.company_id == user.company_id, not_hidden())
    to_submit = select(Bid, Bid.closes_at, owner).where(
        *mine, Bid.status.in_(workflow.CAN_BE_MISSED), Bid.closes_at.between(utcnow(), until)
    )
    to_answer = (
        select(Bid, Clarification.due_at, owner)
        .join(Clarification, Clarification.bid_id == Bid.id)
        .where(
            *mine,
            Bid.status.in_(WAITING),
            Clarification.answered_at.is_(None),
            Clarification.due_at <= until,
        )
    )
    found = [("submit", *r) for r in db.execute(to_submit)]
    found += [("clarification", *r) for r in db.execute(to_answer)]
    found.sort(key=lambda r: (r[2], r[1].id))
    return DeadlinesOut(
        items=[
            DeadlineOut(
                bid_id=b.id,
                bid_number=b.bid_number,
                title=b.title,
                is_mock=b.is_mock,
                kind=kind,
                due_at=due,
                owner=name,
            )
            for kind, b, due, name in found[:15]
        ],
        total=len(found),
    )

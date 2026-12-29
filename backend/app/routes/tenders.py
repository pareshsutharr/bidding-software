"""Keywords, scoring rules, the dashboard counts and the company-wide activity log."""

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, joinedload

from app import audit, scoring
from app.bids import not_hidden
from app.db import get_db
from app.errors import Conflict, NotFound
from app.models import AuditEvent, Bid, BidScore, Keyword, User
from app.permissions import Permission, permissions_for
from app.routes.bids import VIEWS, BidRow
from app.security import require
from app.workflow import TAKEN_OVER, Status

router = APIRouter(prefix="/api", tags=["tenders"])
Viewer = Annotated[User, Depends(require(Permission.VIEW_BIDS))]
Worker = Annotated[User, Depends(require(Permission.WORK_BIDS))]
Admin = Annotated[User, Depends(require(Permission.MANAGE_SETTINGS))]
Db = Annotated[Session, Depends(get_db)]
MAX_KEYWORDS = 200


class KeywordIn(BaseModel):
    text: str = Field(min_length=2, max_length=100)
    category: str | None = Field(None, max_length=80)
    match: Literal["contains", "exact"] = "contains"
    exclude: list[Annotated[str, Field(max_length=100)]] = Field(default_factory=list, max_length=50)
    enabled: bool = True

    @field_validator("text", "category", mode="before")
    @classmethod
    def tidy_text(cls, value: Any) -> Any:
        return (" ".join(value.split()) or None) if isinstance(value, str) else value

    @field_validator("exclude")
    @classmethod
    def tidy_list(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(" ".join(v.split()) for v in value if v.strip()))


class KeywordOut(KeywordIn):
    model_config = ConfigDict(from_attributes=True)
    id: int
    bids: int = 0


class KeywordList(BaseModel):
    items: list[KeywordOut]
    scoring_pending: bool


@router.get("/keywords")
def list_keywords(user: Viewer, db: Db) -> KeywordList:
    # Asked before counting: if scoring ends in between, the page only asks once more.
    pending = scoring.is_pending(db, user.company_id)
    keywords = db.scalars(
        select(Keyword).where(Keyword.company_id == user.company_id).order_by(Keyword.id)
    ).all()
    hit = func.jsonb_array_elements(BidScore.matched).column_valued("hit", joins_implicitly=True)
    keyword_id = hit.op("->>")("id")
    counts = dict(
        db.execute(
            select(keyword_id, func.count())
            .select_from(BidScore)
            .join(Bid, Bid.id == BidScore.bid_id)
            .where(Bid.company_id == user.company_id, not_hidden())
            .group_by(keyword_id)
        ).all()
    )
    return KeywordList(
        items=[
            KeywordOut.model_validate(k).model_copy(update={"bids": counts.get(str(k.id), 0)})
            for k in keywords
        ],
        scoring_pending=pending,
    )


def _keyword(db: Session, user: User, keyword_id: int) -> Keyword:
    keyword = db.scalar(
        select(Keyword).where(Keyword.id == keyword_id, Keyword.company_id == user.company_id)
    )
    if keyword is None:
        raise NotFound("Keyword not found.")
    return keyword


def _log(db: Session, user: User, action: str, details: dict[str, Any]) -> None:
    audit.record(db, company_id=user.company_id, actor_id=user.id, action=action, details=details)


@router.post("/keywords", status_code=201)
def add_keyword(body: KeywordIn, user: Worker, db: Db) -> KeywordOut:
    count = select(func.count()).select_from(Keyword).where(Keyword.company_id == user.company_id)
    if (db.scalar(count) or 0) >= MAX_KEYWORDS:
        raise Conflict(f"You can have at most {MAX_KEYWORDS} keywords.")
    keyword = Keyword(company_id=user.company_id, **body.model_dump())
    db.add(keyword)
    db.flush()
    _log(db, user, "keyword.added", body.model_dump())
    scoring.rules_changed(db, user.company_id)
    db.commit()
    return KeywordOut.model_validate(keyword)


@router.put("/keywords/{keyword_id}")
def edit_keyword(keyword_id: int, body: KeywordIn, user: Worker, db: Db) -> KeywordOut:
    keyword = _keyword(db, user, keyword_id)
    for field, value in body.model_dump().items():
        setattr(keyword, field, value)
    db.flush()
    _log(db, user, "keyword.changed", body.model_dump())
    scoring.rules_changed(db, user.company_id)
    db.commit()
    return KeywordOut.model_validate(keyword)


@router.delete("/keywords/{keyword_id}", status_code=204)
def remove_keyword(keyword_id: int, user: Worker, db: Db) -> None:
    keyword = _keyword(db, user, keyword_id)
    _log(db, user, "keyword.removed", {"text": keyword.text})
    db.delete(keyword)
    db.flush()
    scoring.rules_changed(db, user.company_id)
    db.commit()


class ScoringBody(BaseModel):
    profile: scoring.Profile
    weights: scoring.Weights

    @field_validator("weights")
    @classmethod
    def adds_up(cls, value: scoring.Weights) -> scoring.Weights:
        if (total := sum(value.model_dump().values())) != 100:
            raise ValueError(f"points must add up to 100, now {total}")
        return value


@router.get("/scoring")
def read_scoring(user: Viewer, db: Db) -> ScoringBody:
    profile, weights = scoring.get_scoring(db, user.company_id)
    return ScoringBody(profile=profile, weights=weights)


@router.put("/scoring")
def change_scoring(body: ScoringBody, admin: Admin, db: Db) -> ScoringBody:
    scoring.save_scoring(db, admin.company_id, body.profile, body.weights)
    _log(db, admin, "scoring.changed", body.model_dump(mode="json"))
    db.commit()
    return body


class ScoreOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    total: int
    level: str
    matched: list[dict[str, Any]]
    lines: list[scoring.Line]
    computed_at: datetime


@router.get("/bids/{bid_id}/score")
def bid_score(bid_id: int, user: Viewer, db: Db) -> ScoreOut | None:
    """Null when the bid has not been scored yet."""
    row = db.scalar(select(BidScore).where(BidScore.bid_id == bid_id, BidScore.company_id == user.company_id))
    return ScoreOut.model_validate(row) if row else None


class Dashboard(BaseModel):
    total: int
    added_today: int
    relevant: int
    high: int
    waiting: int
    mine: int
    rejected: int
    stages: list[tuple[str, int]]
    top: list[BidRow]


@router.get("/dashboard")
def dashboard(user: Viewer, db: Db) -> Dashboard:
    mine = and_(Bid.company_id == user.company_id, not_hidden())

    def count(*where: Any) -> int:
        query = select(func.count()).select_from(Bid).outerjoin(BidScore, BidScore.bid_id == Bid.id)
        return db.scalar(query.where(mine, *where)) or 0

    still_open = or_(Bid.closes_at > func.now(), Bid.closes_at.is_(None))
    ist_today = func.date_trunc("day", func.now(), "Asia/Kolkata")
    by_status = dict(db.execute(select(Bid.status, func.count()).where(mine).group_by(Bid.status)).all())
    stages = {
        "Shortlisted": (Status.SHORTLISTED, Status.GO_PENDING),
        "Preparing": (Status.PREPARING,),
        "Rate": (Status.RATE_PENDING, Status.READY_TO_SUBMIT),
        "Submitted": (Status.SUBMITTED, Status.TECHNICAL_EVALUATION, Status.FINANCIAL_EVALUATION),
        "Won": (Status.WON,),
    }
    top = db.scalars(
        select(Bid)
        .join(BidScore, BidScore.bid_id == Bid.id)
        .options(joinedload(Bid.owner), joinedload(Bid.score))
        .where(mine, VIEWS["inbox"], still_open, BidScore.total >= scoring.MEDIUM)
        .order_by(BidScore.total.desc(), Bid.closes_at.asc().nulls_last(), Bid.id)
        .limit(5)
    ).all()
    return Dashboard(
        total=sum(by_status.values()),
        added_today=count(Bid.created_at >= ist_today),
        relevant=count(BidScore.total >= scoring.MEDIUM),
        high=count(BidScore.level == "high"),
        waiting=count(VIEWS["inbox"], still_open),
        mine=count(VIEWS["mine"]),
        rejected=count(VIEWS["rejected"]),
        stages=[(name, sum(by_status.get(s, 0) for s in group)) for name, group in stages.items()],
        top=[BidRow.model_validate(b) for b in top],
    )


class LogEvent(BaseModel):
    id: int
    action: str
    actor: str | None
    bid_id: int | None
    bid_number: str | None
    reason: str | None
    details: dict[str, Any]
    created_at: datetime


@router.get("/activity")
def activity_log(
    user: Viewer, db: Db, before: int | None = None, limit: Annotated[int, Query(ge=1, le=100)] = 50
) -> list[LogEvent]:
    """Newest first. Pass the last id as `before` to read further back."""
    query = (
        select(AuditEvent, Bid.bid_number)
        .outerjoin(Bid, Bid.id == AuditEvent.bid_id)
        .options(joinedload(AuditEvent.actor))
        .where(AuditEvent.company_id == user.company_id, or_(AuditEvent.bid_id.is_(None), not_hidden()))
        .where(AuditEvent.action != TAKEN_OVER)  # one entry stands for all of them; each bid shows its own
        .order_by(AuditEvent.id.desc())
        .limit(limit)
    )
    allowed = permissions_for(user.roles)
    if Permission.VIEW_COSTS not in allowed:
        query = query.where(AuditEvent.is_commercial.is_(False))
    if Permission.MANAGE_SETTINGS not in allowed:
        query = query.where(AuditEvent.action.not_like("user.%"), AuditEvent.action.not_like("source.%"))
    if before is not None:
        query = query.where(AuditEvent.id < before)
    return [
        LogEvent(
            id=e.id,
            action=e.action,
            actor=e.actor.name if e.actor else None,
            bid_id=e.bid_id,
            bid_number=number,
            reason=e.reason,
            details=e.details,
            created_at=e.created_at,
        )
        for e, number in db.execute(query)
    ]

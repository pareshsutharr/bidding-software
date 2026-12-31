"""One press to accept a bid, what each bid needs next, and the Home page."""

from datetime import timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, joinedload

from app import ai_reader, flow, scoring
from app.bids import lock_bid, not_hidden
from app.db import get_db
from app.documents import SOON_DAYS, today
from app.errors import NotFound
from app.models import Bid, BidScore, CompanyDocument, Keyword, Letterhead, UploadItem, User
from app.permissions import Permission, permissions_for
from app.routes.bids import VIEWS, BidDetail, BidRow, _detail
from app.security import require
from app.workflow import IN_PROGRESS, Status

router = APIRouter(prefix="/api", tags=["flow"])
Viewer = Annotated[User, Depends(require(Permission.VIEW_BIDS))]
Worker = Annotated[User, Depends(require(Permission.WORK_BIDS))]
Db = Annotated[Session, Depends(get_db)]
MOST = 300
ASK_FOR = timedelta(days=14)  # how long the app asks whether a closed bid was submitted


class StepOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    key: Literal["check", "papers", "price", "submit", "result"]
    state: Literal["done", "now", "wait", "later"]
    note: str


class NextOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    title: str
    detail: str
    button: str | None
    action: str | None
    tab: str | None
    link: str | None
    waiting: Literal["manager", "buyer", "app"] | None


class FlowOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    steps: list[StepOut]
    next: NextOut | None


class AcceptIn(BaseModel):
    note: str | None = Field(None, max_length=2000)


@router.post("/bids/{bid_id}/accept")
def accept_bid(bid_id: int, body: AcceptIn, user: Worker, db: Db) -> BidDetail:
    """A manager's press is also the approval. Anyone else's asks the managers for it."""
    bid = lock_bid(db, user.company_id, bid_id)
    flow.accept(db, bid, user, (body.note or "").strip() or None)
    ai_reader.plan(db)
    db.commit()
    return _detail(db, bid_id, user)


@router.get("/bids/{bid_id}/flow")
def bid_flow(bid_id: int, user: Viewer, db: Db) -> FlowOut:
    bid = db.scalar(select(Bid).where(Bid.id == bid_id, Bid.company_id == user.company_id))
    if bid is None:
        raise NotFound("Bid not found.")
    return FlowOut.model_validate(flow.describe(db, [bid], user)[bid.id])


class WorkItem(FlowOut):
    bid: BidRow


class WorkOut(BaseModel):
    items: list[WorkItem]
    total: int


@router.get("/work")
def work(user: Viewer, db: Db) -> WorkOut:
    """Every bid we are working on, soonest deadline first, with its next step."""
    # Closed with an approved price and no record: it may have been submitted in time.
    just_closed = and_(
        Bid.status == Status.MISSED,
        Bid.rate_approved_at.is_not(None),
        Bid.closes_at > func.now() - ASK_FOR,
    )
    mine = (Bid.company_id == user.company_id, or_(Bid.status.in_(IN_PROGRESS), just_closed), not_hidden())
    bids = db.scalars(
        select(Bid)
        .options(joinedload(Bid.owner), joinedload(Bid.score))
        .where(*mine)
        .order_by(Bid.closes_at.asc().nulls_last(), Bid.id)
        .limit(MOST)
    ).all()
    flows = flow.describe(db, list(bids), user)
    return WorkOut(
        items=[
            WorkItem(bid=BidRow.model_validate(b), **FlowOut.model_validate(flows[b.id]).model_dump())
            for b in bids
        ],
        total=db.scalar(select(func.count()).select_from(Bid).where(*mine)) or 0,
    )


class Task(BaseModel):
    """Something to put right that does not belong to one bid."""

    title: str
    detail: str
    link: str


class HomeOut(BaseModel):
    new: int  # open bids that fit our keywords, waiting for a yes or no
    added_today: int
    in_work: int
    with_buyer: int
    won: int
    best: list[BidRow]
    tasks: list[Task]


@router.get("/home")
def home(user: Viewer, db: Db) -> HomeOut:
    mine = and_(Bid.company_id == user.company_id, not_hidden())
    still_open = or_(Bid.closes_at > func.now(), Bid.closes_at.is_(None))
    fits = func.jsonb_array_length(BidScore.matched) > 0

    def count(*where: Any) -> int:
        query = select(func.count()).select_from(Bid).outerjoin(BidScore, BidScore.bid_id == Bid.id)
        return db.scalar(query.where(mine, *where)) or 0

    by_status = dict(db.execute(select(Bid.status, func.count()).where(mine).group_by(Bid.status)).all())
    best = db.scalars(
        select(Bid)
        .join(BidScore, BidScore.bid_id == Bid.id)
        .options(joinedload(Bid.owner), joinedload(Bid.score))
        .where(mine, VIEWS["inbox"], still_open, BidScore.total >= scoring.MEDIUM)
        .order_by(*scoring.OURS_FIRST)
        .limit(5)
    ).all()

    def added(statuses: tuple[Status, ...]) -> int:
        return sum(by_status.get(s, 0) for s in statuses)

    return HomeOut(
        new=count(VIEWS["inbox"], still_open, fits),
        added_today=count(Bid.created_at >= func.date_trunc("day", func.now(), "Asia/Kolkata")),
        in_work=added(flow.CAN_BE_MISSED),
        with_buyer=added(flow.WITH_BUYER),
        won=added((Status.WON,)),
        best=[BidRow.model_validate(b) for b in best],
        tasks=_tasks(db, user),
    )


def _tasks(db: Session, user: User) -> list[Task]:
    allowed = permissions_for(user.roles)
    works, admin = Permission.WORK_BIDS in allowed, Permission.MANAGE_SETTINGS in allowed
    out = []

    def add(count: int, one: str, more: str, detail: str, link: str) -> None:
        if count:
            out.append(Task(title=f"{count} {one if count == 1 else more}", detail=detail, link=link))

    if works:
        waiting = select(func.count()).where(
            UploadItem.company_id == user.company_id, UploadItem.status.in_(("needs_bid_number", "failed"))
        )
        add(
            db.scalar(waiting) or 0, "uploaded file needs you", "uploaded files need you",
            "The app could not tell which bid it belongs to, or could not open it.", "/uploads",
        )  # fmt: skip
        keywords = select(Keyword.id).where(Keyword.company_id == user.company_id, Keyword.enabled)
        if db.scalar(keywords.limit(1)) is None:
            out.append(
                Task(
                    title="Add your keywords", link="/keywords",
                    detail="The app looks for bids with these words. None is switched on.",
                )
            )  # fmt: skip
        papers = and_(
            CompanyDocument.company_id == user.company_id,
            CompanyDocument.archived_at.is_(None),
            CompanyDocument.bid_id.is_(None),
            CompanyDocument.no_expiry.is_(False),
        )
        expires = CompanyDocument.expires_on
        expired, soon, unknown = db.execute(
            select(
                func.count().filter(expires < today()),
                func.count().filter(expires.between(today(), today() + timedelta(days=SOON_DAYS))),
                func.count().filter(expires.is_(None)),
            ).where(papers)
        ).one()
        renew = "Add the new copy, so that your bids use the right one."
        add(expired, "company paper has expired", "company papers have expired", renew,
            "/documents?show=expired")  # fmt: skip
        add(soon, "company paper expires this month", "company papers expire this month", renew,
            "/documents?show=soon")  # fmt: skip
        add(
            unknown, "paper has no expiry date", "papers have no expiry date",
            "Enter it once, and the app warns you in time.", "/documents?show=unknown",
        )  # fmt: skip
    if admin and db.get(Letterhead, user.company_id) is None:
        out.append(
            Task(
                title="Add your letterhead", detail="It is printed on the letters the app writes for a bid.",
                link="/settings?tab=letterhead",
            )
        )  # fmt: skip
    return out

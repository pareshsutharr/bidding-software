"""The short way through the workflow.

`describe` says in one line what each bid needs next. `accept` takes a bid as far as the person's role allows.
The worker fills the list of items and joins the papers, because no person has to decide anything there.
Every status change still goes through `workflow.transition`, so its rules and the history stay the same.
"""

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, delete, exists, func, or_, select
from sqlalchemy.orm import Session

from app import audit, jobs
from app.ai_reader import why_waiting
from app.catalogue import (
    MAX_LINES,
    Listed,
    add_lines,
    details_of,
    line_state,
    lines_fingerprint,
    lines_of,
    list_warnings,
    listed_items,
)
from app.db import utcnow
from app.details import APIFY, PDF
from app.documents import Match, check, finish_papers, ready_to_pack, still_current
from app.errors import AppError, Conflict
from app.models import (
    AuditEvent,
    Bid,
    BidLine,
    BidLineCost,
    BidRequirement,
    BidSourceDetails,
    Clarification,
    DocumentRead,
    RateVersion,
    Submission,
    SubmissionPackage,
    User,
)
from app.permissions import Permission, permissions_for
from app.workflow import CAN_BE_MISSED, IN_PROGRESS, Status, transition

log = logging.getLogger("flow")
S = Status
CAN_MATCH = (S.SHORTLISTED, S.GO_PENDING, S.PREPARING, S.RATE_PENDING)
WITH_BUYER = (S.SUBMITTED, S.TECHNICAL_EVALUATION, S.FINANCIAL_EVALUATION)
FINISHED = (S.WON, S.LOST, S.DISQUALIFIED)
PACK_AFTER = timedelta(seconds=10)  # a person often settles a few papers in a row


# --- accept -------------------------------------------------------------------------------------------


def accept(db: Session, bid: Bid, user: User, note: str | None = None) -> None:
    """One press. A manager's press is also the approval; anyone else's asks the managers for it.
    The caller holds the lock on the bid and commits."""
    decides = Permission.DECIDE_BIDS in permissions_for(user.roles)
    if bid.status not in ((S.NEW, S.SHORTLISTED, S.GO_PENDING) if decides else (S.NEW, S.SHORTLISTED)):
        raise Conflict("This bid is already accepted.")
    if bid.status == S.NEW:
        transition(db, bid, "shortlist", user)
    if bid.status == S.SHORTLISTED:
        transition(db, bid, "request_decision", user, note or "We want this bid", quiet=decides)
    if decides:
        transition(db, bid, "approve_go", user, note)
    fill_items(db, bid)


# --- what the app does by itself ------------------------------------------------------------------------


def _one_item(bid: Bid, details: dict[str, dict[str, Any]]) -> bool:
    """Whether the title of the bid is its only item, as far as the app can tell."""
    if not bid.title:
        return False
    if PDF in details:
        return True  # it was read, and has no list
    found = details.get(APIFY)
    if not found or found.get("boq_error") or found.get("document_read") is False or bid.bid_type == "boq":
        return False
    # GeM joins the names with commas. The PDF has to say how many of each the buyer wants.
    names = found.get("items") or ""
    return names == bid.title and not any(mark in names for mark in (",", "..", "…"))


def fill_items(db: Session, bid: Bid) -> bool:
    """The list of items, from the bid's PDF or else from "Fetch bids". Once only: a person may have emptied
    it on purpose."""
    if bid.status not in CAN_MATCH:
        return False
    done = select(AuditEvent.id).where(AuditEvent.bid_id == bid.id, AuditEvent.action == "line.started")
    if db.scalar(select(exists(done) | exists().where(BidLine.bid_id == bid.id))):
        return False
    details = details_of(db, bid.id)
    listed = Listed.best(details)
    if not listed.rows:
        if not _one_item(bid, details):
            return False  # the PDF is still to come, and it may have a list
        title = [{"title": bid.title, "quantity": bid.quantity}]
        listed = Listed(title, None if PDF in details else "apify")
    _add_items(db, bid, "line.started", listed)
    return True


def _add_items(db: Session, bid: Bid, action: str, listed: Listed) -> None:
    add_lines(db, bid, listed.rows, listed.source or "manual")
    audit.record(
        db, company_id=bid.company_id, actor_id=None, action=action, bid_id=bid.id,
        details={"items": len(listed.rows[:MAX_LINES]), "source": listed.source or "tender"},
    )  # fmt: skip


def _follow_pdf(db: Session, bid: Bid) -> bool:
    """The PDF was read after the items came from "Fetch bids". Its list is the right one, and has the
    specifications. Nothing a person has done to the items is replaced: then they only see a warning."""
    lines, listed = lines_of(db, bid.id), listed_items(db, bid.id)
    ids = [ln.id for ln in lines]
    touched = select(AuditEvent.id).where(
        AuditEvent.bid_id == bid.id, AuditEvent.action.like("line.%"), AuditEvent.actor_id.is_not(None),
        AuditEvent.action != "line.started",
    )  # fmt: skip
    if (
        bid.status not in CAN_MATCH
        or listed.source != "pdf"
        or any(ln.source != "apify" or ln.item_id for ln in lines)
        or db.scalar(select(exists(touched) | exists().where(BidLineCost.line_id.in_(ids))))
    ):
        return False
    db.execute(delete(BidLine).where(BidLine.id.in_(ids)))
    _add_items(db, bid, "line.replaced", listed)
    return True


def fill_all_items(db: Session) -> int:
    """Called by the worker about twice a minute."""
    read = exists().where(BidSourceDetails.bid_id == Bid.id, BidSourceDetails.source == PDF)
    fetched = exists().where(BidSourceDetails.bid_id == Bid.id, BidSourceDetails.source == APIFY)
    empty = and_(
        ~exists().where(BidLine.bid_id == Bid.id),
        ~exists().where(AuditEvent.bid_id == Bid.id, AuditEvent.action == "line.started"),
    )
    older = exists().where(BidLine.bid_id == Bid.id, BidLine.source == "apify", BidLine.item_id.is_(None))
    waiting = select(Bid.id).where(
        Bid.status.in_(CAN_MATCH), or_(and_(empty, or_(read, fetched)), and_(older, read))
    )
    done = 0
    ids = db.scalars(waiting.order_by(Bid.id.desc()).limit(200)).all()
    db.commit()
    for bid_id in ids:
        bid = db.scalar(
            select(Bid)
            .where(Bid.id == bid_id)
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        )
        done += bool(bid and (fill_items(db, bid) or _follow_pdf(db, bid)))
        db.commit()
    return done


def papers_changed(db: Session, bid: Bid, user: User) -> None:
    """After a person settled a paper: if it was the last one, let the worker join them all."""
    if bid.status not in CAN_BE_MISSED:
        return
    db.flush()
    if ready_to_pack(check(db, [bid])[bid.id]):
        jobs.enqueue(
            db, "finish_papers", {"bid_id": bid.id, "user_id": user.id},
            dedupe_key=f"papers:{bid.id}", run_at=utcnow() + PACK_AFTER,
        )  # fmt: skip


def finish_papers_job(db: Session, payload: dict[str, Any], attempt: int, last: bool) -> None:
    bid = db.scalar(select(Bid).where(Bid.id == payload["bid_id"]).with_for_update())
    user = db.get(User, payload["user_id"])
    if bid is None or user is None or bid.status not in CAN_BE_MISSED or bid.documents_ready_at:
        return
    try:
        finish_papers(db, bid, user)
    except AppError as exc:  # a person changed something in between, and will see what is open
        db.rollback()
        log.info("papers of bid %s: %s", payload["bid_id"], exc.message)
        return
    db.commit()


def lines_changed(db: Session, bid: Bid, user: User, lines: list[BidLine]) -> None:
    """After a person confirmed a product: if it was the last one, the match is complete."""
    if bid.catalogue_ready_at or not lines or any(line_state(ln) != "confirmed" for ln in lines):
        return
    if list_warnings(bid, lines, listed_items(db, bid.id)):
        return  # a person says that the list is right
    bid.catalogue_ready_at = utcnow()
    audit.record(
        db, company_id=bid.company_id, actor_id=user.id, action="bid.catalogue_ready", bid_id=bid.id,
        details={"items": len(lines)},
    )  # fmt: skip


# --- what a bid needs next --------------------------------------------------------------------------------


@dataclass(frozen=True)
class Step:
    key: str  # check | papers | price | submit | result
    state: str  # done | now | wait (for someone else) | later
    note: str


@dataclass(frozen=True)
class Next:
    title: str
    detail: str = ""
    button: str | None = None
    action: str | None = None  # done with one press; without it the button opens the tab
    tab: str | None = None
    link: str | None = None  # a page of GeM
    waiting: str | None = None  # manager | buyer | app: nothing to do for this person


@dataclass
class Flow:
    steps: list[Step] = field(default_factory=list)
    next: Next | None = None


@dataclass
class _Facts:
    papers: list[tuple[BidRequirement, Match]]
    lines: list[BidLine]
    read: bool  # the bid's PDF
    listed: Listed
    link: str | None
    package: SubmissionPackage | None
    rate: RateVersion | None
    sent: Submission | None
    question: datetime | None
    reading: Next | None  # AI has its PDF, or the PDF waits for AI


def _latest[T: SubmissionPackage | RateVersion](db: Session, model: type[T], ids: list[int]) -> dict[int, T]:
    newest = select(func.max(model.id)).where(model.bid_id.in_(ids)).group_by(model.bid_id)
    return {row.bid_id: row for row in db.scalars(select(model).where(model.id.in_(newest)))}


def _facts(db: Session, bids: list[Bid]) -> dict[int, _Facts]:
    ids = [b.id for b in bids]
    papers = check(db, bids)
    lines: dict[int, list[BidLine]] = {i: [] for i in ids}
    for line in db.scalars(select(BidLine).where(BidLine.bid_id.in_(ids)).order_by(BidLine.id)):
        lines[line.bid_id].append(line)
    details: dict[int, dict[str, dict[str, Any]]] = {i: {} for i in ids}
    links: dict[int, str] = {}
    for row in db.scalars(select(BidSourceDetails).where(BidSourceDetails.bid_id.in_(ids))):
        details[row.bid_id][row.source] = row.data
        if link := row.data.get("document_url"):
            links[row.bid_id] = link
    reading = _reading(db, bids[0].company_id, [i for i in ids if PDF not in details[i]])
    packages, rates = _latest(db, SubmissionPackage, ids), _latest(db, RateVersion, ids)
    sent = {s.bid_id: s for s in db.scalars(select(Submission).where(Submission.bid_id.in_(ids)))}
    questions = {
        bid_id: due
        for bid_id, due in db.execute(
            select(Clarification.bid_id, func.min(Clarification.due_at))
            .where(Clarification.bid_id.in_(ids), Clarification.answered_at.is_(None))
            .group_by(Clarification.bid_id)
        )
    }
    return {
        i: _Facts(
            papers=papers[i],
            lines=lines[i],
            read=PDF in details[i],
            listed=Listed.best(details[i]),
            link=links.get(i),
            package=packages.get(i),
            rate=rates.get(i),
            sent=sent.get(i),
            question=questions.get(i),
            reading=reading.get(i),
        )
        for i in ids
    }


def _reading(db: Session, company_id: int, unread: list[int]) -> dict[int, Next]:
    """For the bids that nothing was read of yet: that a PDF of theirs is with AI, or why it has to wait."""
    live = select(DocumentRead).where(
        DocumentRead.bid_id.in_(unread), DocumentRead.status.in_(("queued", "running"))
    )
    reads = db.scalars(live).all() if unread else []
    if not reads:
        return {}
    wait = why_waiting(db, company_id)
    out = {}
    for read in reads:
        if read.status == "running":
            title, detail = "AI is reading the bid PDF", "This usually takes about a minute."
        else:
            why = f"{wait.why} {wait.then}" if wait else read.error
            title, detail = "The bid PDF waits for AI", why or "It starts by itself in a moment."
        out[read.bid_id] = Next(title, detail, tab="documents", waiting="app")
    return out


def describe(db: Session, bids: list[Bid], user: User) -> dict[int, Flow]:
    """For bids of one company, as this person should see them. Never says anything about cost or limits."""
    if not bids:
        return {}
    allowed, facts = permissions_for(user.roles), _facts(db, bids)
    return {bid.id: _flow(bid, facts[bid.id], allowed) for bid in bids}


def _many(count: int, one: str, more: str | None = None) -> str:
    return f"{count} {one if count == 1 else more or one + 's'}"


def _papers(bid: Bid, f: _Facts) -> tuple[str, Next | None]:
    """How far the papers are, and what a person has to do for them."""
    total, done = len(f.papers), sum(m.done for _, m in f.papers)
    if not f.read and not f.lines and (not total or done < total):
        if f.reading:
            return "The PDF is with AI", f.reading
        return "The bid PDF is needed", Next(
            "Add the bid PDF",
            "The app reads it and lists the papers and items the buyer wants.",
            "Add the PDF", tab="documents", link=f.link,
        )  # fmt: skip
    if not total:
        return "No papers listed", Next(
            "Say which papers the buyer wants", "None were found in the PDF.", "Add a paper",
            tab="requirements",
        )  # fmt: skip
    note = f"{done} of {total} ready"
    if waiting := [m for r, m in f.papers if not m.done and (r.mandatory or m.links)]:
        found = sum(m.status == "confirm" for m in waiting)
        missing = len(waiting) - found
        if not missing:
            return note, Next(
                f"Check {_many(found, 'paper')} we found for you",
                f"Look at {'it' if found == 1 else 'them'} and press one button.",
                "Check the papers", tab="requirements",
            )  # fmt: skip
        detail = f"{_many(found, 'more is', 'more are')} found and only need a look." if found else ""
        return note, Next(
            f"Add {_many(missing, 'missing paper')}", detail, "Open the papers", tab="requirements"
        )
    if bid.documents_ready_at:
        return note, None
    if not ready_to_pack(f.papers):
        return note, Next(
            "Choose at least one paper", "Every paper is marked as not needed.", "Open the papers",
            tab="requirements",
        )  # fmt: skip
    if f.package and still_current(f.package, f.papers):
        return note, Next(
            "Are the papers still right?", "The bid changed or was sent back after they were settled.",
            "Yes, they are right", "papers", "requirements",
        )  # fmt: skip
    return note, Next(
        "The papers are being put together", "The app does this by itself. You can also do it now.",
        "Do it now", "papers", "package",
    )  # fmt: skip


def _products(bid: Bid, f: _Facts) -> tuple[str, Next | None]:
    if not f.lines:
        return "No items yet", Next("List the items the buyer wants", "", "Open the items", tab="catalogue")
    open_lines = sum(line_state(ln) != "confirmed" for ln in f.lines)
    note = f"{len(f.lines) - open_lines} of {_many(len(f.lines), 'product')} chosen"
    if open_lines:
        return note, Next(
            f"Choose our product for {_many(open_lines, 'item')}", "", "Choose products", tab="catalogue"
        )
    if bid.catalogue_ready_at:
        return note, None
    warnings = list_warnings(bid, f.lines, f.listed)
    return note, Next(
        "Is the list of items right?",
        warnings[0] if warnings else "The bid changed or was sent back after the products were chosen.",
        "Yes, it is right", "products", "catalogue",
    )  # fmt: skip


def _price(bid: Bid, f: _Facts, allowed: frozenset[Permission]) -> tuple[str, Next | None]:
    if bid.rate_approved_at:
        return "Price approved", None
    if f.rate is None:
        return "No price yet", Next("Enter our price", "", "Enter the price", tab="rate")
    if f.rate.fingerprint != lines_fingerprint(f.lines):
        return "Price is out of date", Next(
            "Enter the price again", "The items changed after the price was entered.", "Enter the price",
            tab="rate",
        )  # fmt: skip
    if f.rate.decision == "rejected":
        return "A new price is needed", Next(
            "Enter a new price", f.rate.decision_note or "", "Enter the price", tab="rate"
        )
    if Permission.DECIDE_BIDS in allowed:
        return "Price to approve", Next("Approve the price", "", "Look at the price", tab="rate")
    if bid.status == S.RATE_PENDING:
        return "Waiting for approval", Next("A manager must approve the price", tab="rate", waiting="manager")
    return "Price entered", Next(
        "Send the price for approval", "", "Send it to the manager", "request_rate", "rate"
    )


def _flow(bid: Bid, f: _Facts, allowed: frozenset[Permission]) -> Flow:
    status = Status(bid.status)
    decides, works = Permission.DECIDE_BIDS in allowed, Permission.WORK_BIDS in allowed
    steps = {k: Step(k, "later", "") for k in ("check", "papers", "price", "submit", "result")}

    def put(key: str, state: str, note: str = "") -> None:
        steps[key] = Step(key, state, note)

    def flow(what: Next | None) -> Flow:
        # Someone who only looks after the settings has nothing to press on a bid.
        shown = what if works or what is None or what.waiting else None
        return Flow(list(steps.values()), shown)

    closed = bid.closes_at is not None and bid.closes_at <= utcnow()
    if status in (S.NEW, S.FILTERED_OUT, S.REJECTED, S.CANCELLED):
        put("check", "now" if status == S.NEW and not closed else "later")
        if status != S.NEW or closed:
            return flow(None)
        detail = "" if decides else "A manager is asked to approve it."
        return flow(Next("Do we want this bid?", detail, "Accept this bid", "accept", "overview"))

    papers_note, papers = _papers(bid, f)
    products_note, products = _products(bid, f)
    if status in CAN_BE_MISSED:
        put("papers", "done" if not papers else "wait" if papers.waiting else "now", papers_note)
    if status in (S.SHORTLISTED, S.GO_PENDING):
        put("check", "now" if status == S.SHORTLISTED or decides else "wait", "Not approved yet")
        put("price", "now" if products else "later", products_note)
        if status == S.SHORTLISTED:
            label = "Approve and start" if decides else "Ask the manager"
            return flow(Next("Start work on this bid?", "", label, "accept", "overview"))
        if decides:
            changed = bid.changed_since_approval
            return flow(
                Next(
                    "Approve this bid again" if changed else "Approve this bid",
                    "The buyer changed an important term. See the history for what is different."
                    if changed
                    else "",
                    "Approve",
                    "accept",
                    "versions" if changed else "overview",
                )  # fmt: skip
            )
        return flow(papers or products or Next("A manager must approve this bid", waiting="manager"))

    put("check", "done")
    if status == S.MISSED:
        put("submit", "now" if bid.rate_approved_at else "later", "The closing time has passed")
        if bid.rate_approved_at is None:
            return flow(None)
        return flow(
            Next(
                "Did you submit this bid in time?",
                "The closing time has passed. If you did, record it.",
                "Record it",
                tab="submit",
            )  # fmt: skip
        )
    if status in CAN_BE_MISSED:
        price_note, price = _price(bid, f, allowed)
        put("price", "now", products_note if products else price_note)
        if status == S.READY_TO_SUBMIT:
            put("price", "done", price_note)
            put("submit", "wait" if papers else "now")
            send = Next(
                "Submit it on GeM", "Everything is ready. A person submits it on GeM and records it here.",
                "Open the last step", tab="submit",
            )  # fmt: skip
            return flow(papers or send)
        if not products and price and price.waiting:
            put("price", "wait", price_note)
        return flow(papers or products or price)

    for key in ("papers", "price", "submit"):
        put(key, "done")
    if status in FINISHED:
        put("result", "done", {S.WON: "Won", S.LOST: "Lost"}.get(status, "Disqualified"))
        return flow(None)
    technical = status != S.FINANCIAL_EVALUATION
    waiting = "Waiting for the technical result" if technical else "Waiting for the price result"
    put("result", "now" if f.question else "wait", waiting)
    if f.question:
        return flow(Next("Answer the buyer's question", "", "Open the question", tab="results"))
    if f.sent and f.sent.acknowledgement_id is None:
        return flow(
            Next("Add the acknowledgement", "The file GeM gave when you submitted.", "Add it", tab="submit")
        )
    return flow(
        Next(waiting, "When GeM shows it, record it here.", "Record the result", tab="results",
             waiting="buyer")
    )  # fmt: skip


__all__ = ["IN_PROGRESS", "Flow", "Next", "Step", "accept", "describe"]

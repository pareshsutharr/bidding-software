"""The bid workflow. Every status change in the application goes through `transition`."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy.orm import Session

from app import audit, results
from app.alerts import Kind, notify, people_with
from app.db import utcnow
from app.errors import AppError, Conflict, Forbidden
from app.models import Bid, User
from app.permissions import Permission, permissions_for


class Status(StrEnum):
    NEW = "NEW"
    SHORTLISTED = "SHORTLISTED"
    GO_PENDING = "GO_PENDING"
    PREPARING = "PREPARING"
    RATE_PENDING = "RATE_PENDING"
    READY_TO_SUBMIT = "READY_TO_SUBMIT"
    SUBMITTED = "SUBMITTED"
    TECHNICAL_EVALUATION = "TECHNICAL_EVALUATION"
    FINANCIAL_EVALUATION = "FINANCIAL_EVALUATION"
    WON = "WON"
    LOST = "LOST"
    FILTERED_OUT = "FILTERED_OUT"
    REJECTED = "REJECTED"
    MISSED = "MISSED"
    DISQUALIFIED = "DISQUALIFIED"
    CANCELLED = "CANCELLED"


S = Status
APPROVED = (S.PREPARING, S.RATE_PENDING, S.READY_TO_SUBMIT)
CAN_BE_MISSED = (S.SHORTLISTED, S.GO_PENDING, *APPROVED)
IN_PROGRESS = (*CAN_BE_MISSED, S.SUBMITTED, S.TECHNICAL_EVALUATION, S.FINANCIAL_EVALUATION)

TAKEN_OVER = "bid.taken_over"

Guard = Callable[[Bid, datetime], str | None]  # returns why the action is blocked, or None


def _open(bid: Bid, now: datetime) -> str | None:
    if bid.closes_at and bid.closes_at <= now:
        return "The bid deadline has passed."
    return None


def _preparation_done(bid: Bid, now: datetime) -> str | None:
    missing = [
        name
        for name, done in (("documents", bid.documents_ready_at), ("catalogue match", bid.catalogue_ready_at))
        if not done
    ]
    if missing:
        return f"Not complete yet: {' and '.join(missing)}."
    return _open(bid, now)


def _rate_approved(bid: Bid, now: datetime) -> str | None:
    if not bid.rate_approved_at:
        return "Approve the price first."
    return _preparation_done(bid, now)  # a paper or product may have changed since


def _submission_recorded(bid: Bid, now: datetime) -> str | None:
    # No deadline check: people often record a submission after the bid has closed.
    if not bid.rate_approved_at:
        return "No approved rate yet."
    if not bid.submission_recorded_at:
        return "Submission time and reference have not been recorded."
    return None


@dataclass(frozen=True)
class Rule:
    label: str
    moves: dict[Status, Status]
    permission: Permission | None  # None = only the system can do this
    reason_required: bool = False
    guard: Guard | None = None
    form: str | None = None  # the part of the bid page where this is recorded together with its facts


RULES: dict[str, Rule] = {
    "shortlist": Rule("Accept", {S.NEW: S.SHORTLISTED}, Permission.WORK_BIDS, guard=_open),
    "exclude": Rule(
        "Not for us",
        {S.NEW: S.FILTERED_OUT, S.SHORTLISTED: S.FILTERED_OUT},
        Permission.WORK_BIDS,
        reason_required=True,
    ),
    "restore": Rule("Bring back", {S.FILTERED_OUT: S.NEW}, Permission.WORK_BIDS),
    "request_decision": Rule(
        "Send for approval",
        {S.SHORTLISTED: S.GO_PENDING},
        Permission.WORK_BIDS,
        reason_required=True,
        guard=_open,
    ),
    "approve_go": Rule("Approve", {S.GO_PENDING: S.PREPARING}, Permission.DECIDE_BIDS, guard=_open),
    "reject": Rule(
        "Reject",
        {s: S.REJECTED for s in (S.GO_PENDING, *APPROVED)},
        Permission.DECIDE_BIDS,
        reason_required=True,
    ),
    "send_back": Rule(
        "Send back",
        {
            S.GO_PENDING: S.SHORTLISTED,
            S.PREPARING: S.GO_PENDING,
            S.RATE_PENDING: S.PREPARING,
            S.READY_TO_SUBMIT: S.RATE_PENDING,
        },
        Permission.DECIDE_BIDS,
        reason_required=True,
    ),
    "reopen": Rule(
        "Reopen",
        {S.REJECTED: S.SHORTLISTED, S.MISSED: S.SHORTLISTED},
        Permission.DECIDE_BIDS,
        reason_required=True,
        guard=_open,
    ),
    "request_rate": Rule(
        "Send the price for approval",
        {S.PREPARING: S.RATE_PENDING},
        Permission.WORK_BIDS,
        guard=_preparation_done,
    ),
    "approve_rate": Rule(
        "Mark ready to submit",
        {S.RATE_PENDING: S.READY_TO_SUBMIT},
        Permission.DECIDE_BIDS,
        guard=_rate_approved,
    ),
    "record_submission": Rule(
        "Mark as submitted",
        {S.READY_TO_SUBMIT: S.SUBMITTED, S.MISSED: S.SUBMITTED},
        Permission.WORK_BIDS,
        guard=_submission_recorded,
        form="submit",
    ),
    "withdraw_submission": Rule(
        "Undo submission record",
        {S.SUBMITTED: S.READY_TO_SUBMIT},
        Permission.DECIDE_BIDS,
        reason_required=True,
    ),
    "start_technical": Rule(
        "Technical evaluation started", {S.SUBMITTED: S.TECHNICAL_EVALUATION}, Permission.WORK_BIDS
    ),
    "qualify": Rule(
        "Technically qualified",
        {S.TECHNICAL_EVALUATION: S.FINANCIAL_EVALUATION},
        Permission.WORK_BIDS,
        form="results",
    ),
    "disqualify": Rule(
        "Disqualified",
        {S.TECHNICAL_EVALUATION: S.DISQUALIFIED},
        Permission.WORK_BIDS,
        reason_required=True,
        form="results",
    ),
    "reinstate": Rule(
        "Reinstate",
        {S.DISQUALIFIED: S.TECHNICAL_EVALUATION},
        Permission.DECIDE_BIDS,
        reason_required=True,
    ),
    "win": Rule("Won", {S.FINANCIAL_EVALUATION: S.WON}, Permission.WORK_BIDS, form="results"),
    "lose": Rule(
        "Lost",
        {S.FINANCIAL_EVALUATION: S.LOST},
        Permission.WORK_BIDS,
        reason_required=True,
        form="results",
    ),
    "correct_result": Rule(
        "Correct the result",
        {
            S.WON: S.FINANCIAL_EVALUATION,
            S.LOST: S.FINANCIAL_EVALUATION,
            S.FINANCIAL_EVALUATION: S.TECHNICAL_EVALUATION,
        },
        Permission.DECIDE_BIDS,
        reason_required=True,
    ),
    "cancel": Rule(
        "Cancelled by buyer",
        {s: S.CANCELLED for s in (S.NEW, *IN_PROGRESS)},
        Permission.WORK_BIDS,
        reason_required=True,
    ),
    "miss": Rule("Deadline missed", {s: S.MISSED for s in CAN_BE_MISSED}, None),
    "material_change": Rule("Material change", {s: S.GO_PENDING for s in APPROVED}, None),
}


@dataclass(frozen=True)
class AvailableAction:
    action: str
    label: str
    to_status: Status
    reason_required: bool
    blocked_reason: str | None
    form: str | None


def available_actions(bid: Bid, user: User, now: datetime | None = None) -> list[AvailableAction]:
    """Actions this user may take from the bid's current status, including why any are blocked."""
    now = now or utcnow()
    allowed = permissions_for(user.roles)
    return [
        AvailableAction(
            name,
            rule.label,
            target,
            rule.reason_required,
            rule.guard(bid, now) if rule.guard else None,
            rule.form,
        )
        for name, rule in RULES.items()
        if rule.permission in allowed and (target := rule.moves.get(Status(bid.status)))
    ]


def transition(
    db: Session,
    bid: Bid,
    action: str,
    actor: User | None,
    reason: str | None = None,
    expected_status: str | None = None,
    quiet: bool = False,
) -> None:
    """Move a bid. The caller must hold the row lock (see bids.lock_bid) and commit.

    quiet: do not ask the managers, because the same person decides in the same press."""
    rule = RULES.get(action)
    if rule is None:
        raise AppError("Unknown action.")
    if expected_status and bid.status != expected_status:
        raise Conflict("Someone else has already moved this bid. Refresh to see its current status.")

    if actor is None:
        if rule.permission is not None:
            raise Forbidden("The system cannot take this action.")
    elif rule.permission not in permissions_for(actor.roles):
        raise Forbidden("Your role does not allow this action.")

    source = Status(bid.status)
    target = rule.moves.get(source)
    if target is None:
        raise Conflict(f"'{rule.label}' is not possible while the bid is {source.replace('_', ' ').lower()}.")
    reason = (reason or "").strip() or None
    if rule.reason_required and not reason:
        raise AppError("A reason is required.")
    if rule.guard and (blocked := rule.guard(bid, utcnow())):
        raise Conflict(blocked)

    bid.status = target
    _side_effects(bid, action, source, actor)
    results.clear_undone(db, bid, action, source)
    if target in (S.GO_PENDING, S.RATE_PENDING) and not quiet:
        ask_for_approval(db, bid, actor.id if actor else bid.owner_id)  # the owner heard of the change
    audit.record(
        db,
        company_id=bid.company_id,
        actor_id=actor.id if actor else None,
        action=f"bid.{action}",
        bid_id=bid.id,
        reason=reason,
        details={"from": source, "to": target, "version": bid.version_no},
    )


def take_over(
    db: Session, bid: Bid, target: Status, *, at: datetime | None, reason: str | None, details: dict[str, Any]
) -> bool:
    """Take over what people decided in the app used before this one. Does nothing, apart from a line in
    the history, if someone has already decided on this bid here.

    A bid submitted there gets no Submission: its reference, price and papers are not known.
    """
    kept = bid.status != S.NEW
    if not kept:
        bid.status = target
        if target == S.SUBMITTED:
            bid.submission_recorded_at = at
    details = {**details, "from": S.NEW, "to": target, "at": at.isoformat() if at else None, "kept": kept}
    audit.record(
        db, company_id=bid.company_id, actor_id=None, action=TAKEN_OVER, bid_id=bid.id, reason=reason,
        details=details,
    )  # fmt: skip
    return not kept


def ask_for_approval(db: Session, bid: Bid, asked_by: int | None) -> None:
    what = "the price" if bid.status == S.RATE_PENDING else "this bid"
    people = people_with(db, bid.company_id, Permission.DECIDE_BIDS) - {asked_by}
    text = f"{bid.bid_number}: {what} is waiting for your approval."
    link = f"/bids/{bid.id}?tab=rate" if bid.status == S.RATE_PENDING else None
    notify(db, bid.company_id, people, Kind.APPROVAL, text, bid=bid, link=link)


def _side_effects(bid: Bid, action: str, source: Status, actor: User | None) -> None:
    if action == "shortlist" and bid.owner_id is None and actor:
        bid.owner_id = actor.id
    elif action == "approve_go":
        bid.changed_since_approval = False
    elif action in ("material_change", "reopen"):
        # The terms or timing changed, so earlier work must be confirmed again.
        bid.documents_ready_at = bid.catalogue_ready_at = bid.rate_approved_at = None
    elif action == "send_back":
        if source == Status.READY_TO_SUBMIT:
            bid.rate_approved_at = None
        elif source == Status.RATE_PENDING:
            bid.documents_ready_at = bid.catalogue_ready_at = bid.rate_approved_at = None

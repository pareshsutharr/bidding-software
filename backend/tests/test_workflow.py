from datetime import timedelta

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.bids import mark_missed_bids
from app.db import utcnow
from app.errors import AppError, Conflict, Forbidden
from app.models import AuditEvent, Notification
from app.permissions import Permission
from app.workflow import RULES, Status, available_actions, transition

S = Status
HAPPY_PATH = [
    ("shortlist", S.SHORTLISTED),
    ("request_decision", S.GO_PENDING),
    ("approve_go", S.PREPARING),
    ("request_rate", S.RATE_PENDING),
    ("approve_rate", S.READY_TO_SUBMIT),
    ("record_submission", S.SUBMITTED),
    ("start_technical", S.TECHNICAL_EVALUATION),
    ("qualify", S.FINANCIAL_EVALUATION),
    ("win", S.WON),
]


def events(db, bid):
    return db.scalars(select(AuditEvent).where(AuditEvent.bid_id == bid.id).order_by(AuditEvent.id)).all()


def test_whole_path_is_recorded(db, make_bid, manager):
    now = utcnow()
    bid = make_bid(
        documents_ready_at=now, catalogue_ready_at=now, rate_approved_at=now, submission_recorded_at=now
    )
    for action, expected in HAPPY_PATH:
        transition(db, bid, action, manager, "because")
        assert bid.status == expected
    db.commit()
    log = events(db, bid)
    assert [e.details["to"] for e in log] == [s for _, s in HAPPY_PATH]
    assert all(e.actor_id == manager.id and e.reason == "because" and e.created_at for e in log)


@pytest.mark.parametrize(
    ("status", "action"), [(s, a) for s in S for a, rule in RULES.items() if s not in rule.moves]
)
def test_every_undefined_move_is_rejected(db, make_bid, manager, status, action):
    rule = RULES[action]
    bid = make_bid(status)
    with pytest.raises(Conflict):
        transition(db, bid, action, manager if rule.permission else None, "reason")
    assert bid.status == status
    assert events(db, bid) == []


@pytest.mark.parametrize("action", [a for a, r in RULES.items() if r.permission == Permission.DECIDE_BIDS])
def test_only_managers_decide(db, make_bid, executive, admin, action):
    bid = make_bid(next(iter(RULES[action].moves)))
    for user in (executive, admin):
        with pytest.raises(Forbidden):
            transition(db, bid, action, user, "reason")
        assert action not in {a.action for a in available_actions(bid, user)}


@pytest.mark.parametrize("action", [a for a, r in RULES.items() if r.permission is None])
def test_people_cannot_take_system_actions(db, make_bid, manager, action):
    bid = make_bid(next(iter(RULES[action].moves)))
    with pytest.raises(Forbidden):
        transition(db, bid, action, manager, "reason")


@pytest.mark.parametrize("action", [a for a, r in RULES.items() if r.reason_required])
def test_reason_is_required(db, make_bid, manager, action):
    bid = make_bid(next(iter(RULES[action].moves)))
    with pytest.raises(AppError, match="reason"):
        transition(db, bid, action, manager, "   ")


def test_both_preparation_tracks_are_needed(db, make_bid, executive):
    bid = make_bid(S.PREPARING, documents_ready_at=utcnow())
    with pytest.raises(Conflict, match="catalogue"):
        transition(db, bid, "request_rate", executive)
    bid.catalogue_ready_at = utcnow()
    transition(db, bid, "request_rate", executive)
    assert bid.status == S.RATE_PENDING


def test_rate_and_submission_need_their_records(db, make_bid, manager):
    with pytest.raises(Conflict, match="price"):
        transition(db, make_bid(S.RATE_PENDING), "approve_rate", manager)
    with pytest.raises(Conflict, match="reference"):
        transition(db, make_bid(S.READY_TO_SUBMIT, rate_approved_at=utcnow()), "record_submission", manager)


def test_stale_screen_cannot_move_a_bid(db, make_bid, manager):
    bid = make_bid(S.PREPARING)
    with pytest.raises(Conflict, match="already moved"):
        transition(db, bid, "reject", manager, "no", expected_status=S.GO_PENDING)


def test_send_back_from_ready_removes_the_rate_approval(db, make_bid, manager):
    bid = make_bid(S.READY_TO_SUBMIT, rate_approved_at=utcnow())
    transition(db, bid, "send_back", manager, "check freight")
    assert (bid.status, bid.rate_approved_at) == (S.RATE_PENDING, None)


def test_deadline_blocks_work_but_unknown_deadline_does_not(db, make_bid, executive):
    past = utcnow() - timedelta(hours=1)
    with pytest.raises(Conflict, match="deadline"):
        transition(db, make_bid(closes_at=past), "shortlist", executive)
    bid = make_bid()
    transition(db, bid, "shortlist", executive)
    assert bid.owner_id == executive.id


def test_missed_applies_only_to_bids_in_work(db, make_bid, executive):
    past = utcnow() - timedelta(hours=1)
    working = make_bid(S.PREPARING, closes_at=past, owner_id=executive.id)
    untouched = [
        make_bid(S.NEW, closes_at=past),
        make_bid(S.SUBMITTED, closes_at=past),
        make_bid(S.PREPARING),
    ]
    assert mark_missed_bids(db, utcnow()) == 1
    assert working.status == S.MISSED
    assert [b.status for b in untouched] == [S.NEW, S.SUBMITTED, S.PREPARING]
    assert events(db, working)[-1].actor_id is None
    assert db.scalar(select(Notification.message).where(Notification.user_id == executive.id))


@pytest.mark.parametrize("table", ["audit_events", "bid_versions"])
@pytest.mark.parametrize("sql", ["UPDATE {} SET reason = 'x'", "DELETE FROM {}", "TRUNCATE {}"])
def test_history_cannot_be_changed(db, make_bid, table, sql):
    make_bid()
    with pytest.raises(DBAPIError, match="append-only"):
        db.execute(text(sql.format(table)))

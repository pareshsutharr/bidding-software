from datetime import timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.bids import MANUAL_EDIT, BidRecord, apply_record
from app.db import utcnow
from app.models import BidVersion, Notification

NUMBER = "GEM/2026/B/5551234"
CLOSES = utcnow() + timedelta(days=5)


@pytest.fixture
def save(db, company):
    def run(source="api", number=NUMBER, actor=None, **fields):
        bid, outcome = apply_record(
            db,
            company_id=company.id,
            record=BidRecord(bid_number=number, **fields),
            source=source,
            actor=actor,
            reason="test",
        )
        db.commit()
        return bid, outcome

    return run


def test_repeating_a_record_changes_nothing(db, save):
    bid, first = save(quantity=Decimal("500"), closes_at=CLOSES)
    _, second = save(quantity=Decimal("500.000"), closes_at=CLOSES)
    assert (first, second, bid.version_no) == ("created", "unchanged", 1)


def test_change_makes_a_version_with_differences(db, save):
    save(quantity=500, title="Chairs")
    bid, outcome = save(quantity=700, title="Chairs")
    version = db.scalar(select(BidVersion).where(BidVersion.bid_id == bid.id, BidVersion.version_no == 2))
    assert outcome == "updated"
    assert version.changes == {"quantity": {"old": "500", "new": "700"}}
    assert version.is_material and version.data["quantity"] == "700"


def test_blank_from_a_source_never_erases_a_value(save):
    save(quantity=500)
    bid, outcome = save(title="Chairs")
    assert (bid.quantity, bid.title, outcome) == (500, "Chairs", "updated")


def test_resync_keeps_a_manual_correction_until_the_source_changes(save, executive):
    save(quantity=500)
    save(source=MANUAL_EDIT, actor=executive, quantity=50)
    bid, outcome = save(quantity=500)
    assert (bid.quantity, outcome) == (50, "unchanged")
    bid, outcome = save(quantity=60)
    assert (bid.quantity, outcome) == (60, "updated")


@pytest.mark.parametrize("status", ["PREPARING", "RATE_PENDING", "READY_TO_SUBMIT"])
def test_material_change_needs_approval_again(db, save, executive, status):
    bid, _ = save(quantity=500)
    bid.status, bid.owner_id = status, executive.id
    bid.documents_ready_at = bid.rate_approved_at = utcnow()
    db.commit()
    save(quantity=900)
    assert bid.status == "GO_PENDING" and bid.changed_since_approval
    assert bid.rate_approved_at is None and bid.documents_ready_at is None
    message = db.scalar(select(Notification.message).where(Notification.user_id == executive.id))
    assert "quantity" in message and "approval" in message


@pytest.mark.parametrize(
    ("days", "expected"), [(3, "PREPARING"), (-2, "GO_PENDING")], ids=["extended", "brought forward"]
)
def test_only_an_earlier_deadline_is_material(db, save, executive, days, expected):
    bid, _ = save(closes_at=CLOSES)
    bid.status, bid.owner_id = "PREPARING", executive.id
    db.commit()
    save(closes_at=CLOSES + timedelta(days=days))
    assert bid.status == expected
    assert db.scalar(select(Notification.id).where(Notification.user_id == executive.id))


def test_learning_an_unknown_value_is_not_material(db, save):
    bid, _ = save()
    bid.status = "PREPARING"
    db.commit()
    save(quantity=10)
    assert bid.status == "PREPARING"


@pytest.mark.parametrize(
    "bad",
    [
        {"bid_number": "12345"},
        {"bid_number": NUMBER, "quantity": -1},
        {"bid_number": NUMBER, "estimated_value": "12.345"},
        {"bid_number": NUMBER, "closes_at": "2026-01-01T10:00:00"},
    ],
)
def test_invalid_records_are_refused(bad):
    with pytest.raises(ValidationError):
        BidRecord.model_validate(bad)


def test_text_is_cleaned():
    record = BidRecord(bid_number=" gem/2026/b/ 1234567 ", title="  A\x00B \n C ")
    assert (record.bid_number, record.title) == ("GEM/2026/B/1234567", "A B C")

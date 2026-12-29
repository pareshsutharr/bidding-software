"""Rules about results: reasons, ranks, the gap to L1, and what a result teaches our price history."""

from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import Bid, BidBidder, BidResult, PastPrice, Submission

DISQUALIFIED_REASONS = {
    "document": "Document missing or not accepted",
    "experience": "Experience or turnover not enough",
    "specification": "Product did not match the specification",
    "certificate": "Certificate expired or not valid",
    "terms": "Bid terms not accepted",
    "emd": "EMD not paid or not accepted",
    "other": "Other",
}
LOSS_REASONS = {
    "price": "Our price was higher",
    "auction": "Lost in the reverse auction",
    "preference": "Purchase preference for another bidder",
    "terms": "Decided by other bid terms",
    "other": "Other",
}
FINISHED = ("WON", "LOST", "DISQUALIFIED")
HAS_BIDDERS = ("FINANCIAL_EVALUATION", *FINISHED)
_PAISA, _TENTH = Decimal("0.01"), Decimal("0.1")


def bidders_of(db: Session, bid_ids: list[int]) -> dict[int, list[BidBidder]]:
    found: dict[int, list[BidBidder]] = {i: [] for i in bid_ids}
    query = select(BidBidder).where(BidBidder.bid_id.in_(bid_ids))
    for row in db.scalars(query.order_by(BidBidder.rank.asc().nulls_last(), BidBidder.id)):
        found[row.bid_id].append(row)
    return found


def ours(bidders: list[BidBidder]) -> BidBidder | None:
    return next((b for b in bidders if b.is_us), None)


def lowest(bidders: list[BidBidder]) -> BidBidder | None:
    """The L1 bidder: the one GeM ranks first, never simply the cheapest one on the list."""
    return next((b for b in bidders if b.rank == 1), None)


def gap_percent(bidders: list[BidBidder]) -> Decimal | None:
    """How far our price is above L1, as a share of L1. None when either price is unknown."""
    us, first = ours(bidders), lowest(bidders)
    if not us or not first or us.total is None or not first.total:
        return None
    return ((us.total - first.total) * 100 / first.total).quantize(_TENTH, ROUND_HALF_UP)


def warnings(status: str, bidders: list[BidBidder]) -> list[str]:
    """Things to check again. They never decide a result: the bid's own terms do."""
    if not bidders:
        return []
    out = []
    ranked = [b for b in bidders if b.rank is not None]
    if not any(b.rank == 1 for b in ranked):
        out.append("No bidder is marked L1, so the gap to L1 is not known.")
    priced = [b for b in ranked if b.total is not None]
    for better, worse in zip(priced, priced[1:], strict=False):
        if better.rank != worse.rank and better.total > worse.total:
            out.append(
                f"{worse.name} is cheaper than {better.name} but ranked lower. "
                "Check this, unless the bid is not decided by price alone."
            )
    us = ours(bidders)
    if us and us.rank:
        if status == "WON" and us.rank != 1:
            out.append(f"Recorded as won although we were L{us.rank}.")
        if status == "LOST" and us.rank == 1:
            out.append("Recorded as lost although we were L1.")
    return out


def clear_undone(db: Session, bid: Bid, action: str, source: str) -> None:
    """Remove facts that no longer hold after a step back. The history keeps what they were."""
    if action == "withdraw_submission":
        db.execute(delete(Submission).where(Submission.bid_id == bid.id))
        bid.submission_recorded_at = None
    elif action in ("correct_result", "reinstate"):
        db.execute(delete(PastPrice).where(PastPrice.bid_id == bid.id))
        if result := db.get(BidResult, bid.id):
            result.result_on = result.loss_reason = result.result_note = result.order_value = None
            if source not in ("WON", "LOST"):
                result.qualified = result.technical_on = None
                result.technical_reason = result.technical_note = None


def save_past_prices(db: Session, bid: Bid, user_id: int) -> int:
    """Put this result into Past Prices, but only rates that are certain.

    With one item, a bidder's rate is its total divided by the quantity. With more items the split of a
    total is not published, so only our own rates are saved, and only if our final total is what we
    submitted: after a reverse auction the rate of each item is not known.
    """
    db.execute(delete(PastPrice).where(PastPrice.bid_id == bid.id))
    result = db.get(BidResult, bid.id)
    submission = db.scalar(select(Submission).where(Submission.bid_id == bid.id))
    if bid.status not in FINISHED or bid.is_mock or not result or not submission:
        return 0
    bidders = bidders_of(db, [bid.id])[bid.id]
    us, first = ours(bidders), lowest(bidders)
    our_total = us.total if us and us.total is not None else submission.total
    lines = submission.rate_version.lines
    saved = 0
    for line in lines:
        quantity = Decimal(line["quantity"])
        if len(lines) == 1:
            our_rate = (our_total / quantity).quantize(_PAISA, ROUND_HALF_UP)
            l1_rate = (
                (first.total / quantity).quantize(_PAISA, ROUND_HALF_UP) if first and first.total else None
            )
        else:
            our_rate = Decimal(line["rate"]) if our_total == submission.rate_version.total else None
            l1_rate = our_rate if us and us.rank == 1 else None
        if our_rate is None and l1_rate is None:
            continue
        db.add(
            PastPrice(
                company_id=bid.company_id,
                bid_id=bid.id,
                item_name=line["title"][:300],
                category=(bid.category or "")[:200] or None,
                organisation=(bid.organisation or "")[:300] or None,
                state=bid.state,
                bid_number=bid.bid_number,
                quantity=quantity,
                our_rate=our_rate,
                l1_rate=l1_rate,
                decided_on=result.result_on or result.technical_on,
                created_by=user_id,
            )
        )
        saved += 1
    return saved

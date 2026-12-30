from datetime import timedelta

from app.bids import mark_missed_bids
from app.db import utcnow
from app.models import Bid, DataSource, Notification


def test_turning_the_mock_source_off_hides_mock_bids_everywhere(db, company, login, manager, make_bid):
    soon = utcnow() + timedelta(hours=5)
    source = DataSource(company_id=company.id, kind="mock", name="Mock", config={})
    db.add(source)
    real, mock = (make_bid("GO_PENDING", closes_at=soon) for _ in range(2))
    mock.is_mock, mock.state = True, "Goa"
    for bid in (real, mock, None):
        db.add(
            Notification(
                company_id=company.id, user_id=manager.id, bid_id=bid.id if bid else None, message="x"
            )
        )
    db.commit()
    client = login(manager)

    def seen():
        work, notes = client.get("/api/work").json(), client.get("/api/notifications").json()
        facets = client.get("/api/bids/facets").json()
        return (
            client.get("/api/bids").json()["total"],
            work["total"],
            client.get("/api/home").json()["in_work"],
            len(notes["items"]),
            notes["unread"],
            facets["has_mock"],
            "Goa" in facets["state"],
        )

    shown = seen()
    assert shown[0] == 2 and shown[1] == 2 and shown[3:] == (3, 3, True, True)
    source.enabled = False
    db.commit()
    hidden = seen()
    assert hidden[0] == 1 and hidden[1] == 1 and hidden[3:] == (2, 2, False, False)
    assert mark_missed_bids(db, soon + timedelta(days=1)) == 1  # the real bid only
    db.expire_all()
    assert db.get(Bid, mock.id).status == "GO_PENDING"
    source.enabled = True
    db.commit()
    assert client.get("/api/bids?closing=all").json()["total"] == 2

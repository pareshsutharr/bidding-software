from typing import Any

from sqlalchemy.orm import Session

from app.models import AuditEvent


def record(
    db: Session,
    *,
    company_id: int,
    actor_id: int | None,
    action: str,
    bid_id: int | None = None,
    reason: str | None = None,
    details: dict[str, Any] | None = None,
    is_commercial: bool = False,
) -> None:
    """Add an audit event to the caller's transaction, so it commits or rolls back with the change.

    Set is_commercial when details contain cost, margin, floor or ceiling.
    """
    db.add(
        AuditEvent(
            company_id=company_id,
            actor_id=actor_id,
            action=action,
            bid_id=bid_id,
            reason=reason,
            details=details or {},
            is_commercial=is_commercial,
        )
    )

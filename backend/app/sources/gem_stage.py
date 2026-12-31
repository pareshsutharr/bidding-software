"""Where one bid stands on GeM, asked through the same Apify tool as "Fetch bids".

The words below were seen in the tool's answers on 31 Dec 2026. Anything else is reported, never guessed.
"""

from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Any, Protocol

from app.sources.apify_gem import ApifyGateway, RunInfo, clean

FIELDS = ["bidNumber", "parentBidNumber", "status", "evaluationStage"]


class Stage(StrEnum):
    OPEN = "open"
    AWAITING = "awaiting"
    TECHNICAL = "technical"
    FINANCIAL = "financial"
    AWARDED = "awarded"
    CANCELLED = "cancelled"


STAGES = {
    "technical evaluation": Stage.TECHNICAL,
    "financial evaluation": Stage.FINANCIAL,
    "awarded": Stage.AWARDED,
}


class UnknownStage(Exception):
    """GeM's words are not ones we know."""


@dataclass(frozen=True)
class Answer:
    stage: Stage
    text: str
    auction_number: str | None


class StageSource(Protocol):
    """The few calls the tracker makes. Tests replace this, so they never cost anything."""

    def start(self, run_input: dict[str, Any], max_charge: Decimal, timeout: timedelta) -> RunInfo: ...
    def look(self, run_id: str) -> RunInfo | None: ...
    def summary(self, run: RunInfo) -> dict[str, Any] | None: ...
    def rows(self, run: RunInfo) -> list[dict[str, Any]]: ...


class StageGateway(ApifyGateway):
    def rows(self, run: RunInfo) -> list[dict[str, Any]]:
        return list(self._client.dataset(run.dataset_id).list_items(fields=FIELDS, limit=5).items)


def question(bid_number: str) -> dict[str, Any]:
    return {"bidNumber": bid_number, "maxResults": 1}


def read_answer(bid_number: str, rows: list[dict[str, Any]]) -> Answer | None:
    """None when this bid is not in the answer. A bid that became a reverse auction comes under the
    auction's own number, with ours as its parent."""
    row = next((r for r in rows if bid_number in (r.get("bidNumber"), r.get("parentBidNumber"))), None)
    if row is None:
        return None
    number = clean(row.get("bidNumber"))
    auction = number if number != bid_number else None
    status, stage = clean(row.get("status")) or "", clean(row.get("evaluationStage")) or ""
    text = (f"{stage} ({status})" if stage else status)[:200]

    def answer(found: Stage) -> Answer:
        return Answer(found, text, auction)

    if status.casefold() == "cancelled":
        return answer(Stage.CANCELLED)
    if known := STAGES.get(stage.casefold()):
        return answer(known)
    if stage.casefold() == "not evaluated" and status.casefold() in ("open", "closed"):
        if auction:
            # An auction is held between the bidders who qualified technically: it is about the price.
            return answer(Stage.FINANCIAL)
        return answer(Stage.OPEN if status.casefold() == "open" else Stage.AWAITING)
    raise UnknownStage(text or "nothing")

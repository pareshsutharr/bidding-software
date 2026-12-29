"""GeM's bids through the Apify tool automatic/gem-tenders-scraper: the calls to Apify, and what a row means.

It is an unofficial, paid tool of somebody else, not a GeM API. Field names follow its published schema,
build 0.10.3 (https://apify.com/automatic/gem-tenders-scraper.md), read on 28 Dec 2026.
"""

import re
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from typing import Any, Protocol
from urllib.parse import urlsplit

from apify_client import ApifyClient

from app.bids import BidFields, canonical
from app.config import get_settings

ACTOR = "automatic/gem-tenders-scraper"
GEM_HOST = "bidplus.gem.gov.in"

# Only these fields are requested from Apify. The actor also returns buyer and HOD emails and
# contacts; leaving them out here means they never reach this app at all.
FIELDS = [
    "bidNumber", "bidKind", "items", "boqTitle", "quantity", "ministry", "department", "startAt",
    "endAt", "status", "evaluationStage", "isBoq", "url", "source", "categoryName", "bidOpeningAt",
    "offerValidityDays", "organisation", "office", "estimatedBidValue", "emdRequired", "emdAmount",
    "epbgRequired", "epbgPercent", "minimumTurnover", "pastExperienceYears", "pastPerformancePercent",
    "bidToRaEnabled", "typeOfBid", "evaluationMethod", "primaryProductCategory", "detailsParsed",
    "detailsError", "eligibility", "requiredDocumentsText", "mseRelaxation", "startupRelaxation",
    "documentLinks", "boqLineItems", "boqLineItemsError",
]  # fmt: skip
EMAIL = re.compile(r"[\w.+-]+(?:@|\s*[\[(]at[\])]\s*)[\w-]+(?:(?:\.|\s*[\[(]dot[\])]\s*)[\w-]+)+", re.I)


@dataclass(frozen=True)
class RunInfo:
    id: str
    status: str  # READY, RUNNING, SUCCEEDED, FAILED, TIMED-OUT, ABORTED, ...
    dataset_id: str
    store_id: str
    cost_usd: Decimal | None
    cost_final: bool = True  # Apify adds charges to the total a little after the run ends

    @property
    def finished(self) -> bool:
        return self.status in ("SUCCEEDED", "FAILED", "TIMED-OUT", "ABORTED")


class Gateway(Protocol):
    """The few Apify calls we make. Tests replace this, so they never cost anything."""

    def start(self, run_input: dict[str, Any], max_charge: Decimal, timeout: timedelta) -> RunInfo: ...
    def look(self, run_id: str) -> RunInfo | None: ...
    def abort(self, run_id: str) -> None: ...
    def summary(self, run: RunInfo) -> dict[str, Any] | None: ...
    def items(self, run: RunInfo, offset: int, limit: int) -> list[dict[str, Any]]: ...


class ApifyGateway:
    def __init__(self) -> None:
        settings = get_settings()
        token = settings.apify_token.get_secret_value()
        # Starting a run costs money, so a start is never repeated automatically.
        self._starter = ApifyClient(token, api_url=settings.apify_url, max_retries=0)
        self._client = ApifyClient(token, api_url=settings.apify_url, max_retries=1)

    @staticmethod
    def _info(run: Any) -> RunInfo:
        cost = run.usage_total_usd
        return RunInfo(
            id=run.id,
            status=str(getattr(run.status, "value", run.status)),
            dataset_id=run.default_dataset_id,
            store_id=run.default_key_value_store_id,
            cost_usd=None if cost is None else Decimal(str(cost)),
            cost_final=run.charged_event_counts == run.accounted_charged_event_counts,
        )

    def start(self, run_input: dict[str, Any], max_charge: Decimal, timeout: timedelta) -> RunInfo:
        run = self._starter.actor(ACTOR).start(
            run_input=run_input, max_total_charge_usd=max_charge, memory_mbytes=1024, run_timeout=timeout
        )
        return self._info(run)

    def look(self, run_id: str) -> RunInfo | None:
        run = self._client.run(run_id).get()
        return self._info(run) if run else None

    def abort(self, run_id: str) -> None:
        self._client.run(run_id).abort()

    def summary(self, run: RunInfo) -> dict[str, Any] | None:
        record = self._client.key_value_store(run.store_id).get_record("OUTPUT")
        value = record.get("value") if record else None
        return value if isinstance(value, dict) else None

    def items(self, run: RunInfo, offset: int, limit: int) -> list[dict[str, Any]]:
        page = self._client.dataset(run.dataset_id).list_items(fields=FIELDS, offset=offset, limit=limit)
        return list(page.items)


def clean(value: Any) -> str | None:
    """Text from the source, without email addresses."""
    if not isinstance(value, str):
        return None
    return EMAIL.sub("[email removed]", value).replace("\x00", "").strip() or None


def number(value: Any, places: str = "0.01") -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        parsed = Decimal(str(value).replace(",", "").strip())
        return parsed.quantize(Decimal(places)) if parsed.is_finite() and parsed >= 0 else None
    except ArithmeticError:
        return None


def flag(value: Any) -> bool | None:
    return value if isinstance(value, bool) else None


def web_link(value: Any, gem_only: bool = False) -> str | None:
    """A link that is safe to show. Anything but http(s), such as javascript:, is dropped."""
    if not isinstance(value, str):
        return None
    try:
        parts = urlsplit(value.strip())
        host = parts.hostname or ""
    except ValueError:
        return None
    if parts.scheme not in ("https", "http") or not host or "@" in parts.netloc:
        return None
    if gem_only and host != "gem.gov.in" and not host.endswith(".gem.gov.in"):
        return None
    return value.strip()


def convert(row: dict[str, Any]) -> dict[str, Any]:
    """One actor row in our field names. Unknown stays None; nothing is inferred."""
    title = clean(row.get("items")) or clean(row.get("boqTitle"))
    quantity = number(row.get("quantity"), "0.001") or None  # a published zero is not a usable quantity
    emd = number(row.get("emdAmount"))
    if emd is None and row.get("emdRequired") is False:
        emd = Decimal(0)  # the document says outright that no deposit is needed
    auction = True if "everse" in str(row.get("bidKind")) else flag(row.get("bidToRaEnabled"))
    eligibility = row.get("eligibility") if isinstance(row.get("eligibility"), dict) else {}
    category = clean(row.get("primaryProductCategory"))
    record = {
        "bid_number": row.get("bidNumber"),
        "title": title[:1999] + "…" if title and len(title) > 2000 else title,
        "category": category[:2000] if category else None,
        "ministry": clean(row.get("ministry")),
        "department": clean(row.get("department")),
        "organisation": clean(row.get("organisation")),
        "quantity": quantity,
        "estimated_value": number(row.get("estimatedBidValue")),
        "emd_amount": emd,
        "bid_type": "boq" if row.get("isBoq") is True else None,
        "reverse_auction": auction,
        "published_at": row.get("startAt"),
        "closes_at": row.get("endAt"),
    }
    shared = ("quantity", "estimated_value", "emd_amount", "organisation", "category", "reverse_auction")
    record["details"] = {
        **{key: record[key] for key in shared},
        "published_at": _utc(row.get("startAt")),
        "closes_at": _utc(row.get("endAt")),
        "opening_at": _utc(row.get("bidOpeningAt")),
        "items": title,
        "listing_category": clean(row.get("categoryName")),
        "gem_status": clean(row.get("status")),
        "evaluation_stage": clean(row.get("evaluationStage")),
        "document_url": web_link(row.get("url"), gem_only=True),
        "validity_days": number(row.get("offerValidityDays"), "1"),
        "office": clean(row.get("office")),
        "emd_required": flag(row.get("emdRequired")),
        "epbg_required": flag(row.get("epbgRequired")),
        "epbg_percent": number(row.get("epbgPercent")),
        "minimum_turnover": number(row.get("minimumTurnover")),
        "experience_years": number(row.get("pastExperienceYears"), "1"),
        "past_performance_percent": number(row.get("pastPerformancePercent")),
        "packet_type": clean(row.get("typeOfBid")),
        "evaluation_method": clean(row.get("evaluationMethod")),
        "mse_relaxation": clean(row.get("mseRelaxation")) or _yes_no(eligibility.get("mseRelaxation")),
        "startup_relaxation": clean(row.get("startupRelaxation"))
        or _yes_no(eligibility.get("startupRelaxation")),
        "mse_preference": flag(eligibility.get("msePurchasePreference")),
        "mii_preference": flag(eligibility.get("miiPurchasePreference")),
        "emd_exemption": flag(eligibility.get("emdExemptionAvailable")),
        "required_documents": clean(row.get("requiredDocumentsText")),
        "links": _links(row.get("documentLinks")),
        "boq": _boq(row.get("boqLineItems")),
        "boq_error": clean(row.get("boqLineItemsError")),
        "document_read": row.get("detailsParsed") is True,
    }
    return record


def _yes_no(value: Any) -> str | None:
    return ("Yes" if value else "No") if isinstance(value, bool) else None


def _utc(value: Any) -> str | None:
    try:
        return canonical(BidFields(closes_at=value).closes_at)
    except ValueError:
        return None  # BidRecord reports a bad start or end date for the row


def _dicts(value: Any) -> list[dict[str, Any]]:
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _links(value: Any) -> list[dict[str, Any]] | None:
    if not isinstance(value, list):
        return None
    return [{"url": u, "page": v.get("page")} for v in _dicts(value) if (u := web_link(v.get("url")))]


def _boq(value: Any) -> list[dict[str, Any]] | None:
    if not isinstance(value, list):
        return None
    names = {
        "itemNumber": "number", "title": "title", "description": "description", "quantity": "quantity",
        "unit": "unit", "consigneeId": "consignee", "deliveryPeriodDays": "delivery_days",
    }  # fmt: skip
    # Quantities stay as published text; a person confirms BOQ quantities before use.
    return [{ours: clean(v.get(theirs)) for theirs, ours in names.items()} for v in _dicts(value)]

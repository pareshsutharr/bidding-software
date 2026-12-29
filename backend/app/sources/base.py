from collections.abc import Iterator
from typing import Any, Protocol


class BidSource(Protocol):
    """Where bids come from. Sources only read; validation and saving happen in app.ingestion.

    `fetch` yields plain dictionaries using BidRecord field names. A row may be invalid: ingestion
    reports it and carries on. Raise an exception only when the source as a whole cannot be read.

    A row may also have a "details" key: extra facts to store for this source (see app.details).
    """

    key: str  # recorded on each version, and used to tell what this source changed
    is_mock: bool

    def fetch(self) -> Iterator[dict[str, Any]]: ...

"""The button "Fetch bids": new bids for every active keyword, through a paid tool at Apify.

This server never contacts GeM itself. One press goes through the active keywords one after the other, with
one Apify run for each. The worker starts the run, saves bids while they come in, and goes on with the next
keyword. Where it is stands in the source's `config`, so a restart loses nothing. Apify remembers what each
keyword gave before, so a later press brings, and costs, only new and changed bids.
"""

import hashlib
import logging
import secrets
from datetime import date, datetime, timedelta
from decimal import ROUND_DOWN, Decimal
from typing import Any, Literal

from apify_client.errors import ApifyApiError
from impit import ConnectError
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import DataError
from sqlalchemy.orm import Session

from app import audit, jobs
from app.alerts import Kind, notify, people_with
from app.bids import BidRecord, apply_record
from app.config import get_settings
from app.db import utcnow
from app.details import APIFY, save_details
from app.errors import Conflict
from app.models import Bid, BidSourceDetails, DataSource, Keyword, SyncRun, User
from app.permissions import Permission
from app.reading import save_listed
from app.scoring import _squash, has_word
from app.sources.apify_gem import ApifyGateway, Gateway, RunInfo, clean, convert
from app.timezone import IST

log = logging.getLogger("apify")
KIND = "apify_gem"
MOST_BIDS = 750  # for one keyword. The tool gives no more than this with details
PAGE = 50
RUN_TIMEOUT = timedelta(hours=1)
SAME_WORD_AFTER = timedelta(minutes=15)
DAILY_HOUR = 8  # in India
KEEP_TRYING = timedelta(days=2)  # when Apify does not answer: what a run found is paid for, so do not lose it
# What the tool charged on 28 Dec 2026, for a first idea of the cost. The real one comes from Apify later.
START_COST, BID_COST, DETAILS_COST = Decimal("0.005"), Decimal("0.001"), Decimal("0.003")
LEAST_CHARGE = Decimal("0.02")

UNCLEAR = "It is unclear whether this run started. See the list of runs in Apify before you fetch again."

NO_ANSWER = "Apify does not answer right now. The app keeps trying."

State = Literal["running", "stopped", "finished"]


class Counts(BaseModel):
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    left_out: int = 0
    failed: int = 0


class Fetch(BaseModel):
    """One press of the button."""

    by: int
    words: list[str]  # still to do, the first one is being fetched
    of: int
    state: State = "running"
    stop: bool = False  # someone pressed Stop
    message: str = ""  # why it stopped
    notes: list[str] = Field(default_factory=list)
    counts: Counts = Field(default_factory=Counts)
    at: datetime
    # The Apify run of the first word:
    run_id: int | None = None
    read: int = 0  # rows that are saved
    cost: Decimal = Decimal(0)
    ended: bool = False  # it was over when we looked last time, and gave no more rows
    misses: int = 0


class Config(BaseModel):
    daily_limit_usd: Decimal = Field(Decimal("1.00"), ge=0, le=100, decimal_places=2)
    monthly_limit_usd: Decimal = Field(Decimal("5.00"), ge=0, le=1000, decimal_places=2)
    feed: str = Field(default_factory=lambda: secrets.token_hex(4))  # Apify's memory is kept under this name
    searched: dict[str, datetime] = Field(default_factory=dict)  # when each keyword was fetched to its end
    left_out: dict[str, list[str]] = Field(
        default_factory=dict
    )  # each keyword's words to leave out, last time
    fresh: dict[str, int] = Field(default_factory=dict)  # how often a keyword had to start from nothing
    unsettled: list[int] = Field(default_factory=list)  # runs whose real cost is not known yet
    fetch: Fetch | None = None
    daily: bool = False  # press the button by itself every morning. Off until an admin turns it on
    daily_by: int | None = None
    daily_on: date | None = None  # the last day it was done
    daily_problem: str = ""  # why it could not start that day


def make_gateway() -> Gateway:
    return ApifyGateway()


def connected() -> bool:
    return bool(get_settings().apify_token.get_secret_value())


def not_ready(source: DataSource | None) -> str | None:
    """Why nothing can be fetched, in words for the screen."""
    if not connected():
        return "The Apify token is missing. Put it after APIFY_TOKEN= in the .env file, then restart the app."
    if source is not None and not source.enabled:
        return "An admin has turned this off in Settings, Fetching bids."
    return None


# --- the source and its settings ----------------------------------------------------------------------


def find_source(db: Session, company_id: int) -> DataSource | None:
    query = select(DataSource).where(DataSource.company_id == company_id, DataSource.kind == KIND)
    return db.scalar(query.execution_options(populate_existing=True))  # another process may have changed it


def read_config(source: DataSource | None) -> Config:
    return Config.model_validate(source.config if source else {})


def _lock(db: Session, company_id: int) -> tuple[DataSource, Config]:
    db.execute(select(func.pg_advisory_xact_lock(727003)))  # so that two people cannot make the row twice
    source = find_source(db, company_id)
    if source is None:
        source = DataSource(company_id=company_id, kind=KIND, name="GeM bids through Apify", config={})
        db.add(source)
        db.flush()
    db.refresh(source, with_for_update=True)
    return source, read_config(source)


def _write(source: DataSource, config: Config) -> None:
    source.config = config.model_dump(mode="json")


def change(db: Session, admin: User, enabled: bool, daily: Decimal, monthly: Decimal) -> None:
    source, config = _lock(db, admin.company_id)
    source.enabled = enabled
    _write(source, config.model_copy(update={"daily_limit_usd": daily, "monthly_limit_usd": monthly}))
    details = {"enabled": enabled, "daily_limit_usd": str(daily), "monthly_limit_usd": str(monthly)}
    audit.record(
        db, company_id=admin.company_id, actor_id=admin.id, action="gem.limits_changed", details=details
    )


def set_daily(db: Session, admin: User, on: bool) -> None:
    source, config = _lock(db, admin.company_id)
    now = utcnow().astimezone(IST)
    # Turned on after this hour, it begins tomorrow: the switch itself never spends money.
    done = now.date() if on and now.hour >= DAILY_HOUR else None
    _write(
        source,
        config.model_copy(update={"daily": on, "daily_by": admin.id, "daily_on": done, "daily_problem": ""}),
    )
    audit.record(
        db, company_id=admin.company_id, actor_id=admin.id, action="gem.daily_changed", details={"on": on}
    )


def spent(db: Session, company_id: int) -> tuple[Decimal, Decimal]:
    """Today's and this month's spending in IST. A run without a known cost counts at its maximum."""
    day = utcnow().astimezone(IST).replace(hour=0, minute=0, second=0, microsecond=0)

    def since(start: datetime) -> Decimal:
        total = func.sum(func.coalesce(SyncRun.cost_usd, SyncRun.max_charge_usd, 0))
        where = (SyncRun.company_id == company_id, SyncRun.started_at >= start)
        return db.scalar(select(total).where(*where)) or Decimal(0)

    return since(day), since(day.replace(day=1))


def room(db: Session, company_id: int, config: Config) -> tuple[Decimal, str]:
    """What may still be spent, and which limit says so."""
    today, month = spent(db, company_id)
    by_day, by_month = config.daily_limit_usd - today, config.monthly_limit_usd - month
    return (by_day, "today") if by_day <= by_month else (by_month, "this month")


def _limit_reached(when: str) -> str:
    return f"The Apify limit for {when} is reached. An admin can change it in Settings, Fetching bids."


def active_words(db: Session, company_id: int) -> dict[str, dict[str, Any]]:
    """Each active keyword once, with the words that every keyword of that text leaves out."""
    words: dict[str, dict[str, Any]] = {}
    query = select(Keyword).where(Keyword.company_id == company_id, Keyword.enabled).order_by(Keyword.id)
    for keyword in db.scalars(query):
        if word := words.get(_squash(keyword.text)):
            word["leave_out"] = [w for w in word["leave_out"] if w in keyword.exclude]
        else:
            words[_squash(keyword.text)] = {"text": keyword.text, "leave_out": list(keyword.exclude)}
    return words


# --- the button ---------------------------------------------------------------------------------------


def start(db: Session, user: User) -> None:
    """Only notes down what to do. The worker does it. The caller commits."""
    source, config = _lock(db, user.company_id)
    if problem := not_ready(source):
        raise Conflict(problem)
    if config.fetch and config.fetch.state == "running":
        return
    words = active_words(db, user.company_id)
    if not words:
        raise Conflict("No keyword is active. Turn one on under Keywords & Criteria.")
    left, when = room(db, user.company_id, config)
    if left < LEAST_CHARGE:
        raise Conflict(_limit_reached(when))
    now = utcnow()
    recent = {key for key, at in config.searched.items() if now - at < SAME_WORD_AFTER}
    due = [word["text"] for key, word in words.items() if key not in recent]
    if not due:
        again = min(config.searched[key] for key in words) + SAME_WORD_AFTER
        raise Conflict(
            "All your keywords were fetched minutes ago, and their bids are in the app. "
            f"You can fetch again at {again.astimezone(IST):%H:%M}."
        )
    config.fetch = Fetch(by=user.id, words=due, of=len(due), at=now)
    _write(source, config)
    audit.record(
        db,
        company_id=user.company_id,
        actor_id=user.id,
        action="gem.fetch_started",
        details={"keywords": len(due)},
    )


def stop(db: Session, user: User) -> None:
    source, config = _lock(db, user.company_id)
    if config.fetch and config.fetch.state == "running":
        config.fetch.stop = True
        _write(source, config)


# --- the worker ---------------------------------------------------------------------------------------


def start_daily(db: Session) -> int:
    """Presses the button once a day, if an admin asked for that. If this computer was off in the morning,
    it is done as soon as the app runs again that day. All limits hold as for a person."""
    now = utcnow().astimezone(IST)
    if now.hour < DAILY_HOUR:
        return 0
    wanted = select(DataSource.company_id).where(
        DataSource.kind == KIND, DataSource.enabled, DataSource.config["daily"].astext == "true"
    )
    companies, started = list(db.scalars(wanted)), 0
    for company_id in companies:
        source, config = _lock(db, company_id)
        user = db.get(User, config.daily_by) if config.daily_by else None
        if not config.daily or config.daily_on == now.date() or user is None:
            db.commit()
            continue
        _write(source, config.model_copy(update={"daily_on": now.date(), "daily_problem": ""}))
        db.commit()
        try:
            start(db, user)
            started += 1
        except Conflict as exc:
            db.rollback()
            source, config = _lock(db, company_id)
            _write(source, config.model_copy(update={"daily_problem": exc.message}))
        db.commit()
    return started


def advance(db: Session) -> bool:
    """One small step of each running fetch. It never waits for a run, so other work goes on."""
    running = select(DataSource.company_id).where(
        DataSource.kind == KIND, DataSource.config["fetch"]["state"].astext == "running"
    )
    companies = list(db.scalars(running))
    db.commit()
    for company_id in companies:
        fetch = read_config(find_source(db, company_id)).fetch
        assert fetch is not None  # noqa: S101
        run = db.get(SyncRun, fetch.run_id) if fetch.run_id else None
        db.commit()  # nothing is locked while Apify is asked
        if run is None:
            _begin_word(db, company_id, fetch)
        elif run.external_run_id is None:
            # We stopped between asking Apify to start and saving the answer. Do not risk paying again.
            _end_run(db, company_id, "failed", UNCLEAR)
            _end(db, company_id, UNCLEAR)
        elif utcnow() - fetch.at >= timedelta(seconds=min(60, 5 * fetch.misses)):
            _look(db, company_id, fetch, run)
    return bool(companies)


def _change_fetch(db: Session, company_id: int, **changes: Any) -> None:
    source, config = _lock(db, company_id)
    if config.fetch:
        config.fetch = config.fetch.model_copy(update={"at": utcnow(), **changes})
        _write(source, config)
    db.commit()


def _end(db: Session, company_id: int, message: str = "") -> None:
    source, config = _lock(db, company_id)
    if fetch := config.fetch:
        fetch.state, fetch.message, fetch.at = "stopped" if message else "finished", message, utcnow()
        fetch.run_id = None
        _write(source, config)
        details = {"state": fetch.state, "message": message, **fetch.counts.model_dump()}
        audit.record(db, company_id=company_id, actor_id=fetch.by, action="gem.fetch_ended", details=details)
    db.commit()


def _begin_word(db: Session, company_id: int, fetch: Fetch) -> None:
    if fetch.stop:
        return _end(db, company_id, "Someone pressed Stop.")
    if not fetch.words:
        return _end(db, company_id)
    word = fetch.words[0]
    if not 3 <= len(word) <= 100:
        note = f"“{word}” was left out: the search needs 3 to 100 letters."
        return _change_fetch(db, company_id, words=fetch.words[1:], notes=[*fetch.notes, note])
    source, config = _lock(db, company_id)
    left, when = room(db, company_id, config)
    problem = not_ready(source) or (_limit_reached(when) if left < LEAST_CHARGE else None)
    if problem:
        db.rollback()
        return _end(db, company_id, problem)
    # Apify does not send a bid twice. So when a word is no longer left out, it has to start from nothing.
    key = _squash(word)
    leave_out = active_words(db, company_id).get(key, {}).get("leave_out", [])
    if set(config.left_out.get(key, [])) - set(leave_out):
        config.fresh[key] = config.fresh.get(key, 0) + 1
    config.left_out[key] = leave_out
    asked = run_input(word, f"{config.feed}-{config.fresh.get(key, 0)}")
    # Each keyword gets its part of what is left, so that the first one cannot use up everything.
    share = min(left, max(LEAST_CHARGE, (left / len(fetch.words)).quantize(Decimal("0.01"), ROUND_DOWN)))
    # The money is reserved first, so that a crash can never hide a run.
    run = SyncRun(company_id=company_id, source_id=source.id, status="running", max_charge_usd=share)
    db.add(run)
    db.flush()
    # From the locked row: someone may have pressed Stop in this very moment.
    config.fetch = (config.fetch or fetch).model_copy(
        update={"run_id": run.id, "read": 0, "cost": START_COST, "ended": False, "misses": 0, "at": utcnow()}
    )
    _write(source, config)
    db.commit()
    try:
        started = make_gateway().start(asked, share, RUN_TIMEOUT)
    except Exception as exc:
        log.warning("apify start failed: %s", type(exc).__name__)
        text = _why_not_started(exc)
        # Without a clear no, a run may have started. It then counts at its maximum, and is not repeated.
        _end_run(db, company_id, "failed", text or UNCLEAR, cost=Decimal(0) if text else None)
        return _end(db, company_id, text or UNCLEAR)
    db.get_one(SyncRun, run.id).external_run_id = started.id
    db.commit()


def run_input(word: str, feed: str) -> dict[str, Any]:
    name = hashlib.sha256(_squash(word).encode()).hexdigest()[:16]
    return {
        "keyword": word,
        "status": "open",
        "maxResults": MOST_BIDS,
        "includeDetails": True,
        "includeEligibility": True,
        "includeQualificationText": True,
        "includeDocumentLinks": True,
        "includeBoqLineItems": True,
        "onlyNewSinceLastRun": True,
        "stateKey": f"gem-bids-{feed}-{name}",
    }


def _look(db: Session, company_id: int, fetch: Fetch, run: SyncRun) -> None:
    """Save the rows that came since the last look, and see whether the run is over."""
    external = str(run.external_run_id)
    summary = None
    try:
        gateway = make_gateway()
        info = gateway.look(external)
        if info is None:
            raise LookupError("Apify no longer has this run")
        if fetch.stop and not info.finished:
            gateway.abort(external)
            return  # what was found until now is paid for, and saved with the next looks
        rows = gateway.items(info, fetch.read, PAGE)
        if info.finished and not rows and fetch.ended:
            summary = gateway.summary(info) or {}
    except Exception as exc:
        log.warning("apify run %s could not be read: %s", run.id, type(exc).__name__)
        if not fetch.stop and utcnow() - run.started_at < KEEP_TRYING:
            return _change_fetch(db, company_id, misses=fetch.misses + 1)
        text = "Apify does not answer. See the list of runs in Apify."
        _end_run(db, company_id, "failed", text)
        return _end(db, company_id, text)
    if rows:
        _save_rows(db, company_id, rows)
    elif not info.finished:
        _change_fetch(db, company_id, misses=0)
    elif not fetch.ended:
        _change_fetch(db, company_id, ended=True)  # the last rows can turn up a moment after the end
    else:
        _end_word(db, company_id, fetch, info, summary or {})


def _save_rows(db: Session, company_id: int, rows: list[dict[str, Any]]) -> None:
    """The rows and the place in the list are saved together, so each row is taken once."""
    source, config = _lock(db, company_id)
    fetch = config.fetch
    assert fetch is not None  # noqa: S101
    word = fetch.words[0]
    leave_out = active_words(db, company_id).get(_squash(word), {}).get("leave_out", [])
    actor = db.get(User, fetch.by)
    counts = fetch.counts.model_dump()
    for row in rows:
        fetch.cost += BID_COST + (DETAILS_COST if row.get("detailsParsed") is True else 0)
        title = _squash(f"{row.get('items') or ''} {row.get('boqTitle') or ''}")
        # A reverse auction belongs to a bid that has its own place in the list.
        if "/B/" not in str(row.get("bidNumber")) or any(has_word(title, w) for w in leave_out):
            counts["left_out"] += 1
            continue
        try:
            with db.begin_nested():
                counts[_save(db, company_id, actor, row)] += 1
        except (ValidationError, DataError):
            counts["failed"] += 1
            name = (clean(row.get("bidNumber")) or "A row without a bid number")[:60]
            fetch.notes.append(f"{name} was not saved: a value is not valid.")
    fetch.counts, fetch.read, fetch.at = Counts(**counts), fetch.read + len(rows), utcnow()
    fetch.misses, fetch.notes = 0, fetch.notes[-50:]
    _write(source, config)
    jobs.enqueue(db, "rescore", {}, dedupe_key="rescore")
    db.commit()


def _save(db: Session, company_id: int, actor: User | None, row: dict[str, Any]) -> str:
    values = convert(row)
    details = values.pop("details")
    number = BidRecord(bid_number=values["bid_number"]).bid_number
    known = db.scalar(select(Bid).where(Bid.company_id == company_id, Bid.bid_number == number))
    if known:  # the PDF and people know better, except about a closing time that was moved
        values = {
            k: v
            for k, v in values.items()
            if k in ("bid_number", "closes_at") or (v is not None and getattr(known, k) is None)
        }
    record = BidRecord.model_validate({k: v for k, v in values.items() if v is not None})
    bid, outcome = apply_record(db, company_id=company_id, record=record, source=APIFY, actor=actor)
    listed = BidSourceDetails.data["required_documents"].astext
    before = db.scalar(
        select(listed).where(BidSourceDetails.bid_id == bid.id, BidSourceDetails.source == APIFY)
    )
    save_details(db, bid, APIFY, details)
    papers = details["required_documents"]
    if papers and papers != before:  # the same list again must not bring back what a person removed
        save_listed(db, bid, papers)
    return outcome


def _end_word(db: Session, company_id: int, fetch: Fetch, info: RunInfo, summary: dict[str, Any]) -> None:
    word = fetch.words[0]
    run = db.get(SyncRun, fetch.run_id)
    most = run.max_charge_usd if run else None
    used_up = most is not None and fetch.cost + BID_COST + DETAILS_COST > most  # not enough for one more bid
    status, note, goes_on = judge(info, summary, fetch.read, used_up)
    if fetch.stop:
        status, note, goes_on = "partial", "Someone pressed Stop.", False
    _end_run(db, company_id, status, note, cost=max(fetch.cost, info.cost_usd or Decimal(0)))
    if not goes_on:
        if summary.get("reasonCode") == "sourceBlocked" or summary.get("stopReason") == "fetchError":
            admins = people_with(db, company_id, Permission.MANAGE_SETTINGS)
            text = f"Fetching bids stopped at “{word}”: {note}"
            notify(db, company_id, admins, Kind.SYSTEM, text, link="/settings?tab=sources")
        return _end(db, company_id, note)
    source, config = _lock(db, company_id)
    if config.fetch:
        config.fetch.words, config.fetch.run_id = config.fetch.words[1:], None
        if note:
            config.fetch.notes.append(f"“{word}”: {note}")
        else:
            config.searched[_squash(word)] = utcnow()
            source.last_success_at = utcnow()
        _write(source, config)
    db.commit()


def judge(info: RunInfo, summary: dict[str, Any], rows: int, used_up: bool) -> tuple[str, str, bool]:
    """What really happened: the status, what a person should know, and whether to go on with the next word.
    A run counts as complete only when there is evidence for it."""
    reason, stopped = summary.get("reasonCode"), summary.get("stopReason")
    some = "partial" if rows else "failed"
    if reason == "sourceBlocked":
        return "failed", "GeM did not let Apify in. Try again later.", False
    if stopped == "fetchError":
        return some, "GeM stopped answering Apify part-way. Try again later.", False
    if used_up:
        return "partial", "its part of the spending limit is used up. Fetch again for more.", True
    if info.status != "SUCCEEDED":
        how = {"TIMED-OUT": "ran out of time", "ABORTED": "was stopped in Apify"}.get(info.status, "failed")
        return some, f"The Apify run {how}.", False
    if not summary:
        return "partial", "Apify gave no summary, so there may be more bids.", True
    if rows >= MOST_BIDS:
        return "partial", f"stopped at {MOST_BIDS} bids. Fetch again for more.", True
    if stopped not in (None, "complete"):
        return "partial", f"ended early ({clean(str(stopped))[:60]}). There may be more bids.", True
    return "succeeded", "", True


def _end_run(db: Session, company_id: int, status: str, note: str, cost: Decimal | None = None) -> None:
    source, config = _lock(db, company_id)
    fetch = config.fetch
    run = db.get(SyncRun, fetch.run_id) if fetch and fetch.run_id else None
    if run:
        run.status, run.error, run.finished_at = status, note or None, utcnow()
        run.cost_usd = cost
        if run.external_run_id:
            config.unsettled = [*config.unsettled, run.id][-20:]
            _write(source, config)
    db.commit()


def settle_costs(db: Session) -> None:
    """Put in what finished runs really cost. Apify's total is final only a little after a run ends."""
    rows = db.scalars(select(DataSource).where(DataSource.kind == KIND)).all()
    waiting = {s.company_id: read_config(s).unsettled for s in rows}
    db.commit()
    for company_id, ids in waiting.items():
        for run_id in ids if connected() else []:
            run = db.get_one(SyncRun, run_id)
            external, ended = str(run.external_run_id), run.finished_at or utcnow()
            db.commit()
            try:
                info = make_gateway().look(external)
            except Exception as exc:
                log.warning("cost of apify run %s not read: %s", run_id, type(exc).__name__)
                continue
            final = info and info.finished and info.cost_final and info.cost_usd is not None
            if not final and utcnow() - ended < timedelta(days=1):
                continue
            source, config = _lock(db, company_id)
            if final and info:
                db.get_one(SyncRun, run_id).cost_usd = info.cost_usd
            config.unsettled = [i for i in config.unsettled if i != run_id]
            _write(source, config)
            db.commit()


def _why_not_started(exc: Exception) -> str | None:
    """A reason that shows for certain that nothing was started or charged. Otherwise None."""
    if isinstance(exc, ConnectError):
        return "Apify could not be reached. Check the internet connection, then fetch again."
    code = getattr(exc, "status_code", 500) if isinstance(exc, ApifyApiError) else 500
    known = {
        401: "Apify did not accept the token. Check APIFY_TOKEN in the .env file.",
        402: "Apify says that your account has no credit left.",
        403: "Your Apify token may not run this tool, or your account has no credit left.",
    }
    return known.get(code, f"Apify did not start the run (answer {code}).") if code < 500 else None

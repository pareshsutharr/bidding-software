"""Database tables. docs/data-model.md explains how they fit together."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_N_name)s",
            "pk": "pk_%(table_name)s",
        }
    )
    type_annotation_map = {
        datetime: DateTime(timezone=True),
        dict[str, Any]: JSONB,
        list[str]: ARRAY(String(20)),
    }


def pk() -> Mapped[int]:
    return mapped_column(BigInteger, primary_key=True, autoincrement=True)


def company_fk() -> Mapped[int]:
    return mapped_column(ForeignKey("companies.id"), index=True)


def created() -> Mapped[datetime]:
    return mapped_column(server_default=func.now())


class Company(Base):
    __tablename__ = "companies"
    id: Mapped[int] = pk()
    name: Mapped[str] = mapped_column(String(200))
    # Who must use a phone code at login: nobody, deciders (managers and admins) or everyone
    phone_code_for: Mapped[str] = mapped_column(String(20), server_default="nobody", default="nobody")
    # AI mode (ai_reader.py): whether AI reads documents by itself, how much, and why it has to wait now
    ai_mode: Mapped[bool] = mapped_column(server_default=text("false"), default=False)
    ai_reads_per_day: Mapped[int] = mapped_column(server_default="50", default=50)
    ai_usd_per_month: Mapped[Decimal] = mapped_column(Numeric(8, 2), server_default="20", default=Decimal(20))
    ai_paused_until: Mapped[datetime | None]
    ai_pause_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created()
    __table_args__ = (
        CheckConstraint("phone_code_for IN ('nobody', 'deciders', 'everyone')", name="phone_code_for"),
    )


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = pk()
    company_id: Mapped[int] = company_fk()
    email: Mapped[str] = mapped_column(String(254), unique=True)  # always lower case
    name: Mapped[str] = mapped_column(String(120))
    password_hash: Mapped[str] = mapped_column(String(255))
    roles: Mapped[list[str]]
    is_active: Mapped[bool] = mapped_column(server_default=text("true"), default=True)
    # Kinds of alert this person does not want, for each channel: {"email": ["new_bid"]}
    muted_alerts: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"), default=dict)
    # Phone code at login. The keys are encrypted. A pending one counts only after its first code.
    phone_secret: Mapped[str | None] = mapped_column(String(255))
    phone_secret_pending: Mapped[str | None] = mapped_column(String(255))
    phone_code_at: Mapped[datetime | None]  # when it was turned on; null = off
    phone_code_step: Mapped[int | None] = mapped_column(BigInteger)  # the last code used, so none works twice
    created_at: Mapped[datetime] = created()
    __table_args__ = (
        CheckConstraint(
            "cardinality(roles) > 0 AND roles <@ ARRAY['executive','manager','admin']::varchar[]",
            name="valid_roles",
        ),
    )

    @property
    def phone_code(self) -> bool:
        return self.phone_code_at is not None


class RecoveryCode(Base):
    """For logging in without the phone. Each works once, and only its hash is kept."""

    __tablename__ = "recovery_codes"
    id: Mapped[int] = pk()
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    code_hash: Mapped[str] = mapped_column(String(64))
    used_at: Mapped[datetime | None]


class UserSession(Base):
    __tablename__ = "user_sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    expires_at: Mapped[datetime]
    created_at: Mapped[datetime] = created()


class LoginFailure(Base):
    """Wrong logins by network address, kept for a day. It never holds the email or password typed."""

    __tablename__ = "login_failures"
    __table_args__ = (Index("ix_login_failures_address_created_at", "address", "created_at"),)
    id: Mapped[int] = pk()
    address: Mapped[str] = mapped_column(String(64))
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)  # null = no such login
    # The password was right and the phone code was not: someone may know the password
    wrong_code: Mapped[bool] = mapped_column(server_default=text("false"), default=False)
    created_at: Mapped[datetime] = created()


class BackupReport(Base):
    """What scripts/backup.sh said after each run. It is about the whole server, so it has no company."""

    __tablename__ = "backup_reports"
    id: Mapped[int] = pk()
    ok: Mapped[bool]
    message: Mapped[str | None] = mapped_column(String(500))
    filename: Mapped[str | None] = mapped_column(String(255))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    new_files: Mapped[int | None]
    created_at: Mapped[datetime] = created()


class StoredFile(Base):
    __tablename__ = "stored_files"
    id: Mapped[int] = pk()
    company_id: Mapped[int] = company_fk()
    sha256: Mapped[str] = mapped_column(String(64))
    filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int]
    storage_key: Mapped[str] = mapped_column(String(300))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = created()
    removed_at: Mapped[datetime | None]  # a bid PDF can be removed after it was read (bid_files.py)
    # It is never removed: every bid PDF is kept, or a person brought it back.
    kept: Mapped[bool] = mapped_column(server_default=text("false"), default=False)
    __table_args__ = (UniqueConstraint("company_id", "sha256"),)


class FileText(Base):
    """What the worker found by itself in a stored file: the words of scanned pages, and until when a paper of
    ours is valid. All of it is a suggestion for a person. One row per file; no row means not read yet."""

    __tablename__ = "file_texts"
    file_id: Mapped[int] = mapped_column(ForeignKey("stored_files.id"), primary_key=True, autoincrement=False)
    company_id: Mapped[int] = company_fk()
    status: Mapped[str] = mapped_column(String(20))  # reading | done | failed
    attempts: Mapped[int] = mapped_column(server_default="0", default=0)
    started_at: Mapped[datetime]
    read_at: Mapped[datetime | None]
    error: Mapped[str | None] = mapped_column(Text)
    pages: Mapped[int | None]
    # Only for a buyer's file: [{page, text, clear}], one for each page that is a picture.
    scans: Mapped[list[Any] | None] = mapped_column(JSONB(none_as_null=True))
    # Only for a paper of ours: {found: [{on, page, quote, ocr}], unclear: [page]}. Its text is not kept.
    dates: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))


class DataSource(Base):
    __tablename__ = "data_sources"
    id: Mapped[int] = pk()
    company_id: Mapped[int] = company_fk()
    kind: Mapped[str] = mapped_column(String(30))
    name: Mapped[str] = mapped_column(String(120))
    config: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"), default=dict)
    enabled: Mapped[bool] = mapped_column(server_default=text("true"), default=True)
    interval_minutes: Mapped[int | None]  # null = only when someone presses "Sync now"
    last_success_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = created()


class SyncRun(Base):
    __tablename__ = "sync_runs"
    id: Mapped[int] = pk()
    company_id: Mapped[int] = company_fk()
    source_id: Mapped[int] = mapped_column(ForeignKey("data_sources.id"), index=True)
    status: Mapped[str] = mapped_column(String(20))  # queued | running | succeeded | partial | failed
    attempt: Mapped[int] = mapped_column(server_default="1", default=1)
    created_count: Mapped[int] = mapped_column(server_default="0", default=0)
    updated_count: Mapped[int] = mapped_column(server_default="0", default=0)
    unchanged_count: Mapped[int] = mapped_column(server_default="0", default=0)
    failed_count: Mapped[int] = mapped_column(server_default="0", default=0)
    error: Mapped[str | None] = mapped_column(Text)
    # Paid sources only. The maximum counts against spending limits until the real cost is known.
    purpose: Mapped[str] = mapped_column(String(20), server_default="list", default="list")
    bid_id: Mapped[int | None] = mapped_column(ForeignKey("bids.id"), index=True)
    external_run_id: Mapped[str | None] = mapped_column(String(60))
    max_charge_usd: Mapped[Decimal | None] = mapped_column(Numeric(10, 6))
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(10, 6))
    started_at: Mapped[datetime] = created()
    finished_at: Mapped[datetime | None]


class Bid(Base):
    __tablename__ = "bids"
    id: Mapped[int] = pk()
    company_id: Mapped[int] = company_fk()
    bid_number: Mapped[str] = mapped_column(String(60))
    title: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str | None] = mapped_column(Text)
    ministry: Mapped[str | None] = mapped_column(Text)
    department: Mapped[str | None] = mapped_column(Text)
    organisation: Mapped[str | None] = mapped_column(Text)
    state: Mapped[str | None] = mapped_column(String(80))
    city: Mapped[str | None] = mapped_column(String(120))
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(18, 3))
    estimated_value: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    emd_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    bid_type: Mapped[str | None] = mapped_column(String(20))
    reverse_auction: Mapped[bool | None]
    published_at: Mapped[datetime | None]
    closes_at: Mapped[datetime | None]

    status: Mapped[str] = mapped_column(String(30), server_default="NEW", default="NEW")
    priority: Mapped[str | None] = mapped_column(String(10))
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    version_no: Mapped[int] = mapped_column(server_default="1", default=1)
    changed_since_approval: Mapped[bool] = mapped_column(server_default=text("false"), default=False)
    is_mock: Mapped[bool] = mapped_column(server_default=text("false"), default=False)
    # What each source last told us, so a re-sync applies only what that source changed.
    source_values: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"), default=dict)

    # Set by the document, catalogue, rate and submission modules. Null = that step is not done.
    documents_ready_at: Mapped[datetime | None]
    catalogue_ready_at: Mapped[datetime | None]
    rate_approved_at: Mapped[datetime | None]
    submission_recorded_at: Mapped[datetime | None]

    created_at: Mapped[datetime] = created()
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
    search: Mapped[Any] = mapped_column(
        TSVECTOR,
        Computed(
            "to_tsvector('simple', bid_number || ' ' || coalesce(title,'') || ' ' || "
            "coalesce(category,'') || ' ' || coalesce(ministry,'') || ' ' || coalesce(department,'') "
            "|| ' ' || coalesce(organisation,'') || ' ' || coalesce(city,''))",
            persisted=True,
        ),
        deferred=True,
    )
    owner: Mapped[User | None] = relationship(foreign_keys=[owner_id], lazy="raise")
    score: Mapped["BidScore | None"] = relationship(lazy="raise", viewonly=True)

    @property
    def score_total(self) -> int | None:
        return self.score.total if self.score else None

    @property
    def score_level(self) -> str | None:
        return self.score.level if self.score else None

    @property
    def only_our_products(self) -> bool:
        lines = self.score.lines if self.score else []
        return any(line["key"] == "category" and line["result"] == "yes" for line in lines)

    @property
    def match_reasons(self) -> list[str]:
        return [m["why"] for m in self.score.matched] if self.score else []

    __table_args__ = (
        UniqueConstraint("company_id", "bid_number"),
        CheckConstraint("bid_type IN ('product','service','boq')", name="bid_type"),
        CheckConstraint("priority IN ('high','medium','low')", name="priority"),
        Index("ix_bids_company_status_closes", "company_id", "status", "closes_at"),
        Index("ix_bids_company_closes", "company_id", "closes_at"),
        Index("ix_bids_owner", "owner_id"),
        Index("ix_bids_search", "search", postgresql_using="gin"),
    )


class Keyword(Base):
    __tablename__ = "keywords"
    id: Mapped[int] = pk()
    company_id: Mapped[int] = company_fk()
    enabled: Mapped[bool] = mapped_column(server_default=text("true"), default=True)
    text: Mapped[str] = mapped_column(String(100))
    category: Mapped[str | None] = mapped_column(String(80))
    match: Mapped[str] = mapped_column(String(10))
    exclude: Mapped[list[str]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = created()
    __table_args__ = (CheckConstraint("match IN ('contains','exact')", name="match"),)


class ScoringSettings(Base):
    """What our company can do, and how many points each rule is worth."""

    __tablename__ = "scoring_settings"
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), primary_key=True, autoincrement=False)
    profile: Mapped[dict[str, Any]]
    weights: Mapped[dict[str, Any]]


class BidScore(Base):
    """The latest score of a bid, and what it was based on, so that an outdated score can be found."""

    __tablename__ = "bid_scores"
    bid_id: Mapped[int] = mapped_column(ForeignKey("bids.id"), primary_key=True, autoincrement=False)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"))
    total: Mapped[int]
    level: Mapped[str] = mapped_column(String(10))
    matched: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    lines: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    version_no: Mapped[int]
    facts_at: Mapped[datetime | None]
    stale: Mapped[bool] = mapped_column(server_default=text("false"), default=False)
    computed_at: Mapped[datetime]
    high_alerted_at: Mapped[datetime | None]  # when people were told that it scores high
    __table_args__ = (Index("ix_bid_scores_company_total", "company_id", "total"),)


class BidVersion(Base):
    __tablename__ = "bid_versions"
    id: Mapped[int] = pk()
    company_id: Mapped[int] = company_fk()
    bid_id: Mapped[int] = mapped_column(ForeignKey("bids.id"))
    version_no: Mapped[int]
    data: Mapped[dict[str, Any]]
    changes: Mapped[dict[str, Any]]  # {field: {"old": ..., "new": ...}}
    is_material: Mapped[bool] = mapped_column(Boolean)
    source: Mapped[str] = mapped_column(String(40))
    reason: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = created()
    __table_args__ = (UniqueConstraint("bid_id", "version_no"),)


class BidSourceDetails(Base):
    """What one source says about a bid beyond the main fields. One row per source, so that
    disagreements stay visible. The PDF reader (Phase 3) adds rows with source 'pdf'."""

    __tablename__ = "bid_source_details"
    id: Mapped[int] = pk()
    company_id: Mapped[int] = company_fk()
    bid_id: Mapped[int] = mapped_column(ForeignKey("bids.id"))
    source: Mapped[str] = mapped_column(String(40))
    data: Mapped[dict[str, Any]]
    # Null until the bid document itself has been read, so "not fetched" differs from "not found".
    details_at: Mapped[datetime | None]
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
    __table_args__ = (UniqueConstraint("bid_id", "source"),)


class BidDocument(Base):
    __tablename__ = "bid_documents"
    id: Mapped[int] = pk()
    company_id: Mapped[int] = company_fk()
    bid_id: Mapped[int] = mapped_column(ForeignKey("bids.id"))
    file_id: Mapped[int] = mapped_column(ForeignKey("stored_files.id"))
    created_at: Mapped[datetime] = created()
    file: Mapped[StoredFile] = relationship(lazy="joined")
    __table_args__ = (UniqueConstraint("bid_id", "file_id"),)


class UploadItem(Base):
    """One uploaded file and what became of it."""

    __tablename__ = "upload_items"
    id: Mapped[int] = pk()
    company_id: Mapped[int] = company_fk()
    file_id: Mapped[int] = mapped_column(ForeignKey("stored_files.id"))
    filename: Mapped[str] = mapped_column(String(255))
    kind: Mapped[str] = mapped_column(String(20))  # bid_pdf | bid_list
    # queued | processing | needs_bid_number | done | failed | dismissed
    status: Mapped[str] = mapped_column(String(20), default="queued")
    error: Mapped[str | None] = mapped_column(Text)
    result: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"), default=dict)
    bid_id: Mapped[int | None] = mapped_column(ForeignKey("bids.id"))
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = created()
    file: Mapped[StoredFile] = relationship(lazy="raise")


class Notification(Base):
    __tablename__ = "notifications"
    id: Mapped[int] = pk()
    company_id: Mapped[int] = company_fk()
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    bid_id: Mapped[int | None] = mapped_column(ForeignKey("bids.id"))
    kind: Mapped[str] = mapped_column(String(20), server_default="update", default="update")
    message: Mapped[str] = mapped_column(Text)
    link: Mapped[str | None] = mapped_column(String(200))  # a page of this app; null = the bid
    dedupe_key: Mapped[str | None] = mapped_column(String(120))  # the same alert reaches a person once
    read_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = created()
    __table_args__ = (
        Index("ix_notifications_user_id_id", "user_id", "id"),
        UniqueConstraint("user_id", "dedupe_key"),
    )


class AlertDelivery(Base):
    """An alert on its way to a person outside the app, for example by email."""

    __tablename__ = "alert_deliveries"
    id: Mapped[int] = pk()
    notification_id: Mapped[int] = mapped_column(ForeignKey("notifications.id", ondelete="CASCADE"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    channel: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(10), server_default="waiting", default="waiting")
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created()
    finished_at: Mapped[datetime | None]
    __table_args__ = (
        CheckConstraint("status IN ('waiting','sent','failed')", name="status"),
        UniqueConstraint("notification_id", "channel"),
        Index("ix_alert_deliveries_waiting", "user_id", postgresql_where=text("status = 'waiting'")),
    )


class AuditEvent(Base):
    """Append-only: a database trigger rejects UPDATE, DELETE and TRUNCATE."""

    __tablename__ = "audit_events"
    id: Mapped[int] = pk()
    company_id: Mapped[int] = company_fk()
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))  # null = the system
    action: Mapped[str] = mapped_column(String(60))
    bid_id: Mapped[int | None] = mapped_column(ForeignKey("bids.id"))
    reason: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"), default=dict)
    # True when details hold cost, margin, floor or ceiling. Hidden from anyone without VIEW_COSTS.
    is_commercial: Mapped[bool] = mapped_column(server_default=text("false"), default=False)
    created_at: Mapped[datetime] = created()
    actor: Mapped[User | None] = relationship(lazy="raise")
    __table_args__ = (Index("ix_audit_events_bid_id_id", "bid_id", "id"),)


class Job(Base):
    __tablename__ = "jobs"
    id: Mapped[int] = pk()
    kind: Mapped[str] = mapped_column(String(40))
    payload: Mapped[dict[str, Any]]
    dedupe_key: Mapped[str | None] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(20), server_default="queued", default="queued")
    attempts: Mapped[int] = mapped_column(Integer, server_default="0", default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, server_default="5", default=5)
    run_at: Mapped[datetime] = created()
    lease_until: Mapped[datetime | None]
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created()
    finished_at: Mapped[datetime | None]
    __table_args__ = (
        Index("ix_jobs_ready", "run_at", postgresql_where=text("status IN ('queued','running')")),
        Index(
            "uq_jobs_live_dedupe_key",
            "dedupe_key",
            unique=True,
            postgresql_where=text("status IN ('queued','running')"),
        ),
    )


class WorkerBeat(Base):
    """One row, written about twice a minute by the worker. The pages of the app can run on another computer
    than the worker, and only this tells them whether documents are being read."""

    __tablename__ = "worker_beats"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    seen_at: Mapped[datetime]
    reader: Mapped[str | None] = mapped_column(String(80))  # the AI model it can use; null = it has no key


class CompanyDocument(Base):
    """A certificate or other paper we can give a buyer. With bid_id it is for that tender only."""

    __tablename__ = "company_documents"
    id: Mapped[int] = pk()
    company_id: Mapped[int] = company_fk()
    bid_id: Mapped[int | None] = mapped_column(ForeignKey("bids.id"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    doc_type: Mapped[str] = mapped_column(String(40))
    state: Mapped[str | None] = mapped_column(String(80))  # for proof of an office in that state
    expires_on: Mapped[date | None] = mapped_column(Date)
    no_expiry: Mapped[bool] = mapped_column(server_default=text("false"), default=False)
    version_no: Mapped[int] = mapped_column(server_default="1", default=1)
    verified_at: Mapped[datetime | None]
    verified_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    archived_at: Mapped[datetime | None]
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = created()
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
    versions: Mapped[list["CompanyDocumentVersion"]] = relationship(
        lazy="selectin", order_by="CompanyDocumentVersion.version_no.desc()"
    )
    verifier: Mapped[User | None] = relationship(foreign_keys=[verified_by], lazy="joined")

    @property
    def current(self) -> "CompanyDocumentVersion":
        return next(v for v in self.versions if v.version_no == self.version_no)


class CompanyDocumentVersion(Base):
    __tablename__ = "company_document_versions"
    id: Mapped[int] = pk()
    document_id: Mapped[int] = mapped_column(ForeignKey("company_documents.id"))
    version_no: Mapped[int]
    file_id: Mapped[int] = mapped_column(ForeignKey("stored_files.id"))
    filename: Mapped[str] = mapped_column(String(255))
    pages: Mapped[int]
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = created()
    file: Mapped[StoredFile] = relationship(lazy="joined")
    __table_args__ = (UniqueConstraint("document_id", "version_no"),)


class DocumentRead(Base):
    """One reading of a bid PDF by the AI reader, with what it found and what it used. The table is also the
    queue of ai_reader.py."""

    __tablename__ = "document_reads"
    id: Mapped[int] = pk()
    company_id: Mapped[int] = company_fk()
    bid_id: Mapped[int] = mapped_column(ForeignKey("bids.id"), index=True)
    file_id: Mapped[int] = mapped_column(ForeignKey("stored_files.id"))
    status: Mapped[str] = mapped_column(String(20), default="queued")  # queued|running|succeeded|failed
    error: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(server_default="0", default=0)
    # No worker takes it before this: it is being read, or there is a pause before the next try.
    next_at: Mapped[datetime | None]
    started_at: Mapped[datetime | None]  # when it went to the AI, which is what the daily limit counts
    model: Mapped[str | None] = mapped_column(String(80))
    pages: Mapped[int | None]
    input_tokens: Mapped[int | None]
    output_tokens: Mapped[int | None]
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))  # our estimate, from the token counts
    result: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"), default=dict)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))  # null = AI mode, by itself
    created_at: Mapped[datetime] = created()
    finished_at: Mapped[datetime | None]
    __table_args__ = (
        # One reading of a file at a time, so a double click never pays twice.
        Index(
            "uq_document_reads_live",
            "bid_id",
            "file_id",
            unique=True,
            postgresql_where=text("status IN ('queued','running')"),
        ),
    )


class BidRequirement(Base):
    """A document the buyer asks for."""

    __tablename__ = "bid_requirements"
    id: Mapped[int] = pk()
    company_id: Mapped[int] = company_fk()
    bid_id: Mapped[int] = mapped_column(ForeignKey("bids.id"), index=True)
    name: Mapped[str] = mapped_column(String(300))
    doc_type: Mapped[str] = mapped_column(String(40))
    mandatory: Mapped[bool] = mapped_column(default=True)
    source: Mapped[str] = mapped_column(String(20))  # pdf | manual | apify
    file_id: Mapped[int | None] = mapped_column(ForeignKey("stored_files.id"))
    page: Mapped[int | None]
    quote: Mapped[str | None] = mapped_column(Text)
    quote_found: Mapped[bool | None]  # null = nothing to check: a person added it
    not_needed_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created()
    links: Mapped[list["RequirementDocument"]] = relationship(
        lazy="selectin", order_by="RequirementDocument.id", cascade="all, delete-orphan"
    )


class RequirementDocument(Base):
    """A person confirmed that this version of a document answers the requirement."""

    __tablename__ = "requirement_documents"
    id: Mapped[int] = pk()
    requirement_id: Mapped[int] = mapped_column(ForeignKey("bid_requirements.id", ondelete="CASCADE"))
    document_id: Mapped[int] = mapped_column(ForeignKey("company_documents.id"), index=True)
    version_no: Mapped[int]
    confirmed_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    confirmed_at: Mapped[datetime] = created()
    document: Mapped[CompanyDocument] = relationship(lazy="selectin")
    __table_args__ = (UniqueConstraint("requirement_id", "document_id"),)


class Letterhead(Base):
    __tablename__ = "letterheads"
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), primary_key=True, autoincrement=False)
    name: Mapped[str] = mapped_column(String(200))
    address: Mapped[str] = mapped_column(String(500), default="")
    contact: Mapped[str] = mapped_column(String(300), default="")
    gstin: Mapped[str] = mapped_column(String(20), default="")
    logo_file_id: Mapped[int | None] = mapped_column(ForeignKey("stored_files.id"))
    logo: Mapped[StoredFile | None] = relationship(lazy="joined")


class BidLetter(Base):
    """The buyer's added terms (ATC), typed on our letterhead. A person signs the printed copy."""

    __tablename__ = "bid_letters"
    bid_id: Mapped[int] = mapped_column(ForeignKey("bids.id"), primary_key=True, autoincrement=False)
    company_id: Mapped[int] = company_fk()
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    updated_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime]


class SubmissionPackage(Base):
    __tablename__ = "submission_packages"
    id: Mapped[int] = pk()
    company_id: Mapped[int] = company_fk()
    bid_id: Mapped[int] = mapped_column(ForeignKey("bids.id"))
    version_no: Mapped[int]
    pages: Mapped[int]
    document_count: Mapped[int]
    # One entry per PDF to upload: name, file_id, filename, pages, size_bytes, documents
    sections: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    fingerprint: Mapped[str] = mapped_column(String(64))  # of the requirements and documents used
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = created()
    creator: Mapped[User] = relationship(lazy="joined")
    __table_args__ = (UniqueConstraint("bid_id", "version_no"),)


class CatalogueItem(Base):
    """A product we sell. What we pay for it is in CatalogueCost, so this table is safe for everyone."""

    __tablename__ = "catalogue_items"
    id: Mapped[int] = pk()
    company_id: Mapped[int] = company_fk()
    code: Mapped[str] = mapped_column(String(60))
    name: Mapped[str] = mapped_column(String(300))
    category: Mapped[str | None] = mapped_column(String(200))
    brand: Mapped[str | None] = mapped_column(String(120))
    model: Mapped[str | None] = mapped_column(String(120))
    gem_id: Mapped[str | None] = mapped_column(String(120))
    unit: Mapped[str | None] = mapped_column(String(30))
    gst_percent: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    specs: Mapped[list[Any]] = mapped_column(JSONB, default=list)  # [{name, value}]
    archived_at: Mapped[datetime | None]
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = created()
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
    __table_args__ = (UniqueConstraint("company_id", "code"),)


class CatalogueCost(Base):
    """Purchase price of a product. Commercial: only people with VIEW_COSTS may see it."""

    __tablename__ = "catalogue_costs"
    item_id: Mapped[int] = mapped_column(
        ForeignKey("catalogue_items.id"), primary_key=True, autoincrement=False
    )
    company_id: Mapped[int] = company_fk()
    purchase: Mapped[Decimal] = mapped_column(Numeric(18, 2))
    updated_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class BidLine(Base):
    """One item of a bid or BOQ, and the product a person confirmed for it."""

    __tablename__ = "bid_lines"
    id: Mapped[int] = pk()
    company_id: Mapped[int] = company_fk()
    bid_id: Mapped[int] = mapped_column(ForeignKey("bids.id"), index=True)
    title: Mapped[str] = mapped_column(String(500))
    description: Mapped[str | None] = mapped_column(Text)
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(18, 3))
    unit: Mapped[str | None] = mapped_column(String(60))
    specs: Mapped[list[Any]] = mapped_column(JSONB, default=list)  # what the buyer asks: [{name, value}]
    source: Mapped[str] = mapped_column(String(20))  # pdf | apify | manual
    created_at: Mapped[datetime] = created()

    item_id: Mapped[int | None] = mapped_column(ForeignKey("catalogue_items.id"), index=True)
    item_fingerprint: Mapped[str | None] = mapped_column(String(64))  # the product as it was confirmed
    comparison: Mapped[list[Any] | None] = mapped_column(JSONB)
    note: Mapped[str | None] = mapped_column(Text)  # why a difference is acceptable
    gst_percent: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    confirmed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    confirmed_at: Mapped[datetime | None]
    item: Mapped[CatalogueItem | None] = relationship(lazy="selectin")


class CostSettings(Base):
    """Charges used for every bid. Commercial. Null = not entered, which is not the same as zero."""

    __tablename__ = "cost_settings"
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), primary_key=True, autoincrement=False)
    overhead_percent: Mapped[Decimal | None] = mapped_column(Numeric(7, 3))
    finance_percent: Mapped[Decimal | None] = mapped_column(Numeric(7, 3))
    emd_days: Mapped[int | None]
    epbg_days: Mapped[int | None]
    portal_percent: Mapped[Decimal | None] = mapped_column(Numeric(7, 3))
    portal_free_up_to: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    portal_maximum: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))


class BidCost(Base):
    """What this bid ties up, when it differs from the bid's own terms. Commercial."""

    __tablename__ = "bid_costs"
    bid_id: Mapped[int] = mapped_column(ForeignKey("bids.id"), primary_key=True, autoincrement=False)
    company_id: Mapped[int] = company_fk()
    emd_paid: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    epbg_percent: Mapped[Decimal | None] = mapped_column(Numeric(7, 3))


class BidLineCost(Base):
    """Cost of one unit without GST, and the lowest and highest rate the manager allows. Commercial."""

    __tablename__ = "bid_line_costs"
    line_id: Mapped[int] = mapped_column(
        ForeignKey("bid_lines.id", ondelete="CASCADE"), primary_key=True, autoincrement=False
    )
    company_id: Mapped[int] = company_fk()
    purchase: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    freight: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    installation: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    warranty: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    other: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    floor_rate: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    ceiling_rate: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))


class RateVersion(Base):
    """A proposed set of rates, GST included. Holds nothing about cost or limits, so everyone may see it."""

    __tablename__ = "rate_versions"
    id: Mapped[int] = pk()
    company_id: Mapped[int] = company_fk()
    bid_id: Mapped[int] = mapped_column(ForeignKey("bids.id"))
    version_no: Mapped[int]
    lines: Mapped[list[Any]] = mapped_column(JSONB)  # [{line_id, title, quantity, unit, rate, amount}]
    total: Mapped[Decimal] = mapped_column(Numeric(20, 2))
    note: Mapped[str | None] = mapped_column(Text)
    fingerprint: Mapped[str] = mapped_column(String(64))  # the items these rates are for
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = created()
    decision: Mapped[str | None] = mapped_column(String(20))  # approved | rejected
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None]
    decision_note: Mapped[str | None] = mapped_column(Text)  # shown to everyone: never put costs here
    creator: Mapped[User] = relationship(foreign_keys=[created_by], lazy="joined")
    decider: Mapped[User | None] = relationship(foreign_keys=[decided_by], lazy="joined")
    __table_args__ = (UniqueConstraint("bid_id", "version_no"),)


class PastPrice(Base):
    """A finished bid for one item: our rate and the lowest (L1) rate, GST included."""

    __tablename__ = "past_prices"
    id: Mapped[int] = pk()
    company_id: Mapped[int] = company_fk()
    item_name: Mapped[str] = mapped_column(String(300))
    category: Mapped[str | None] = mapped_column(String(200))
    organisation: Mapped[str | None] = mapped_column(String(300))
    state: Mapped[str | None] = mapped_column(String(80))
    bid_number: Mapped[str | None] = mapped_column(String(60))
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 3))
    our_rate: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    l1_rate: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    decided_on: Mapped[date]
    # Set when the row came from the result of one of our bids. It follows that result.
    bid_id: Mapped[int | None] = mapped_column(ForeignKey("bids.id"), index=True)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = created()


class PriceSheet(Base):
    """A Google Sheet with the company's own prices, read again and again. Commercial: managers only."""

    __tablename__ = "price_sheets"
    __table_args__ = (UniqueConstraint("company_id", "kind"),)
    id: Mapped[int] = pk()
    company_id: Mapped[int] = company_fk()
    kind: Mapped[str] = mapped_column(String(10))  # floor | ceiling
    sheet_id: Mapped[str] = mapped_column(String(120))  # as in the link
    connected_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    connected_at: Mapped[datetime]
    checked_at: Mapped[datetime]  # the last try
    read_at: Mapped[datetime]  # the last good one. The prices are from then
    error: Mapped[str | None] = mapped_column(Text)  # why the last try failed
    digest: Mapped[str] = mapped_column(String(64))  # of the prices, to see whether they changed
    # What was in it: {groups: [{name, prices}], unread: rows that look like a price but could not be read}
    summary: Mapped[dict[str, Any]]


class FloorPrice(Base):
    """The lowest price the company wants for a product, GST included, by quantity. Managers only."""

    __tablename__ = "floor_prices"
    id: Mapped[int] = pk()
    company_id: Mapped[int] = company_fk()
    product: Mapped[str] = mapped_column(String(200))
    specs: Mapped[list[Any]] = mapped_column(JSONB)  # [{name, value}], as in the sheet
    slabs: Mapped[list[Any]] = mapped_column(JSONB)  # [{low, high, rate}]. high null = no end
    extra: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))  # {percent, when}
    checked_on: Mapped[date | None]


class MarketPrice(Base):
    """A finished GeM bid of anyone, with the lowest (L1) price for one unit. Managers only."""

    __tablename__ = "market_prices"
    id: Mapped[int] = pk()
    company_id: Mapped[int] = company_fk()
    tab: Mapped[str] = mapped_column(String(100))
    bid_number: Mapped[str] = mapped_column(String(60))
    category: Mapped[str | None] = mapped_column(String(500))
    branded: Mapped[bool | None]
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 3))
    rate: Mapped[Decimal] = mapped_column(Numeric(18, 2))
    ended_on: Mapped[date | None]
    organisation: Mapped[str | None] = mapped_column(String(300))
    summary: Mapped[str | None] = mapped_column(Text)
    specs: Mapped[list[Any]] = mapped_column(JSONB)  # [{name, value}]


class Submission(Base):
    """What a person submitted on GeM. Never holds a GeM password or OTP."""

    __tablename__ = "submissions"
    id: Mapped[int] = pk()
    company_id: Mapped[int] = company_fk()
    bid_id: Mapped[int] = mapped_column(ForeignKey("bids.id"), unique=True)
    submitted_at: Mapped[datetime]
    reference: Mapped[str] = mapped_column(String(120))
    total: Mapped[Decimal] = mapped_column(Numeric(20, 2))  # the total price shown on GeM
    note: Mapped[str | None] = mapped_column(Text)
    package_id: Mapped[int | None] = mapped_column(ForeignKey("submission_packages.id"))
    rate_version_id: Mapped[int] = mapped_column(ForeignKey("rate_versions.id"))
    not_ready: Mapped[list[Any]] = mapped_column(JSONB, default=list)  # checks that failed when recorded
    acknowledgement_id: Mapped[int | None] = mapped_column(ForeignKey("stored_files.id"))
    recorded_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    recorded_at: Mapped[datetime] = created()
    recorder: Mapped[User] = relationship(lazy="joined")
    acknowledgement: Mapped[StoredFile | None] = relationship(lazy="joined")
    rate_version: Mapped[RateVersion] = relationship(lazy="joined")
    package: Mapped[SubmissionPackage | None] = relationship(lazy="joined")


class BidResult(Base):
    """Technical and final outcome. The bid's status says which of them has been reached."""

    __tablename__ = "bid_results"
    bid_id: Mapped[int] = mapped_column(ForeignKey("bids.id"), primary_key=True, autoincrement=False)
    company_id: Mapped[int] = company_fk()
    qualified: Mapped[bool | None]
    technical_on: Mapped[date | None]
    technical_reason: Mapped[str | None] = mapped_column(String(30))  # a key of DISQUALIFIED_REASONS
    technical_note: Mapped[str | None] = mapped_column(Text)
    result_on: Mapped[date | None]
    loss_reason: Mapped[str | None] = mapped_column(String(30))  # a key of LOSS_REASONS
    result_note: Mapped[str | None] = mapped_column(Text)
    order_value: Mapped[Decimal | None] = mapped_column(Numeric(20, 2))


class BidBidder(Base):
    """One bidder in GeM's published result, ourselves included. Rank is as GeM shows it."""

    __tablename__ = "bid_bidders"
    id: Mapped[int] = pk()
    company_id: Mapped[int] = company_fk()
    bid_id: Mapped[int] = mapped_column(ForeignKey("bids.id"), index=True)
    name: Mapped[str] = mapped_column(String(300))
    is_us: Mapped[bool]
    qualified: Mapped[bool | None]
    total: Mapped[Decimal | None] = mapped_column(Numeric(20, 2))
    rank: Mapped[int | None]


class Clarification(Base):
    """A question from the buyer after submission. A person answers it on GeM."""

    __tablename__ = "clarifications"
    id: Mapped[int] = pk()
    company_id: Mapped[int] = company_fk()
    bid_id: Mapped[int] = mapped_column(ForeignKey("bids.id"), index=True)
    question: Mapped[str] = mapped_column(Text)
    due_at: Mapped[datetime]
    answered_at: Mapped[datetime | None]
    answer: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = created()


# --- tender tracker: where GeM stands with the bids we took part in ------------------------------------


class TenderStage(Base):
    """What GeM said last about one bid. No row: not checked yet. It never changes the bid itself."""

    __tablename__ = "tender_stages"
    bid_id: Mapped[int] = mapped_column(ForeignKey("bids.id"), primary_key=True, autoincrement=False)
    company_id: Mapped[int] = company_fk()
    stage: Mapped[str] = mapped_column(String(20))  # sources.gem_stage.Stage
    gem_text: Mapped[str] = mapped_column(String(200))  # GeM's own words
    auction_number: Mapped[str | None] = mapped_column(String(60))  # it goes on as a reverse auction
    changed_at: Mapped[datetime]
    checked_at: Mapped[datetime]


class TrackerRun(Base):
    """One update of all stages: every morning, or when someone presses "Update Status"."""

    __tablename__ = "tracker_runs"
    id: Mapped[int] = pk()
    company_id: Mapped[int] = company_fk()
    daily: Mapped[bool]
    started_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(String(20))  # running | succeeded | partial | failed
    message: Mapped[str] = mapped_column(Text, server_default="", default="")
    started_at: Mapped[datetime] = created()
    progress_at: Mapped[datetime] = created()  # when the worker last did something for it
    finished_at: Mapped[datetime | None]
    starter: Mapped[User | None] = relationship(lazy="joined")
    __table_args__ = (
        # Two presses at once, or two workers, can never make two runs.
        Index(
            "uq_tracker_runs_running", "company_id", unique=True, postgresql_where=text("status = 'running'")
        ),
    )


class TrackerCheck(Base):
    """One bid in one update: first the worker's list of what to do, afterwards the log and the history."""

    __tablename__ = "tracker_checks"
    run_id: Mapped[int] = mapped_column(ForeignKey("tracker_runs.id"), primary_key=True, autoincrement=False)
    bid_id: Mapped[int] = mapped_column(
        ForeignKey("bids.id"), primary_key=True, autoincrement=False, index=True
    )
    # waiting | starting | asked | changed | unchanged | failed | skipped
    status: Mapped[str] = mapped_column(String(20), server_default="waiting", default="waiting")
    attempts: Mapped[int] = mapped_column(server_default="0", default=0)
    next_at: Mapped[datetime] = created()  # left alone until then, so two workers never share a row
    external_run_id: Mapped[str | None] = mapped_column(String(60))
    asked_at: Mapped[datetime | None]
    # What it cost, and the most a question that is still open may cost.
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(10, 6), server_default="0", default=Decimal(0))
    reserved_usd: Mapped[Decimal] = mapped_column(Numeric(10, 6), server_default="0", default=Decimal(0))
    old_stage: Mapped[str | None] = mapped_column(String(20))
    new_stage: Mapped[str | None] = mapped_column(String(20))
    error: Mapped[str | None] = mapped_column(Text)
    finished_at: Mapped[datetime | None]


class TrackerSettings(Base):
    """No row means the defaults."""

    __tablename__ = "tracker_settings"
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), primary_key=True, autoincrement=False)
    daily: Mapped[bool] = mapped_column(server_default=text("true"), default=True)
    daily_on: Mapped[date | None]  # the last day it was done
    daily_limit_usd: Mapped[Decimal] = mapped_column(Numeric(8, 2), server_default="1", default=Decimal(1))
    monthly_limit_usd: Mapped[Decimal] = mapped_column(Numeric(8, 2), server_default="5", default=Decimal(5))

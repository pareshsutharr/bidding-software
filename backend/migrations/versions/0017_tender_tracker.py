"""the tender tracker: the stage of each submitted bid on GeM, and a log of every update"""

import sqlalchemy as sa
from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tracker_settings",
        sa.Column("company_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("daily", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("daily_on", sa.Date(), nullable=True),
        sa.Column("daily_limit_usd", sa.Numeric(precision=8, scale=2), server_default="1", nullable=False),
        sa.Column("monthly_limit_usd", sa.Numeric(precision=8, scale=2), server_default="5", nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id"], ["companies.id"], name=op.f("fk_tracker_settings_company_id")
        ),
        sa.PrimaryKeyConstraint("company_id", name=op.f("pk_tracker_settings")),
    )
    op.create_table(
        "tracker_runs",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("company_id", sa.BigInteger(), nullable=False),
        sa.Column("daily", sa.Boolean(), nullable=False),
        sa.Column("started_by", sa.BigInteger(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("message", sa.Text(), server_default="", nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("progress_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_tracker_runs_company_id")),
        sa.ForeignKeyConstraint(["started_by"], ["users.id"], name=op.f("fk_tracker_runs_started_by")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tracker_runs")),
    )
    op.create_index(op.f("ix_tracker_runs_company_id"), "tracker_runs", ["company_id"], unique=False)
    op.create_index(
        "uq_tracker_runs_running",
        "tracker_runs",
        ["company_id"],
        unique=True,
        postgresql_where=sa.text("status = 'running'"),
    )
    op.create_table(
        "tender_stages",
        sa.Column("bid_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("company_id", sa.BigInteger(), nullable=False),
        sa.Column("stage", sa.String(length=20), nullable=False),
        sa.Column("gem_text", sa.String(length=200), nullable=False),
        sa.Column("auction_number", sa.String(length=60), nullable=True),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["bid_id"], ["bids.id"], name=op.f("fk_tender_stages_bid_id")),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_tender_stages_company_id")),
        sa.PrimaryKeyConstraint("bid_id", name=op.f("pk_tender_stages")),
    )
    op.create_index(op.f("ix_tender_stages_company_id"), "tender_stages", ["company_id"], unique=False)
    op.create_table(
        "tracker_checks",
        sa.Column("run_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("bid_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("status", sa.String(length=20), server_default="waiting", nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("next_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("external_run_id", sa.String(length=60), nullable=True),
        sa.Column("asked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cost_usd", sa.Numeric(precision=10, scale=6), server_default="0", nullable=False),
        sa.Column("reserved_usd", sa.Numeric(precision=10, scale=6), server_default="0", nullable=False),
        sa.Column("old_stage", sa.String(length=20), nullable=True),
        sa.Column("new_stage", sa.String(length=20), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["bid_id"], ["bids.id"], name=op.f("fk_tracker_checks_bid_id")),
        sa.ForeignKeyConstraint(["run_id"], ["tracker_runs.id"], name=op.f("fk_tracker_checks_run_id")),
        sa.PrimaryKeyConstraint("run_id", "bid_id", name=op.f("pk_tracker_checks")),
    )
    op.create_index(op.f("ix_tracker_checks_bid_id"), "tracker_checks", ["bid_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_tracker_checks_bid_id"), table_name="tracker_checks")
    op.drop_table("tracker_checks")
    op.drop_index(op.f("ix_tender_stages_company_id"), table_name="tender_stages")
    op.drop_table("tender_stages")
    op.drop_index(
        "uq_tracker_runs_running", table_name="tracker_runs", postgresql_where=sa.text("status = 'running'")
    )
    op.drop_index(op.f("ix_tracker_runs_company_id"), table_name="tracker_runs")
    op.drop_table("tracker_runs")
    op.drop_table("tracker_settings")

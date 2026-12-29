"""submissions and results"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "bid_bidders",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("company_id", sa.BigInteger(), nullable=False),
        sa.Column("bid_id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.String(length=300), nullable=False),
        sa.Column("is_us", sa.Boolean(), nullable=False),
        sa.Column("qualified", sa.Boolean(), nullable=True),
        sa.Column("total", sa.Numeric(precision=20, scale=2), nullable=True),
        sa.Column("rank", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["bid_id"], ["bids.id"], name=op.f("fk_bid_bidders_bid_id")),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_bid_bidders_company_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bid_bidders")),
    )
    op.create_index(op.f("ix_bid_bidders_bid_id"), "bid_bidders", ["bid_id"], unique=False)
    op.create_index(op.f("ix_bid_bidders_company_id"), "bid_bidders", ["company_id"], unique=False)
    op.create_table(
        "bid_results",
        sa.Column("bid_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("company_id", sa.BigInteger(), nullable=False),
        sa.Column("qualified", sa.Boolean(), nullable=True),
        sa.Column("technical_on", sa.Date(), nullable=True),
        sa.Column("technical_reason", sa.String(length=30), nullable=True),
        sa.Column("technical_note", sa.Text(), nullable=True),
        sa.Column("result_on", sa.Date(), nullable=True),
        sa.Column("loss_reason", sa.String(length=30), nullable=True),
        sa.Column("result_note", sa.Text(), nullable=True),
        sa.Column("order_value", sa.Numeric(precision=20, scale=2), nullable=True),
        sa.ForeignKeyConstraint(["bid_id"], ["bids.id"], name=op.f("fk_bid_results_bid_id")),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_bid_results_company_id")),
        sa.PrimaryKeyConstraint("bid_id", name=op.f("pk_bid_results")),
    )
    op.create_index(op.f("ix_bid_results_company_id"), "bid_results", ["company_id"], unique=False)
    op.create_table(
        "clarifications",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("company_id", sa.BigInteger(), nullable=False),
        sa.Column("bid_id", sa.BigInteger(), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("answer", sa.Text(), nullable=True),
        sa.Column("created_by", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["bid_id"], ["bids.id"], name=op.f("fk_clarifications_bid_id")),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_clarifications_company_id")),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], name=op.f("fk_clarifications_created_by")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_clarifications")),
    )
    op.create_index(op.f("ix_clarifications_bid_id"), "clarifications", ["bid_id"], unique=False)
    op.create_index(op.f("ix_clarifications_company_id"), "clarifications", ["company_id"], unique=False)
    op.create_table(
        "submissions",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("company_id", sa.BigInteger(), nullable=False),
        sa.Column("bid_id", sa.BigInteger(), nullable=False),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reference", sa.String(length=120), nullable=False),
        sa.Column("total", sa.Numeric(precision=20, scale=2), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("package_id", sa.BigInteger(), nullable=True),
        sa.Column("rate_version_id", sa.BigInteger(), nullable=False),
        sa.Column("not_ready", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("acknowledgement_id", sa.BigInteger(), nullable=True),
        sa.Column("recorded_by", sa.BigInteger(), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["acknowledgement_id"], ["stored_files.id"], name=op.f("fk_submissions_acknowledgement_id")
        ),
        sa.ForeignKeyConstraint(["bid_id"], ["bids.id"], name=op.f("fk_submissions_bid_id")),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_submissions_company_id")),
        sa.ForeignKeyConstraint(
            ["package_id"], ["submission_packages.id"], name=op.f("fk_submissions_package_id")
        ),
        sa.ForeignKeyConstraint(
            ["rate_version_id"], ["rate_versions.id"], name=op.f("fk_submissions_rate_version_id")
        ),
        sa.ForeignKeyConstraint(["recorded_by"], ["users.id"], name=op.f("fk_submissions_recorded_by")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_submissions")),
        sa.UniqueConstraint("bid_id", name=op.f("uq_submissions_bid_id")),
    )
    op.create_index(op.f("ix_submissions_company_id"), "submissions", ["company_id"], unique=False)
    op.add_column("past_prices", sa.Column("bid_id", sa.BigInteger(), nullable=True))
    op.create_index(op.f("ix_past_prices_bid_id"), "past_prices", ["bid_id"], unique=False)
    op.create_foreign_key(op.f("fk_past_prices_bid_id"), "past_prices", "bids", ["bid_id"], ["id"])


def downgrade() -> None:
    op.drop_constraint(op.f("fk_past_prices_bid_id"), "past_prices", type_="foreignkey")
    op.drop_index(op.f("ix_past_prices_bid_id"), table_name="past_prices")
    op.drop_column("past_prices", "bid_id")
    op.drop_index(op.f("ix_submissions_company_id"), table_name="submissions")
    op.drop_table("submissions")
    op.drop_index(op.f("ix_clarifications_company_id"), table_name="clarifications")
    op.drop_index(op.f("ix_clarifications_bid_id"), table_name="clarifications")
    op.drop_table("clarifications")
    op.drop_index(op.f("ix_bid_results_company_id"), table_name="bid_results")
    op.drop_table("bid_results")
    op.drop_index(op.f("ix_bid_bidders_company_id"), table_name="bid_bidders")
    op.drop_index(op.f("ix_bid_bidders_bid_id"), table_name="bid_bidders")
    op.drop_table("bid_bidders")

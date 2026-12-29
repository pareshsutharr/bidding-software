"""Keywords, scoring rules and bid scores. The Apify source is retired; its past runs are kept"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "keywords",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("company_id", sa.BigInteger(), nullable=False),
        sa.Column("text", sa.String(100), nullable=False),
        sa.Column("category", sa.String(80), nullable=True),
        sa.Column("match", sa.String(10), nullable=False),
        sa.Column("exclude", JSONB(), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("match IN ('contains','exact')", name=op.f("ck_keywords_match")),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_keywords_company_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_keywords")),
    )
    op.create_index(op.f("ix_keywords_company_id"), "keywords", ["company_id"])
    op.create_table(
        "scoring_settings",
        sa.Column("company_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("profile", JSONB(), nullable=False),
        sa.Column("weights", JSONB(), nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id"], ["companies.id"], name=op.f("fk_scoring_settings_company_id")
        ),
        sa.PrimaryKeyConstraint("company_id", name=op.f("pk_scoring_settings")),
    )
    op.create_table(
        "bid_scores",
        sa.Column("bid_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("company_id", sa.BigInteger(), nullable=False),
        sa.Column("total", sa.Integer(), nullable=False),
        sa.Column("level", sa.String(10), nullable=False),
        sa.Column("matched", JSONB(), nullable=False),
        sa.Column("lines", JSONB(), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("facts_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("stale", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("computed_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["bid_id"], ["bids.id"], name=op.f("fk_bid_scores_bid_id")),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_bid_scores_company_id")),
        sa.PrimaryKeyConstraint("bid_id", name=op.f("pk_bid_scores")),
    )
    op.create_index("ix_bid_scores_company_total", "bid_scores", ["company_id", "total"])
    op.execute("UPDATE data_sources SET enabled = false, interval_minutes = NULL WHERE kind = 'apify_gem'")


def downgrade() -> None:
    op.drop_table("bid_scores")
    op.drop_table("scoring_settings")
    op.drop_table("keywords")

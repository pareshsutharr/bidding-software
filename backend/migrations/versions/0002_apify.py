"""Apify source: run costs, per-source bid details, and a source for each existing company"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "bid_source_details",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("company_id", sa.BigInteger(), nullable=False),
        sa.Column("bid_id", sa.BigInteger(), nullable=False),
        sa.Column("source", sa.String(length=40), nullable=False),
        sa.Column("data", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("details_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["bid_id"], ["bids.id"], name=op.f("fk_bid_source_details_bid_id")),
        sa.ForeignKeyConstraint(
            ["company_id"], ["companies.id"], name=op.f("fk_bid_source_details_company_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bid_source_details")),
        sa.UniqueConstraint("bid_id", "source", name=op.f("uq_bid_source_details_bid_id_source")),
    )
    op.create_index(op.f("ix_bid_source_details_company_id"), "bid_source_details", ["company_id"])
    op.add_column("sync_runs", sa.Column("purpose", sa.String(20), server_default="list", nullable=False))
    op.add_column("sync_runs", sa.Column("bid_id", sa.BigInteger(), nullable=True))
    op.add_column("sync_runs", sa.Column("external_run_id", sa.String(60), nullable=True))
    op.add_column("sync_runs", sa.Column("max_charge_usd", sa.Numeric(10, 6), nullable=True))
    op.add_column("sync_runs", sa.Column("cost_usd", sa.Numeric(10, 6), nullable=True))
    op.create_foreign_key(op.f("fk_sync_runs_bid_id"), "sync_runs", "bids", ["bid_id"], ["id"])
    op.create_index(op.f("ix_sync_runs_bid_id"), "sync_runs", ["bid_id"])
    # No schedule, no keywords, terms not confirmed: nothing runs until an admin sets it up.
    op.execute("""
        INSERT INTO data_sources (company_id, kind, name, config)
        SELECT id, 'apify_gem', 'GeM bids through Apify (unofficial)',
          '{"keywords": [], "max_results": 20, "max_charge_usd": "0.05", "daily_limit_usd": "0.25",
            "monthly_limit_usd": "2.00", "watch_amendments": false, "fetch_results": false,
            "terms_checked": false}'::jsonb
        FROM companies
    """)


def downgrade() -> None:
    op.execute(
        "DELETE FROM sync_runs WHERE source_id IN (SELECT id FROM data_sources WHERE kind = 'apify_gem')"
    )
    op.execute("DELETE FROM data_sources WHERE kind = 'apify_gem'")
    op.drop_table("bid_source_details")
    op.drop_index(op.f("ix_sync_runs_bid_id"), table_name="sync_runs")
    op.drop_constraint(op.f("fk_sync_runs_bid_id"), "sync_runs", type_="foreignkey")
    for column in ("purpose", "bid_id", "external_run_id", "max_charge_usd", "cost_usd"):
        op.drop_column("sync_runs", column)

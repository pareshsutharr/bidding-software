"""the company's price sheets at Google: lowest prices, and what finished bids went for"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def jsonb(name: str, nullable: bool = False) -> sa.Column:
    return sa.Column(name, postgresql.JSONB(astext_type=sa.Text()), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        "price_sheets",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("company_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("sheet_id", sa.String(length=120), nullable=False),
        sa.Column("connected_by", sa.BigInteger(), nullable=False),
        sa.Column("connected_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("digest", sa.String(length=64), nullable=False),
        jsonb("summary"),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_price_sheets_company_id")),
        sa.ForeignKeyConstraint(["connected_by"], ["users.id"], name=op.f("fk_price_sheets_connected_by")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_price_sheets")),
        sa.UniqueConstraint("company_id", "kind", name=op.f("uq_price_sheets_company_id_kind")),
    )
    op.create_table(
        "floor_prices",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("company_id", sa.BigInteger(), nullable=False),
        sa.Column("product", sa.String(length=200), nullable=False),
        jsonb("specs"),
        jsonb("slabs"),
        jsonb("extra", nullable=True),
        sa.Column("checked_on", sa.Date(), nullable=True),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_floor_prices_company_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_floor_prices")),
    )
    op.create_table(
        "market_prices",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("company_id", sa.BigInteger(), nullable=False),
        sa.Column("tab", sa.String(length=100), nullable=False),
        sa.Column("bid_number", sa.String(length=60), nullable=False),
        sa.Column("category", sa.String(length=500), nullable=True),
        sa.Column("branded", sa.Boolean(), nullable=True),
        sa.Column("quantity", sa.Numeric(precision=18, scale=3), nullable=False),
        sa.Column("rate", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("ended_on", sa.Date(), nullable=True),
        sa.Column("organisation", sa.String(length=300), nullable=True),
        sa.Column("summary", sa.Text(), nullable=True),
        jsonb("specs"),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_market_prices_company_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_market_prices")),
    )
    for table in ("price_sheets", "floor_prices", "market_prices"):
        op.create_index(op.f(f"ix_{table}_company_id"), table, ["company_id"], unique=False)


def downgrade() -> None:
    for table in ("market_prices", "floor_prices", "price_sheets"):
        op.drop_table(table)

"""AI mode: AI reads documents by itself, within limits, and a document that has to wait says why"""

import sqlalchemy as sa
from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for column in (
        sa.Column("ai_mode", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("ai_reads_per_day", sa.Integer(), server_default="50", nullable=False),
        sa.Column("ai_usd_per_month", sa.Numeric(precision=8, scale=2), server_default="20", nullable=False),
        sa.Column("ai_paused_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ai_pause_reason", sa.Text(), nullable=True),
    ):
        op.add_column("companies", column)
    op.alter_column("document_reads", "created_by", existing_type=sa.BigInteger(), nullable=True)
    for column in (
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("next_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
    ):
        op.add_column("document_reads", column)
    op.execute("UPDATE document_reads SET started_at = created_at WHERE status <> 'queued'")
    op.create_table(
        "worker_beats",
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reader", sa.String(length=80), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_worker_beats")),
    )


def downgrade() -> None:
    op.drop_table("worker_beats")
    for name in ("started_at", "next_at", "attempts"):
        op.drop_column("document_reads", name)
    # Readings that nobody asked for did not exist before.
    op.execute("DELETE FROM document_reads WHERE created_by IS NULL")
    op.alter_column("document_reads", "created_by", existing_type=sa.BigInteger(), nullable=False)
    for name in ("ai_pause_reason", "ai_paused_until", "ai_usd_per_month", "ai_reads_per_day", "ai_mode"):
        op.drop_column("companies", name)

"""alerts"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "alert_deliveries",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("notification_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("channel", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=10), server_default="waiting", nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('waiting','sent','failed')", name=op.f("ck_alert_deliveries_status")),
        sa.ForeignKeyConstraint(
            ["notification_id"],
            ["notifications.id"],
            name=op.f("fk_alert_deliveries_notification_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_alert_deliveries_user_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_alert_deliveries")),
        sa.UniqueConstraint(
            "notification_id", "channel", name=op.f("uq_alert_deliveries_notification_id_channel")
        ),
    )
    op.create_index(
        "ix_alert_deliveries_waiting",
        "alert_deliveries",
        ["user_id"],
        unique=False,
        postgresql_where=sa.text("status = 'waiting'"),
    )
    op.add_column("bid_scores", sa.Column("high_alerted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "notifications", sa.Column("kind", sa.String(length=20), server_default="update", nullable=False)
    )
    op.add_column("notifications", sa.Column("link", sa.String(length=200), nullable=True))
    op.add_column("notifications", sa.Column("dedupe_key", sa.String(length=120), nullable=True))
    op.create_unique_constraint(
        op.f("uq_notifications_user_id_dedupe_key"), "notifications", ["user_id", "dedupe_key"]
    )
    op.add_column(
        "users",
        sa.Column(
            "muted_alerts",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )
    # What scores high already is not news.
    op.execute("UPDATE bid_scores SET high_alerted_at = now() WHERE level = 'high'")


def downgrade() -> None:
    op.drop_column("users", "muted_alerts")
    op.drop_constraint(op.f("uq_notifications_user_id_dedupe_key"), "notifications", type_="unique")
    op.drop_column("notifications", "dedupe_key")
    op.drop_column("notifications", "link")
    op.drop_column("notifications", "kind")
    op.drop_column("bid_scores", "high_alerted_at")
    op.drop_index(
        "ix_alert_deliveries_waiting",
        table_name="alert_deliveries",
        postgresql_where=sa.text("status = 'waiting'"),
    )
    op.drop_table("alert_deliveries")

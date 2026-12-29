"""phone code at login, and reports of backups"""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("phone_secret", sa.String(length=255), nullable=True))
    op.add_column("users", sa.Column("phone_secret_pending", sa.String(length=255), nullable=True))
    op.add_column("users", sa.Column("phone_code_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("users", sa.Column("phone_code_step", sa.BigInteger(), nullable=True))
    op.add_column(
        "companies",
        sa.Column("phone_code_for", sa.String(length=20), server_default="nobody", nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_companies_phone_code_for"),
        "companies",
        "phone_code_for IN ('nobody', 'deciders', 'everyone')",
    )
    op.add_column(
        "login_failures",
        sa.Column("wrong_code", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.create_table(
        "recovery_codes",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_recovery_codes_user_id_users")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recovery_codes")),
    )
    op.create_index(op.f("ix_recovery_codes_user_id"), "recovery_codes", ["user_id"])
    op.create_table(
        "backup_reports",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("ok", sa.Boolean(), nullable=False),
        sa.Column("message", sa.String(length=500), nullable=True),
        sa.Column("filename", sa.String(length=255), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("new_files", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_backup_reports")),
    )
    # It uses no table, so it needs no search path. Without this, database checkers warn about it.
    op.execute("ALTER FUNCTION reject_history_change() SET search_path = ''")


def downgrade() -> None:
    op.execute("ALTER FUNCTION reject_history_change() RESET search_path")
    op.drop_table("backup_reports")
    op.drop_table("recovery_codes")
    op.drop_column("login_failures", "wrong_code")
    op.drop_constraint(op.f("ck_companies_phone_code_for"), "companies")
    op.drop_column("companies", "phone_code_for")
    for name in ("phone_code_step", "phone_code_at", "phone_secret_pending", "phone_secret"):
        op.drop_column("users", name)

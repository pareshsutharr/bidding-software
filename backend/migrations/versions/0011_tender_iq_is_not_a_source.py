"""GeM Tender IQ is no longer a source of new tenders. What was copied from it stays.

The row stays too, because past runs point to it.
"""

from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "UPDATE data_sources SET enabled = false, interval_minutes = NULL, config = '{}'::jsonb "
        "WHERE kind = 'tender_iq'"
    )


def downgrade() -> None:
    op.execute("UPDATE data_sources SET enabled = true WHERE kind = 'tender_iq'")

"""GeM Tender IQ as a source of new tenders"""

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "INSERT INTO data_sources (company_id, kind, name) SELECT id, 'tender_iq', 'GeM Tender IQ' FROM companies"
    )


def downgrade() -> None:
    op.execute(
        "DELETE FROM sync_runs WHERE source_id IN (SELECT id FROM data_sources WHERE kind = 'tender_iq')"
    )
    op.execute("DELETE FROM data_sources WHERE kind = 'tender_iq'")

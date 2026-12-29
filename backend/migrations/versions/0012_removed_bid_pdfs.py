"""bid PDFs are removed after they were read; the row and everything read from them stay"""

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("stored_files", sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "stored_files", sa.Column("kept", sa.Boolean(), server_default=sa.text("false"), nullable=False)
    )


def downgrade() -> None:
    # The app before this change expects every file to be there.
    op.execute(
        "DO $$ BEGIN IF EXISTS (SELECT 1 FROM stored_files WHERE removed_at IS NOT NULL) THEN "
        "RAISE EXCEPTION 'Some bid PDFs were already removed, so this change cannot be undone.'; END IF; END $$"
    )
    op.drop_column("stored_files", "kept")
    op.drop_column("stored_files", "removed_at")

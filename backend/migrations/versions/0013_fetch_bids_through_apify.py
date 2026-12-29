"""the button "Fetch bids" works through Apify: its source is on again, with fresh settings"""

from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The old settings were for a test with one keyword. The app fills in what is missing. Nothing is fetched,
    # and nothing costs money, until a person presses the button.
    op.execute(
        "UPDATE data_sources SET enabled = true, interval_minutes = NULL, config = '{}'::jsonb, "
        "name = 'GeM bids through Apify' WHERE kind = 'apify_gem'"
    )


def downgrade() -> None:
    op.execute("UPDATE data_sources SET enabled = false WHERE kind = 'apify_gem'")

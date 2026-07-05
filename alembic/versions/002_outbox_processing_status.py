from collections.abc import Sequence

from alembic import op

revision: str = "002_outbox_processing"
down_revision: str | Sequence[str] | None = "001_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # outbox.status uses VARCHAR-based enum values; no schema change required.
    pass


def downgrade() -> None:
    op.execute(
        "UPDATE outbox SET status = 'pending' WHERE status = 'processing'",
    )

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "003_webhook_outbox"
down_revision: str | Sequence[str] | None = "002_outbox_processing"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "webhook_outbox",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("payment_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "payment_status",
            sa.Enum(
                "pending",
                "succeeded",
                "failed",
                name="payment_status_enum",
                native_enum=False,
                length=20,
                create_constraint=False,
            ),
            nullable=False,
        ),
        sa.Column("webhook_url", sa.String(length=2048), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "pending",
                "processing",
                "sent",
                "failed",
                name="outbox_status_enum",
                native_enum=False,
                length=20,
                create_constraint=False,
            ),
            nullable=False,
            server_default="pending",
        ),
        sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["payment_id"], ["payments.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "payment_id",
            "payment_status",
            name="uq_webhook_outbox_payment_status",
        ),
    )
    op.create_index("ix_webhook_outbox_payment_id", "webhook_outbox", ["payment_id"])
    op.create_index("ix_webhook_outbox_status", "webhook_outbox", ["status"])


def downgrade() -> None:
    op.drop_index("ix_webhook_outbox_status", table_name="webhook_outbox")
    op.drop_index("ix_webhook_outbox_payment_id", table_name="webhook_outbox")
    op.drop_table("webhook_outbox")

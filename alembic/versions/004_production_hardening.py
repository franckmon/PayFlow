from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "004_production_hardening"
down_revision: str | Sequence[str] | None = "003_webhook_outbox"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("outbox", sa.Column("payment_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column("outbox", sa.Column("correlation_id", sa.String(length=255), nullable=True))

    op.execute(
        """
        UPDATE outbox
        SET payment_id = (payload->>'payment_id')::uuid,
            correlation_id = COALESCE(payload->>'correlation_id', payload->>'payment_id')
        WHERE payload ? 'payment_id'
        """,
    )

    op.create_foreign_key(
        "fk_outbox_payment_id_payments",
        "outbox",
        "payments",
        ["payment_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index("ix_outbox_payment_id", "outbox", ["payment_id"], unique=False)

    op.create_index(
        "ix_outbox_status_created_at",
        "outbox",
        ["status", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_webhook_outbox_status_created_at",
        "webhook_outbox",
        ["status", "created_at"],
        unique=False,
    )

    op.create_check_constraint(
        "ck_payments_status_valid",
        "payments",
        "status IN ('pending', 'succeeded', 'failed')",
    )

    op.create_table(
        "dlq_fallback",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("reason", sa.String(length=255), nullable=False),
        sa.Column("body", sa.LargeBinary(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_dlq_fallback_source", "dlq_fallback", ["source"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_dlq_fallback_source", table_name="dlq_fallback")
    op.drop_table("dlq_fallback")
    op.drop_constraint("ck_payments_status_valid", "payments", type_="check")
    op.drop_index("ix_webhook_outbox_status_created_at", table_name="webhook_outbox")
    op.drop_index("ix_outbox_status_created_at", table_name="outbox")
    op.drop_index("ix_outbox_payment_id", table_name="outbox")
    op.drop_constraint("fk_outbox_payment_id_payments", "outbox", type_="foreignkey")
    op.drop_column("outbox", "correlation_id")
    op.drop_column("outbox", "payment_id")

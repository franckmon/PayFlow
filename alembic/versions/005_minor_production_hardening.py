from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "005_minor_production_hardening"
down_revision: str | Sequence[str] | None = "004_production_hardening"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "payments",
        sa.Column("ambiguous_since", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_payments_ambiguous_since",
        "payments",
        ["ambiguous_since"],
        unique=False,
        postgresql_where=sa.text("ambiguous_since IS NOT NULL"),
    )
    op.create_index(
        "ix_payments_status_updated_at",
        "payments",
        ["status", "updated_at"],
        unique=False,
    )

    op.execute(
        """
        DELETE FROM outbox AS older
        USING outbox AS newer
        WHERE older.id > newer.id
          AND older.payment_id IS NOT NULL
          AND older.payment_id = newer.payment_id
          AND older.event_type = newer.event_type
        """,
    )
    op.create_unique_constraint(
        "uq_outbox_payment_id_event_type",
        "outbox",
        ["payment_id", "event_type"],
    )

    op.create_index(
        "ix_outbox_status_updated_at",
        "outbox",
        ["status", "updated_at"],
        unique=False,
    )
    op.create_index(
        "ix_webhook_outbox_status_updated_at",
        "webhook_outbox",
        ["status", "updated_at"],
        unique=False,
    )

    op.add_column(
        "dlq_fallback",
        sa.Column("replayed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_dlq_fallback_replayed_at",
        "dlq_fallback",
        ["replayed_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_dlq_fallback_replayed_at", table_name="dlq_fallback")
    op.drop_column("dlq_fallback", "replayed_at")
    op.drop_index("ix_webhook_outbox_status_updated_at", table_name="webhook_outbox")
    op.drop_index("ix_outbox_status_updated_at", table_name="outbox")
    op.drop_constraint("uq_outbox_payment_id_event_type", "outbox", type_="unique")
    op.drop_index("ix_payments_status_updated_at", table_name="payments")
    op.drop_index("ix_payments_ambiguous_since", table_name="payments")
    op.drop_column("payments", "ambiguous_since")

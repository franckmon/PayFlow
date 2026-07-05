from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "006_production_hardening"
down_revision: str | Sequence[str] | None = "005_minor_production_hardening"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "audit_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("action", sa.String(length=128), nullable=False),
        sa.Column("actor_type", sa.String(length=32), nullable=False),
        sa.Column("actor_hash", sa.String(length=64), nullable=False),
        sa.Column("resource_type", sa.String(length=64), nullable=False),
        sa.Column("resource_id", sa.String(length=255), nullable=True),
        sa.Column("correlation_id", sa.String(length=255), nullable=True),
        sa.Column("client_ip", sa.String(length=64), nullable=True),
        sa.Column(
            "details",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="{}",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_audit_events_action", "audit_events", ["action"], unique=False)
    op.create_index("ix_audit_events_resource_id", "audit_events", ["resource_id"], unique=False)
    op.create_index(
        "ix_audit_events_correlation_id", "audit_events", ["correlation_id"], unique=False
    )
    op.create_index("ix_audit_events_created_at", "audit_events", ["created_at"], unique=False)

    op.add_column(
        "payments",
        sa.Column("api_key_hash", sa.String(length=64), nullable=False, server_default="legacy"),
    )
    op.add_column(
        "payments",
        sa.Column(
            "reconciliation_attempts",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )
    op.add_column(
        "payments",
        sa.Column("reconciliation_poisoned", sa.Boolean(), nullable=False, server_default="false"),
    )

    op.drop_constraint("uq_payments_idempotency_key", "payments", type_="unique")
    op.drop_index("ix_payments_idempotency_key", table_name="payments")
    op.create_index("ix_payments_idempotency_key", "payments", ["idempotency_key"], unique=False)
    op.create_unique_constraint(
        "uq_payments_api_key_idempotency",
        "payments",
        ["api_key_hash", "idempotency_key"],
    )
    op.create_index(
        "ix_payments_reconciliation_poisoned",
        "payments",
        ["reconciliation_poisoned"],
        unique=False,
        postgresql_where=sa.text("reconciliation_poisoned = true"),
    )


def downgrade() -> None:
    op.drop_index("ix_payments_reconciliation_poisoned", table_name="payments")
    op.drop_constraint("uq_payments_api_key_idempotency", "payments", type_="unique")
    op.drop_index("ix_payments_idempotency_key", table_name="payments")
    op.create_index("ix_payments_idempotency_key", "payments", ["idempotency_key"], unique=True)
    op.create_unique_constraint("uq_payments_idempotency_key", "payments", ["idempotency_key"])

    op.drop_column("payments", "reconciliation_poisoned")
    op.drop_column("payments", "reconciliation_attempts")
    op.drop_column("payments", "api_key_hash")

    op.drop_index("ix_audit_events_created_at", table_name="audit_events")
    op.drop_index("ix_audit_events_correlation_id", table_name="audit_events")
    op.drop_index("ix_audit_events_resource_id", table_name="audit_events")
    op.drop_index("ix_audit_events_action", table_name="audit_events")
    op.drop_table("audit_events")

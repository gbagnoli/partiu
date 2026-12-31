"""Persist email AI outcome counters for the Settings diagnostics panel.

Revision ID: 0053_ai_usage
Revises: 0053_email_ai
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0053_ai_usage"
down_revision: str | None = "0053_email_ai"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE email_ai_daily_usage ADD COLUMN successes INTEGER NOT NULL DEFAULT 0")
    op.execute("ALTER TABLE email_ai_daily_usage ADD COLUMN failures INTEGER NOT NULL DEFAULT 0")


def downgrade() -> None:
    with op.batch_alter_table("email_ai_daily_usage") as batch_op:
        batch_op.drop_column("failures")
        batch_op.drop_column("successes")

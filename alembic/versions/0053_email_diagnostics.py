"""Keep compact per-message processing diagnostics for the received emails UI.

Revision ID: 0053_email
Revises: 0052
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0053_email"
down_revision: str | None = "0052"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("received_emails", sa.Column("processing_details", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("received_emails", "processing_details")

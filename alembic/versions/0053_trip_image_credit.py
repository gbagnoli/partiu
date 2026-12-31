"""Persist attribution for selected trip cover images.

Revision ID: 0053_trip_image_credit
Revises: 0052
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0053_trip_image_credit"
down_revision: str | Sequence[str] | None = "0052"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("trips", sa.Column("image_credit", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("trips", "image_credit")

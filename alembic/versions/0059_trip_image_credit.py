"""Persist attribution for selected trip cover images.

Revision ID: 0059_trip_image_credit
Revises: 0058_deploy_usage
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0059_trip_image_credit"
down_revision: str | Sequence[str] | None = "0058_deploy_usage"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("trips", sa.Column("image_credit", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("trips", "image_credit")

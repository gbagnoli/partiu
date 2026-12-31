"""Join deployment history with email AI

Revision ID: 0055_deploy_ai
Revises: 0054_merge_email, 0053_email_ai
Create Date: 2026-12-31 12:13:52.833666

"""
from collections.abc import Sequence


# revision identifiers, used by Alembic.
revision: str = '0055_deploy_ai'
down_revision: tuple[str, str] = ('0054_merge_email', '0053_email_ai')
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass

"""Join deployment history with parser samples

Revision ID: 0056_deploy_samples
Revises: 0055_deploy_ai, 0053_parser_samples

"""
from collections.abc import Sequence


# revision identifiers, used by Alembic.
revision: str = '0056_deploy_samples'
down_revision: tuple[str, str] = ('0055_deploy_ai', '0053_parser_samples')
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass

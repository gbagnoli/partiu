"""Join deployment history with email usage

Revision ID: 0058_deploy_usage
Revises: 0057_deploy_review, 0053_ai_usage

"""
from collections.abc import Sequence


# revision identifiers, used by Alembic.
revision: str = '0058_deploy_usage'
down_revision: tuple[str, str] = ('0057_deploy_review', '0053_ai_usage')
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass

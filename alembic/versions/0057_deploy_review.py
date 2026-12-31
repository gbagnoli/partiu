"""Join deployment history with booking review

Revision ID: 0057_deploy_review
Revises: 0056_deploy_samples, 0054_booking_review

"""
from collections.abc import Sequence


# revision identifiers, used by Alembic.
revision: str = '0057_deploy_review'
down_revision: tuple[str, str] = ('0056_deploy_samples', '0054_booking_review')
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass

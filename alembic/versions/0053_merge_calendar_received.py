"""Join calendar subscriptions and received email migration branches."""

from collections.abc import Sequence

revision: str = "0053_merge"
down_revision: tuple[str, str] = ("0051_calendar", "0052")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass

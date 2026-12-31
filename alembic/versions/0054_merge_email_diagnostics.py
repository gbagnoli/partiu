"""Join the calendar and received-email diagnostics migration branches."""

from collections.abc import Sequence

revision: str = "0054_merge_email"
down_revision: tuple[str, str] = ("0053_merge", "0053_email")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass

"""Per-user quota and message deduplication for email AI."""

from collections.abc import Sequence

from alembic import op

revision: str = "0053_email_ai"
down_revision: str | None = "0052"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""CREATE TABLE user_email_ai_preferences (
        user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        consent INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL)""")
    op.execute("""CREATE TABLE email_ai_daily_usage (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        usage_date TEXT NOT NULL, calls INTEGER NOT NULL DEFAULT 0,
        input_tokens INTEGER NOT NULL DEFAULT 0, output_tokens INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(user_id, usage_date))""")
    op.execute("""CREATE TABLE email_ai_requests (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        message_id TEXT NOT NULL, usage_date TEXT NOT NULL, outcome TEXT NOT NULL,
        updated_at TEXT NOT NULL, next_retry_at TEXT,
        attempts INTEGER NOT NULL DEFAULT 1,
        config_identity TEXT NOT NULL, schema_identity TEXT NOT NULL,
        PRIMARY KEY(user_id, message_id))""")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS user_email_ai_preferences")
    op.execute("DROP TABLE IF EXISTS email_ai_requests")
    op.execute("DROP TABLE IF EXISTS email_ai_daily_usage")

"""Private opt-in samples for improving parsers.

Revision ID: 0053
Revises: 0052
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0053_parser_samples"
down_revision: str | None = "0052"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS parser_samples (
            id TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            message_hash TEXT NOT NULL,
            source_key TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'incomplete',
            metadata TEXT NOT NULL DEFAULT '{}',
            expected TEXT,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            UNIQUE(user_id, message_hash)
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS idx_parser_samples_owner ON parser_samples(user_id, created_at)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_parser_samples_source ON parser_samples(user_id, source_key)")
    op.execute("""
        CREATE TABLE IF NOT EXISTS parser_sample_sources (
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            sample_id TEXT NOT NULL REFERENCES parser_samples(id) ON DELETE CASCADE,
            source_key TEXT NOT NULL,
            PRIMARY KEY (user_id, source_key)
        )
    """)
    op.execute("""
        CREATE TABLE IF NOT EXISTS parser_sample_preferences (
            user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            enabled INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL
        )
    """)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS parser_sample_sources")
    op.execute("DROP TABLE IF EXISTS parser_samples")
    op.execute("DROP TABLE IF EXISTS parser_sample_preferences")

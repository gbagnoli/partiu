"""Persistent calendar feed credentials."""

from alembic import op

revision = "0051_calendar"
down_revision = "0051"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS calendar_subscriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            token_hash TEXT NOT NULL UNIQUE,
            scope TEXT NOT NULL CHECK(scope IN ('all', 'owned', 'shared', 'trip')),
            trip_id TEXT,
            event_filters TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK ((scope = 'trip' AND trip_id IS NOT NULL) OR
                   (scope <> 'trip' AND trip_id IS NULL))
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_calendar_subscriptions_user_id ON calendar_subscriptions(user_id)")
    # A prior fork stamped 0051 after creating only this table. Alembic now
    # treats that shared revision as llm_attempts, so ensure the idempotent
    # upstream schema here for databases created by that historical fork.
    op.execute("""
        CREATE TABLE IF NOT EXISTS llm_attempts (
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            email_message_id TEXT NOT NULL,
            parser_version TEXT NOT NULL,
            attempted_at TEXT NOT NULL DEFAULT (datetime('now')),
            PRIMARY KEY (user_id, email_message_id)
        )
    """)


def downgrade() -> None:
    op.execute("DROP TABLE calendar_subscriptions")

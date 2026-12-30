from alembic import command
from backend.database import _get_alembic_config, db_conn, db_write


class TestMigration:
    def test_merge_revision_upgrades_fresh_and_each_existing_head(self, test_db):
        config = _get_alembic_config()
        for starting_revision in ("base", "0051_calendar", "0052"):
            command.downgrade(config, "base")
            if starting_revision != "base":
                command.upgrade(config, starting_revision)
                with db_conn() as conn:
                    revisions = {
                        row[0]
                        for row in conn.execute(
                            "SELECT version_num FROM alembic_version"
                        ).fetchall()
                    }
                assert revisions == {starting_revision}

            command.upgrade(config, "head")
            with db_conn() as conn:
                tables = {
                    row[0]
                    for row in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                }
            assert {"calendar_subscriptions", "llm_attempts", "received_emails"} <= tables

    def test_existing_revision_shapes_upgrade_with_data_intact(self, test_db):
        config = _get_alembic_config()
        for existing_shape in ("fresh", "upstream", "calendar", "both"):
            command.downgrade(config, "0050")
            with db_write() as conn:
                conn.execute(
                    "INSERT OR IGNORE INTO users (id, username, password_hash, created_at) "
                    "VALUES (1, 'existing', 'x', '2026-01-01')"
                )
                if existing_shape in {"calendar", "both"}:
                    conn.execute("""
                        CREATE TABLE calendar_subscriptions (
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
                    conn.execute(
                        "INSERT INTO calendar_subscriptions "
                        "(user_id,name,token_hash,scope,trip_id,event_filters,created_at,updated_at) "
                        "VALUES (1,'Existing feed','retained-token-hash','all',NULL,'[]','created','updated')"
                    )
                    conn.execute(
                        "CREATE INDEX ix_calendar_subscriptions_user_id "
                        "ON calendar_subscriptions(user_id)"
                    )
                if existing_shape in {"upstream", "both"}:
                    conn.execute("""
                        CREATE TABLE llm_attempts (
                            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                            email_message_id TEXT NOT NULL,
                            parser_version TEXT NOT NULL,
                            attempted_at TEXT NOT NULL DEFAULT (datetime('now')),
                            PRIMARY KEY (user_id, email_message_id)
                        )
                    """)
            if existing_shape != "fresh":
                command.stamp(config, "0051")
            command.upgrade(config, "head")
            with db_conn() as conn:
                tables = {
                    row[0]
                    for row in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                }
                assert "llm_attempts" in tables
                assert "calendar_subscriptions" in tables
                if existing_shape in {"calendar", "both"}:
                    row = conn.execute(
                        "SELECT token_hash, name FROM calendar_subscriptions WHERE user_id=1"
                    ).fetchone()
                    assert tuple(row) == ("retained-token-hash", "Existing feed")
                    index = conn.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='index' "
                        "AND name='ix_calendar_subscriptions_user_id'"
                    ).fetchone()
                    assert index is not None
                else:
                    assert conn.execute(
                        "SELECT count(*) FROM calendar_subscriptions"
                    ).fetchone()[0] == 0

        command.downgrade(config, "0050")
        with db_conn() as conn:
            names = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            assert "calendar_subscriptions" not in names
            assert "llm_attempts" not in names
        command.upgrade(config, "head")

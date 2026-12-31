"""Encrypted, structured AI email review state.

Revision ID: 0054
Revises: 0053
"""

from collections.abc import Sequence
import json

from alembic import op

revision: str = "0054_booking_review"
down_revision: str | None = "0053_email_ai"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE email_candidates ADD COLUMN ai_outcome TEXT")
    op.execute("ALTER TABLE email_candidates ADD COLUMN ai_reservations TEXT")
    op.execute("ALTER TABLE email_candidates ADD COLUMN ai_warnings TEXT")
    op.execute("ALTER TABLE email_candidates ADD COLUMN ai_updated_at TEXT")
    op.execute("ALTER TABLE email_candidates ADD COLUMN manual_only INTEGER NOT NULL DEFAULT 0")
    op.execute("ALTER TABLE email_candidates ADD COLUMN import_flight_ids TEXT NOT NULL DEFAULT '[]'")
    op.execute("ALTER TABLE email_candidates ADD COLUMN import_stay_ids TEXT NOT NULL DEFAULT '[]'")
    op.execute("CREATE INDEX idx_email_candidates_review_expiry ON email_candidates(status, updated_at)")
    # Older review candidates held bounded plaintext. Re-encrypt them in place;
    # `crypto.decrypt` remains tolerant of legacy text if an interrupted upgrade
    # left a row behind.
    from backend.crypto import encrypt, is_encrypted

    bind = op.get_bind()
    for row in bind.exec_driver_sql("SELECT id, body_text, hints FROM email_candidates"):
        body, hints = row[1], row[2]
        updates = {}
        if body and not is_encrypted(body):
            updates["body_text"] = encrypt(body)
        if hints and not is_encrypted(hints):
            updates["hints"] = encrypt(hints)
        legacy_hints = json.loads(hints or "{}")
        flight_ids = legacy_hints.get("import_flight_ids")
        stay_ids = legacy_hints.get("import_stay_ids")
        if updates or flight_ids or stay_ids:
            bind.exec_driver_sql(
                """UPDATE email_candidates SET body_text=COALESCE(?,body_text),
                   hints=COALESCE(?,hints), import_flight_ids=?, import_stay_ids=? WHERE id=?""",
                (
                    updates.get("body_text"), updates.get("hints"),
                    json.dumps(flight_ids or []), json.dumps(stay_ids or []), row[0],
                ),
            )


def downgrade() -> None:
    from backend.crypto import decrypt, is_encrypted

    bind = op.get_bind()
    for row in bind.exec_driver_sql(
        "SELECT id, body_text, hints, import_flight_ids, import_stay_ids FROM email_candidates"
    ):
        body, hints = row[1], row[2]
        updates = {}
        if body and is_encrypted(body):
            updates["body_text"] = decrypt(body)
        if hints and is_encrypted(hints):
            hints = decrypt(hints)
        hints_data = json.loads(hints or "{}")
        flight_ids = json.loads(row[3] or "[]")
        stay_ids = json.loads(row[4] or "[]")
        if flight_ids:
            hints_data["import_flight_ids"] = flight_ids
        if stay_ids:
            hints_data["import_stay_ids"] = stay_ids
        updates["hints"] = json.dumps(hints_data)
        if updates:
            bind.exec_driver_sql(
                "UPDATE email_candidates SET body_text=COALESCE(?,body_text),hints=COALESCE(?,hints) WHERE id=?",
                (updates.get("body_text"), updates.get("hints"), row[0]),
            )
    op.execute("DROP INDEX IF EXISTS idx_email_candidates_review_expiry")
    op.execute("ALTER TABLE email_candidates DROP COLUMN manual_only")
    op.execute("ALTER TABLE email_candidates DROP COLUMN ai_updated_at")
    op.execute("ALTER TABLE email_candidates DROP COLUMN ai_warnings")
    op.execute("ALTER TABLE email_candidates DROP COLUMN ai_reservations")
    op.execute("ALTER TABLE email_candidates DROP COLUMN ai_outcome")
    op.execute("ALTER TABLE email_candidates DROP COLUMN import_stay_ids")
    op.execute("ALTER TABLE email_candidates DROP COLUMN import_flight_ids")

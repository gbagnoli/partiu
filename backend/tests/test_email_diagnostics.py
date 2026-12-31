"""Tests for the optional, privacy-conscious email sync diagnostics sink."""

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

from backend import email_diagnostics as diag


def _configure(monkeypatch, tmp_path, level="DEBUG", max_bytes=10485760, backups=5):
    monkeypatch.setattr(
        diag,
        "settings",
        SimpleNamespace(
            DB_PATH=str(tmp_path / "app.db"),
            EMAIL_LOG_LEVEL=level,
            EMAIL_LOG_MAX_BYTES=max_bytes,
            EMAIL_LOG_BACKUP_COUNT=backups,
            EMAIL_LOG_INCLUDE_SUBJECT=False,
        ),
    )


def _records(tmp_path):
    path = tmp_path / "logs" / "email-sync.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


class TestEmailDiagnostics:
    def test_ui_details_and_disk_redaction(self, monkeypatch, tmp_path):
        _configure(monkeypatch, tmp_path)
        msg = SimpleNamespace(
            message_id="secret-message-id", subject="Passenger Alice <alice@example.com>"
        )
        with diag.sync_scope("imap", user_id=31):
            diag.step(
                msg,
                "parser",
                "matched",
                count=1,
                reason="complete Marriott ticket alice@example.com",
            )
            result = diag.finish(msg, 31, "imported", sender_domain="mail.example.com", total=2)
        assert result["parser_version"]
        assert result["duration_ms"] >= 0
        assert result["steps"] == [
            {
                "stage": "parser",
                "status": "matched",
                "count": 1,
                "reason": "complete Marriott ticket [redacted]",
            }
        ]
        data = (tmp_path / "logs" / "email-sync.jsonl").read_text()
        assert "alice@example.com" not in data
        assert "secret-message-id" not in data
        assert "complete Marriott" in data
        assert "message_hash" in data
        assert "subject" not in data
        assert "user_id" in data

    def test_off_keeps_ui_steps_without_creating_log(self, monkeypatch, tmp_path):
        _configure(monkeypatch, tmp_path, level="OFF")
        msg = SimpleNamespace(message_id="abc")
        diag.step(msg, "fetch", "ok")
        assert diag.finish(msg, 1, "imported")["steps"]
        assert not (tmp_path / "logs").exists()

    def test_info_drops_debug_step(self, monkeypatch, tmp_path):
        _configure(monkeypatch, tmp_path, level="INFO")
        msg = SimpleNamespace(message_id="abc")
        diag.step(msg, "fetch", "ok")
        assert _records(tmp_path) == []
        diag.finish(msg, 1, "nothing")
        assert [r["event"] for r in _records(tmp_path)] == ["message_result"]

    def test_info_keeps_per_message_errors_and_numeric_codes(self, monkeypatch, tmp_path):
        _configure(monkeypatch, tmp_path, level="INFO")
        msg = SimpleNamespace(message_id="message-123456789")
        with diag.sync_scope("imap"):
            diag.step(
                msg,
                "parse.kitinerary",
                "error",
                reason="exit-123456789",
                script="/opt/kitinerary/bin/extractor",
                line=123456789,
                error_type="ExtractorFailure",
                duration_ms=123456789,
            )
        record = next(r for r in _records(tmp_path) if r["event"] == "message_step")
        assert record["level"] == "INFO"
        assert record["script"] == "extractor"
        assert record["line"] == 123456789
        assert record["duration_ms"] == 123456789
        assert record["error_type"] == "ExtractorFailure"
        assert record["reason"] == "exit-123456789"
        assert record["message_hash"] != "message-123456789"
        assert msg._email_diagnostic_steps[0] == {
            "stage": "parse.kitinerary",
            "status": "error",
            "reason": "exit-123456789",
        }

    def test_since_is_validated_and_preserved(self, monkeypatch, tmp_path):
        _configure(monkeypatch, tmp_path)
        diag.event("sync.mode", "full", since="2026-12-31")
        diag.event("sync.mode", "incremental", since="not-a-date")
        records = _records(tmp_path)
        assert records[0]["since"] == "2026-12-31"
        assert "since" not in records[1]

    def test_duration_is_per_message_and_finish_clears_state(self, monkeypatch, tmp_path):
        _configure(monkeypatch, tmp_path, level="OFF")
        clock = [0.0]
        monkeypatch.setattr(diag.time, "monotonic", lambda: clock[0])
        first = SimpleNamespace(message_id="first")
        second = SimpleNamespace(message_id="second")

        clock[0] = 0.5
        diag.step(first, "forwarded", "matched")
        clock[0] = 1.0
        diag.step(first, "attachment.pdf", "parsed")
        clock[0] = 3.0
        diag.step(first, "parse.airline", "matched")
        clock[0] = 4.0
        diag.step(first, "validation", "complete")
        clock[0] = 10.0
        diag.step(second, "parse.gds", "matched")
        clock[0] = 11.0
        diag.step(second, "parse.schema_org", "skipped")

        # finish happens after the batch's later grouping work.
        clock[0] = 40.0
        first_result = diag.finish(first, 1, "imported")
        second_result = diag.finish(second, 1, "nothing")
        assert first_result["duration_ms"] == 3000
        assert second_result["duration_ms"] == 1000
        assert len(first_result["steps"]) == 4
        assert len(second_result["steps"]) == 2
        assert not hasattr(first, "_email_diagnostic_started")
        assert not hasattr(first, "_email_diagnostic_steps")

        # Reusing a message starts a clean duration and clean step list.
        clock[0] = 50.0
        diag.step(first, "parse.airline", "matched")
        clock[0] = 53.0
        diag.step(first, "flight", "created")
        reused_result = diag.finish(first, 1, "imported")
        assert reused_result["duration_ms"] == 3000
        assert [item["stage"] for item in reused_result["steps"]] == ["parse.airline", "flight"]

    def test_failure_isolation_and_silent_disk_failure(self, monkeypatch, tmp_path):
        _configure(monkeypatch, tmp_path)
        monkeypatch.setattr(
            diag, "_write", lambda record: (_ for _ in ()).throw(OSError("private data"))
        )
        msg = SimpleNamespace(message_id="abc")
        diag.event("imap", "failed", reason="safe")
        diag.step(msg, "reader", "failed")
        assert diag.finish(msg, 1, "error")["steps"]

    def test_rotation_and_private_modes(self, monkeypatch, tmp_path):
        _configure(monkeypatch, tmp_path, max_bytes=1024, backups=2)
        for index in range(40):
            diag.event("sync", "progress", reason=f"step-{index}-" + "x" * 80)
        active = tmp_path / "logs" / "email-sync.jsonl"
        assert active.exists()
        assert active.stat().st_size <= 1024
        assert active.stat().st_mode & 0o077 == 0
        assert (tmp_path / "logs").stat().st_mode & 0o077 == 0
        assert (tmp_path / "logs" / "email-sync.jsonl.1").exists()

    def test_nested_and_concurrent_contexts_have_unique_correlation(self, monkeypatch, tmp_path):
        _configure(monkeypatch, tmp_path)

        def run(index):
            with diag.sync_scope(f"source-{index}") as sync_id:
                diag.event("sync", "running", total=index)
                return sync_id

        with ThreadPoolExecutor(max_workers=8) as pool:
            ids = list(pool.map(run, range(16)))
        assert len(set(ids)) == len(ids)
        records = _records(tmp_path)
        corr = {r["sync_id"] for r in records if r.get("event") == "event"}
        assert corr == set(ids)

    def test_subject_is_opt_in_and_sanitized(self, monkeypatch, tmp_path):
        _configure(monkeypatch, tmp_path)
        monkeypatch.setattr(diag.settings, "EMAIL_LOG_INCLUDE_SUBJECT", True)
        diag.event(
            "imap",
            "ok",
            subject="Alice alice@example.com ticket 123456789 PNR: ABCDEF 1234567890123",
        )
        record = _records(tmp_path)[0]
        assert (
            record["subject"] == "Alice [redacted] ticket 123456789 booking [redacted] [redacted]"
        )
        assert len(diag._clean_subject("x" * 100000)) <= 200

    def test_unwritable_parent_is_best_effort(self, monkeypatch, tmp_path):
        blocker = tmp_path / "not-a-directory"
        blocker.write_text("x")
        _configure(monkeypatch, tmp_path)
        monkeypatch.setattr(diag.settings, "DB_PATH", str(blocker / "app.db"))
        diag.event("sync", "ok")

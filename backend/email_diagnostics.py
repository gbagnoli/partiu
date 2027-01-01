"""Best-effort, privacy-conscious diagnostics for email sync.

Diagnostics are intentionally independent of the database and parser imports:
the UI can retain per-message steps while the optional JSONL sink is disabled.
"""

from __future__ import annotations

import contextvars
import hashlib
import json
import logging
import os
import re
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from .config import settings

_context: contextvars.ContextVar[tuple[str, float] | None] = contextvars.ContextVar(
    "email_sync_diagnostics", default=None
)
_lock = threading.RLock()
_handler: _PrivateRotatingHandler | None = None
_handler_signature: tuple[str, int, int] | None = None
_EMAIL = re.compile(r"\b[^\s<>@]+@[^\s<>@]+\b", re.I)
_SPACE = re.compile(r"\s+")
_BOOKING_REF = re.compile(
    r"\b(?:booking|reservation|confirmation|record\s*locator|pnr)"
    r"(?:\s*(?:reference|ref|code|number|no))?\s*(?:is\s*)?[:#-]?\s*[A-Z0-9]{5,13}\b",
    re.I,
)
_TICKET_NUMBER = re.compile(r"\b\d{10,13}\b")
_ALLOWED = {
    "source",
    "stage",
    "status",
    "count",
    "reason",
    "duration_ms",
    "outcome",
    "parser_version",
    "sender_domain",
    "subject",
    "error_type",
    "sync_id",
    "user_id",
    "total",
    "processed",
    "attachment_count",
    "line",
    "script",
    "message_hash",
    "airline",
    "stays_created",
    "flights_updated",
    "emails_fetched",
    "car_rentals_created",
    "plan_items_created",
    "flights_created",
    "emails_processed",
    "errors",
    "error_class",
    "exit_code",
    "since",
}
_STEP_LIMIT = 100
_STEP_TEXT_LIMIT = 160


class _PrivateRotatingHandler(RotatingFileHandler):
    """A dedicated rotating handler; never installed on a global logger."""

    def _open(self):
        fd = os.open(self.baseFilename, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
        try:
            stream = os.fdopen(fd, self.mode, encoding=self.encoding, errors=self.errors)
        except Exception:
            try:
                os.close(fd)
            except OSError:
                pass
            raise
        try:
            os.fchmod(stream.fileno(), 0o600)
        except Exception:
            stream.close()
            raise
        return stream

    def handleError(self, record):  # noqa: N802 - logging handler API
        # Diagnostics must never print message data to stderr on an I/O failure.
        return


def _clean(value: Any, limit: int = _STEP_TEXT_LIMIT) -> str:
    """Return bounded display text with common address and token shapes removed."""
    try:
        text = _SPACE.sub(" ", str(value)[: max(512, limit * 4)]).strip()
        text = _EMAIL.sub("[redacted]", text)
        return text[:limit]
    except Exception:
        return ""


def _clean_subject(value: Any) -> str:
    """Bound input before regex work and scrub common booking identifiers."""
    try:
        text = str(value)[:512]
        text = _EMAIL.sub("[redacted]", text)
        text = _BOOKING_REF.sub("booking [redacted]", text)
        text = _TICKET_NUMBER.sub("[redacted]", text)
        return _SPACE.sub(" ", text).strip()[:200]
    except Exception:
        return ""


def _message_hash(msg: Any) -> str:
    try:
        raw = str(getattr(msg, "message_id", ""))
        return hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()[:16]
    except Exception:
        return "unknown"


def _level() -> str:
    try:
        level = str(settings.EMAIL_LOG_LEVEL).upper()
        return level if level in {"OFF", "INFO", "DEBUG"} else "INFO"
    except Exception:
        return "OFF"


def _safe_fields(fields: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in fields.items():
        if key not in _ALLOWED or value is None:
            continue
        if key == "sender_domain":
            domain = _clean(value, 253).lower().strip(" .")
            if "@" in domain or not re.fullmatch(r"[a-z0-9.-]{1,253}", domain):
                continue
            result[key] = domain
        elif key in {
            "count",
            "duration_ms",
            "user_id",
            "total",
            "processed",
            "attachment_count",
            "line",
            "stays_created",
            "flights_updated",
            "emails_fetched",
            "car_rentals_created",
            "plan_items_created",
            "flights_created",
            "emails_processed",
            "errors",
            "exit_code",
        }:
            try:
                result[key] = max(0, min(int(value), 2**31 - 1))
            except (TypeError, ValueError, OverflowError):
                continue
        elif key == "subject":
            if settings.EMAIL_LOG_INCLUDE_SUBJECT:
                result[key] = _clean_subject(value)
        elif key == "since":
            try:
                result[key] = date.fromisoformat(str(value)).isoformat()
            except (TypeError, ValueError):
                continue
        elif key == "script":
            result[key] = Path(_clean(value, 200)).name[:100]
        elif key == "airline":
            name = _clean(value, 60)
            if re.fullmatch(r"[A-Za-z0-9 .&'-]{1,60}", name):
                result[key] = name
        elif key == "error_class":
            name = _clean(value, 80)
            if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,79}", name):
                result[key] = name
        elif key == "message_hash":
            value = str(value)
            if re.fullmatch(r"[0-9a-f]{16}", value):
                result[key] = value
        elif key == "sync_id":
            result[key] = _clean(value, 40)
        else:
            result[key] = _clean(value, 100)
    return result


def _write(record: dict[str, Any]) -> None:
    """Append one JSON object with bounded rotation; failures never escape."""
    try:
        path = Path(settings.DB_PATH).parent / "logs" / "email-sync.jsonl"
        max_bytes = max(1024, int(settings.EMAIL_LOG_MAX_BYTES))
        backups = max(0, min(20, int(settings.EMAIL_LOG_BACKUP_COUNT)))
        global _handler, _handler_signature
        with _lock:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            if path.is_symlink():
                return
            signature = (str(path), max_bytes, backups)
            if _handler is None or _handler_signature != signature:
                if _handler is not None:
                    _handler.close()
                _handler = _PrivateRotatingHandler(
                    path, maxBytes=max_bytes, backupCount=backups, encoding="utf-8"
                )
                _handler.setFormatter(logging.Formatter("%(message)s"))
                _handler_signature = signature
            item = logging.LogRecord(
                "email_diagnostics",
                logging.INFO,
                "",
                0,
                json.dumps(record, ensure_ascii=False, separators=(",", ":")),
                (),
                None,
            )
            _handler.handle(item)
    except Exception:
        return


def _emit(level: str, kind: str, fields: dict[str, Any]) -> None:
    try:
        configured = _level()
        if configured == "OFF" or (configured == "INFO" and level == "DEBUG"):
            return
        current = _context.get()
        safe = _safe_fields(fields)
        if current:
            safe["sync_id"] = current[0]
        record = {
            "timestamp": datetime.now(UTC).isoformat(timespec="milliseconds"),
            "event": kind,
            "level": level,
            **safe,
        }
        _write(record)
    except Exception:
        return


@contextmanager
def sync_scope(source: str, user_id: int | None = None, **fields: Any) -> Iterator[str]:
    """Set a unique correlation id for a sync operation and record its outcome."""
    sync_id = os.urandom(12).hex()
    started = time.monotonic()
    token = _context.set((sync_id, started))
    _emit("INFO", "sync_start", {"source": source, "user_id": user_id, **fields})
    error_type: str | None = None
    try:
        yield sync_id
    except BaseException as exc:
        error_type = type(exc).__name__
        raise
    finally:
        elapsed = max(0, int((time.monotonic() - started) * 1000))
        final = {"source": source, "duration_ms": elapsed, "user_id": user_id}
        if error_type:
            final.update({"status": "error", "error_type": error_type})
        else:
            final["status"] = "finished"
        _emit("INFO", "sync_end", final)
        _context.reset(token)


def event(stage: str, status: str, **fields: Any) -> None:
    """Record an aggregate sync or IMAP event using allowlisted fields only."""
    try:
        _emit("INFO", "event", {"stage": stage, "status": status, **fields})
    except Exception:
        return


def step(
    msg: Any,
    stage: str,
    status: str,
    *,
    count: int | None = None,
    reason: str | None = None,
    **fields: Any,
) -> None:
    """Attach a bounded safe step to a message and emit a DEBUG breadcrumb."""
    try:
        record: dict[str, Any] = {"stage": _clean(stage, 50), "status": _clean(status, 40)}
        if count is not None:
            try:
                record["count"] = max(0, min(int(count), 2**31 - 1))
            except (TypeError, ValueError, OverflowError):
                pass
        if reason is not None:
            record["reason"] = _clean(reason)
        if "airline" in fields:
            record.update(_safe_fields({"airline": fields["airline"]}))
        steps = getattr(msg, "_email_diagnostic_steps", None)
        if not isinstance(steps, list):
            steps = []
            setattr(msg, "_email_diagnostic_steps", steps)
        now = time.monotonic()
        if stage not in {"forwarded", "routing"} and not hasattr(msg, "_email_diagnostic_started"):
            setattr(msg, "_email_diagnostic_started", now)
        if hasattr(msg, "_email_diagnostic_started"):
            setattr(msg, "_email_diagnostic_last_step", now)
        if len(steps) < _STEP_LIMIT:
            steps.append(record)
        severity = "INFO" if status.lower() in {"error", "rejected"} else "DEBUG"
        _emit(
            severity,
            "message_step",
            {
                "stage": stage,
                "status": status,
                "count": count,
                "reason": reason,
                "message_hash": _message_hash(msg),
                **fields,
            },
        )
    except Exception:
        return


def finish(msg: Any, user_id: int, outcome: str, **fields: Any) -> dict[str, Any]:
    """Return UI diagnostics and emit a compact INFO result."""
    try:
        started = getattr(msg, "_email_diagnostic_started", None)
        last_step = getattr(msg, "_email_diagnostic_last_step", started)
        duration = max(0, int((last_step - started) * 1000)) if started is not None else 0
        from .parsers.builtin_rules import PARSER_VERSION

        existing = getattr(msg, "_email_diagnostic_steps", [])
        steps = [dict(item) for item in existing[:_STEP_LIMIT] if isinstance(item, dict)]
        result = {"parser_version": str(PARSER_VERSION), "duration_ms": duration, "steps": steps}
        for attribute in (
            "_email_diagnostic_steps",
            "_email_diagnostic_started",
            "_email_diagnostic_last_step",
        ):
            try:
                delattr(msg, attribute)
            except AttributeError:
                pass
        payload = {
            "outcome": outcome,
            "duration_ms": duration,
            "parser_version": str(PARSER_VERSION),
            "message_hash": _message_hash(msg),
            "user_id": user_id,
        }
        subject = getattr(msg, "subject", None)
        sender = getattr(msg, "sender", None)
        if subject:
            payload["subject"] = subject
        if sender:
            address = re.search(r"@([A-Za-z0-9.-]+)", str(sender))
            if address:
                payload["sender_domain"] = address.group(1).lower()
        payload.update({key: value for key, value in fields.items() if key in _ALLOWED})
        _emit("INFO", "message_result", payload)
        return result
    except Exception:
        return {"parser_version": "", "duration_ms": 0, "steps": []}

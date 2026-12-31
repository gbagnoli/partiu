"""Opt-in capture and private artifact handling for parser samples.

Only a scrubbed, text-only MIME message is persisted. Source mail is never
written to disk, and the per-user consent row plus the global operator switch
are checked at every capture boundary.
"""

from __future__ import annotations

import email
import email.policy
import email.utils
import hashlib
import html
import json
import os
import re
import shutil
import tempfile
import uuid
import zipfile
from datetime import UTC, datetime, timedelta
from email.message import Message
from pathlib import Path
from typing import Any

from ..config import settings
from ..database import db_conn, db_write, get_db_path
from ..utils import now_iso

_EMAIL = re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b")
_PHONE = re.compile(r"(?<!\d)(?:\+?\d[\d ()-]{8,}\d)(?!\d)")
_CARD = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")
_LONG_ID = re.compile(r"(?i)(\b(?:passport|document|ticket|e-ticket|booking|reservation|confirmation|loyalty|frequent\s*flyer|member|account|card|pnr|record\s*locator|payment|reference)(?:\s+(?:reference|ref|code|number|no\.?|id))?\s*[:#-]?\s*)([A-Z0-9][A-Z0-9-]{4,19})\b")
_URL = re.compile(r"(?i)\bhttps?://[^\s<>\"']+")
_HTML_ATTR = re.compile(r"(?is)\s+(?:href|src|action|srcset|data-[\w-]+|style|on\w+)\s*=\s*(?:\"[^\"]*\"|'[^']*'|[^\s>]+)")
_NAME = re.compile(r"(?i)\b(?:passenger|traveller|travelers?|customer|guest|name|passageiro|pasajero|nome)\s*[:=]\s*([^<\r\n]{2,80})")
_DROP_HEADERS = {"received", "return-path", "to", "cc", "bcc", "reply-to", "delivered-to", "x-original-to", "x-forwarded-to", "authentication-results", "received-spf", "dkim-signature", "arc-seal", "arc-message-signature", "arc-authentication-results"}


def _sample_dir() -> Path:
    db_path = Path(get_db_path()).resolve()
    return db_path.parent / f".{db_path.name}.parser-samples"


def _parser_version() -> str:
    try:
        from ..parsers.builtin_rules import PARSER_VERSION
        return PARSER_VERSION
    except Exception:
        return "unknown"


def _sender_domain(message: Message) -> str:
    address = email.utils.parseaddr(str(message.get("From", "")))[1]
    return address.rsplit("@", 1)[-1].lower() if "@" in address else "unknown"


def _booking_type(expected: dict | None) -> str:
    reservations = expected.get("reservations", []) if isinstance(expected, dict) else []
    kinds = {item.get("type") for item in reservations if isinstance(item, dict)}
    return "+".join(sorted(kind for kind in kinds if kind in {"flight", "stay"})) or "unknown"


def _language(message: Any) -> str:
    text = (str(message.get("Subject", "")) + " " + " ".join(
        str(part.get_content()) for part in message.walk() if part.get_content_type() == "text/plain"
    )).casefold()
    markers = {
        "pt": ("reserva", "passagem", "voo", "localizador"),
        "es": ("reserva", "vuelo", "localizador", "confirmación"),
        "de": ("buchung", "flug", "reservierung"),
        "fr": ("réservation", "vol", "billet"),
        "it": ("prenotazione", "volo", "biglietto"),
        "sv": ("bokning", "flyg", "resehandling"),
        "tr": ("rezervasyon", "uçuş", "bilet"),
    }
    return max(markers, key=lambda lang: sum(word in text for word in markers[lang])) if any(word in text for group in markers.values() for word in group) else "en"


def _raw_bytes(message: Message | bytes | str) -> bytes:
    if isinstance(message, bytes):
        return message
    if isinstance(message, str):
        return message.encode("utf-8", errors="replace")
    raw_eml = getattr(message, "raw_eml", None)
    if isinstance(raw_eml, bytes) and raw_eml:
        return raw_eml
    # Sync's lightweight message wrapper is not a MIME Message. Rebuild only
    # its text fields if a server didn't retain the original RFC822 bytes.
    if hasattr(message, "body") and hasattr(message, "subject"):
        from email.message import EmailMessage as MimeMessage

        rebuilt = MimeMessage()
        rebuilt["Subject"] = str(message.subject)
        rebuilt["From"] = str(getattr(message, "sender", "sender@example.invalid"))
        rebuilt.set_content(str(message.body or ""))
        html_body = getattr(message, "html_body", None)
        if html_body:
            rebuilt.add_alternative(str(html_body), subtype="html")
        return rebuilt.as_bytes(policy=email.policy.SMTP)
    return message.as_bytes(policy=email.policy.SMTP)


def _scrub_text(text: str, seed: str, known_names: list[str] | None = None) -> str:
    # Stable token values let the same template compare across captures while
    # making all booking/customer identifiers unusable outside the archive.
    def token(label: str) -> str:
        return "SAMPLE" + hashlib.sha256(f"{seed}:{label}".encode()).hexdigest()[:8].upper()

    names: list[str] = list(known_names or [])
    names.sort(key=len, reverse=True)
    for name in names:
        if len(name) >= 4:
            text = re.sub(re.escape(name), "Sample Traveller", text, flags=re.IGNORECASE)
    text = re.sub(r"(?i)(\b(?:date of birth|birth date|dob|birthday)\s*[:=]\s*)\d{4}-\d{2}-\d{2}", r"\g<1>1970-01-01", text)
    text = _NAME.sub(lambda m: m.group(0).split(":", 1)[0].split("=", 1)[0] + ": Sample Traveller", text)
    text = _EMAIL.sub("traveller@example.invalid", text)
    iso_dates: list[str] = []
    def protect_date(match: re.Match) -> str:
        iso_dates.append(match.group(0))
        return f"DATEPLACEHOLDER{len(iso_dates) - 1}END"
    text = re.sub(r"\b\d{4}-\d{2}-\d{2}(?=T|\b)", protect_date, text)
    text = _PHONE.sub("+1-555-0100", text)
    text = _CARD.sub("0000000000000000", text)
    for index, value in enumerate(iso_dates):
        text = text.replace(f"DATEPLACEHOLDER{index}END", value)
    def replace_identifier(match: re.Match) -> str:
        value = match.group(2)
        # A regular word such as "confirmation" can follow "booking" in a
        # subject; only opaque-looking values are treated as identifiers.
        if not (any(char.isdigit() for char in value) or value.isupper()):
            return match.group(0)
        return match.group(1) + "SAMPLE-REFERENCE"

    text = _LONG_ID.sub(replace_identifier, text)
    text = _URL.sub("https://example.invalid/redacted", text)
    # Common inline name-bearing phrase shapes, including all-caps ticket names.
    text = re.sub(r"(?im)(\b(?:dear|hello|hi|mr\.?|mrs\.?|ms\.?|passenger)\s+)[A-ZÀ-ÖØ-Þ][A-ZÀ-ÖØ-Þ'’-]*(?:\s+[A-ZÀ-ÖØ-Þ][A-ZÀ-ÖØ-Þ'’-]*){1,3}", r"\1Sample Traveller", text)
    return text


def sanitize_eml(raw: bytes, sample_seed: str) -> tuple[bytes, bool]:
    """Return deterministic text-only MIME; bool says binary content was removed."""
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    incomplete = False
    known_names: list[str] = []
    for header in ("From", "Sender", "Reply-To", "To", "Cc"):
        for _, name in email.utils.getaddresses(msg.get_all(header, [])):
            if len(name.split()) >= 2:
                known_names.append(name.strip())
    for part in msg.walk():
        if part.get_content_type() in {"text/plain", "text/html"}:
            try:
                for match in _NAME.finditer(str(part.get_content())):
                    candidate = match.group(1).split("<", 1)[0].strip()
                    if len(candidate.split()) >= 2:
                        known_names.append(candidate)
            except Exception:
                continue
    # Keep only useful template headers, replace person-owned headers, and
    # eliminate every transport / authentication header (including RFC2047 data).
    for key in list(msg.keys()):
        lowered = key.lower()
        if lowered in _DROP_HEADERS or lowered.startswith(("x-", "arc-")) or lowered not in {"from", "sender", "subject", "mime-version", "content-type", "content-transfer-encoding", "content-disposition"}:
            del msg[key]
        elif lowered in {"from", "sender"}:
            value = str(msg.get(key, ""))
            match = re.search(r"@([A-Za-z0-9.-]+)", value)
            domain = match.group(1).lower() if match else "example.invalid"
            del msg[key]
            msg["From"] = f"Sample Sender <sender@{domain}>"
        elif lowered == "subject":
            value = str(msg.get(key, ""))
            value = _scrub_text(value, sample_seed, known_names)
            del msg[key]
            msg["Subject"] = value[:240]

    def clean_part(part: Any, is_root: bool = False) -> None:
        nonlocal incomplete
        if part.is_multipart():
            for key in list(part.keys()):
                allowed = {"mime-version", "content-type", "content-transfer-encoding", "content-disposition"}
                if is_root:
                    allowed.update({"from", "subject"})
                if key.lower() not in allowed:
                    del part[key]
            # MIME preamble/epilogue are free-form text and can contain quoted
            # addresses or booking deep links too.
            if part.preamble:
                part.preamble = _scrub_text(part.preamble, sample_seed, known_names)
            if part.epilogue:
                part.epilogue = _scrub_text(part.epilogue, sample_seed, known_names)
            for child in list(part.iter_parts()):
                if child.get_content_disposition() == "attachment" or child.get_content_maintype() not in {"text", "multipart"}:
                    part._payload.remove(child)
                    incomplete = True
                else:
                    clean_part(child)
            # Remove filename and content-id parameters, which often encode
            # ticket numbers or passenger names.
            for child in part.iter_parts():
                if child.get_filename():
                    child.set_param("name", None, header="Content-Type")
                    child.set_param("filename", None, header="Content-Disposition")
            return
        ctype = part.get_content_type()
        for key in list(part.keys()):
            allowed = {"mime-version", "content-type", "content-transfer-encoding", "content-disposition"}
            if is_root:
                allowed.update({"from", "subject"})
            if key.lower() not in allowed:
                del part[key]
        if ctype not in {"text/plain", "text/html"}:
            incomplete = True
            part.set_content("[non-text content removed]", subtype="plain")
            return
        try:
            text = part.get_content()
        except (LookupError, UnicodeError, KeyError):
            text = part.get_payload(decode=True).decode("utf-8", "replace") if part.get_payload(decode=True) else ""
        if ctype == "text/html":
            text = re.sub(r"(?is)<!--.*?-->", "", text)
            text = re.sub(r"(?is)<(?:script|style|form|iframe|svg)\b.*?</(?:script|style|form|iframe|svg)\s*>", "", text)
            # Keep element/tag structure for parser evaluation but no attributes
            # at all: links, tracking pixels, inline values and user ids vanish.
            text = re.sub(r"(?is)<([a-z][a-z0-9:-]*)\b[^>]*>", r"<\1>", text)
        text = _scrub_text(text, sample_seed, known_names)
        part.set_content(text, subtype="html" if ctype == "text/html" else "plain", charset="utf-8")

    clean_part(msg, is_root=True)
    if not msg.get("From"):
        msg["From"] = "Sample Sender <sender@example.invalid>"
    # RFC message id and date are source identifiers; deterministic synthetic values.
    for key in ("Message-ID", "Date"):
        if msg.get(key):
            del msg[key]
    msg["Message-ID"] = f"<{hashlib.sha256(sample_seed.encode()).hexdigest()[:24]}@sample.invalid>"
    # MIME boundaries are transport-generated randomness, not template content.
    # Canonicalize them recursively so identical mail hashes identically.
    def canonicalize(part: Any, path: str = "0") -> None:
        if part.is_multipart():
            part.set_boundary("sample-" + hashlib.sha256(path.encode()).hexdigest()[:16])
            for index, child in enumerate(part.iter_parts()):
                canonicalize(child, f"{path}.{index}")
    canonicalize(msg)
    return msg.as_bytes(policy=email.policy.SMTP), incomplete


def _enabled(user_id: int) -> bool:
    if not settings.PARSER_SAMPLES_ENABLED:
        return False
    with db_conn() as conn:
        row = conn.execute("SELECT enabled FROM parser_sample_preferences WHERE user_id = ?", (user_id,)).fetchone()
    return bool(row and row["enabled"])


def set_enabled(user_id: int, enabled: bool) -> None:
    with db_write() as conn:
        conn.execute("INSERT INTO parser_sample_preferences(user_id, enabled, updated_at) VALUES (?, ?, ?) ON CONFLICT(user_id) DO UPDATE SET enabled=excluded.enabled, updated_at=excluded.updated_at", (user_id, int(enabled), now_iso()))


def _atomic_write(path: Path, payload: bytes) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    fd, temp_name = tempfile.mkstemp(prefix=".tmp-", dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def _create(user_id: int, message: Message | bytes | str, source: str, expected: dict | None = None, metadata: dict | None = None) -> str | None:
    if not _enabled(user_id):
        return None
    raw = _raw_bytes(message)
    raw_digest = hashlib.sha256(raw).hexdigest()
    sample_id = str(uuid.uuid4())
    sanitized, incomplete = sanitize_eml(raw, "parser-sample-v1")
    if expected:
        for reservation in expected.get("reservations", []):
            reference = reservation.get("booking_reference") if isinstance(reservation, dict) else None
            if reference:
                sanitized = sanitized.replace(str(reference).encode(), b"SAMPLE-REFERENCE")
    digest = hashlib.sha256(sanitized).hexdigest()
    original_msg = email.message_from_bytes(raw, policy=email.policy.default)
    wrapper_message_id = getattr(message, "message_id", None)
    source_id = str(wrapper_message_id or original_msg.get("Message-ID") or raw_digest).strip().lower()
    source_key = hashlib.sha256(source_id.encode()).hexdigest()
    now = datetime.now(UTC)
    safe_expected = _sanitize_expected(expected) if expected is not None else None
    expires = now + timedelta(days=max(1, settings.PARSER_SAMPLES_RETENTION_DAYS))
    safe_metadata = {k: v for k, v in (metadata or {}).items() if k in {"parser_version", "reason", "source", "native_outcome", "booking_type", "language", "sender_domain"} and isinstance(v, (str, int, float, bool, type(None)))}
    safe_metadata.update({"incomplete": incomplete, "source": source,
                          "parser_version": str(safe_metadata.get("parser_version") or _parser_version()),
                          "anonymization_version": "1",
                          "native_outcome": str(safe_metadata.get("native_outcome") or ("incomplete_attachment" if incomplete else "unsupported")),
                          "booking_type": str(safe_metadata.get("booking_type") or _booking_type(safe_expected)),
                          "language": str(safe_metadata.get("language") or _language(original_msg)),
                          "sender_domain": str(safe_metadata.get("sender_domain") or _sender_domain(original_msg))})
    folder = _sample_dir() / str(user_id) / sample_id
    folder.mkdir(mode=0o700, parents=True)
    os.chmod(_sample_dir(), 0o700)
    os.chmod(_sample_dir() / str(user_id), 0o700)
    os.chmod(folder, 0o700)
    _atomic_write(folder / "confirmation.eml", sanitized)
    _atomic_write(folder / "metadata.json", json.dumps(safe_metadata, sort_keys=True, indent=2).encode())
    if safe_expected is not None:
        _atomic_write(folder / "expected.json", json.dumps(safe_expected, sort_keys=True, indent=2).encode())
    with db_write() as conn:
        conn.execute("INSERT OR IGNORE INTO parser_samples(id,user_id,message_hash,source_key,source,status,metadata,expected,created_at,expires_at) VALUES(?,?,?,?,?,?,?,?,?,?)", (sample_id, user_id, digest, source_key, source, "incomplete" if incomplete else "pending", json.dumps(safe_metadata), json.dumps(safe_expected) if safe_expected is not None else None, now.isoformat(), expires.isoformat()))
        row = conn.execute("SELECT id FROM parser_samples WHERE user_id=? AND message_hash=?", (user_id, digest)).fetchone()
        if row:
            conn.execute(
                "INSERT OR IGNORE INTO parser_sample_sources(user_id, sample_id, source_key) VALUES (?, ?, ?)",
                (user_id, row["id"], source_key),
            )
    if row["id"] != sample_id:
        shutil.rmtree(folder, ignore_errors=True)
        return row["id"]
    _prune(user_id)
    return sample_id


def capture_unsupported_booking(email_msg: Any, user_id: int, source: str = "sync") -> bool:
    """Capture a deliberate booking-like unsupported message, independent of AI."""
    try:
        from ..parsers.booking_signal import _MARKETING_SUBJECT, looks_like_flight_booking

        if hasattr(email_msg, "body"):
            subject = str(getattr(email_msg, "subject", ""))
            text = "\n".join(str(getattr(email_msg, key, "") or "") for key in ("body", "html_body"))
        else:
            subject = str(email_msg.get("Subject", ""))
            text = "\n".join(str(p.get_content()) for p in email_msg.walk() if p.get_content_type() in {"text/plain", "text/html"})
        # Sync capture is limited to mail the traveller deliberately forwarded.
        # Uploaded and reviewed mail use their explicit capture functions.
        from ..parsers.email_connector import FORWARDED_SUBJECT_RE
        if source == "sync" and not FORWARDED_SUBJECT_RE.search(subject):
            return False
        if _MARKETING_SUBJECT.search(subject):
            return False
        flight_booking = looks_like_flight_booking(subject, text)
        stay_subject = bool(re.search(r"(?i)\b(?:booking|reservation|stay|accommodation|hotel)\b", subject)) and not bool(re.search(r"(?i)\b(?:offer|discount|newsletter|inspiration|deal|sale)\b", subject))
        stay_booking = stay_subject and bool(re.search(r"(?i)\b(?:check[- ]?in|arrival)\b", text)) and bool(re.search(r"(?i)\b(?:check[- ]?out|departure)\b", text))
        if not (flight_booking or stay_booking):
            return False
        return _create(user_id, email_msg, source, metadata={"reason": "unsupported_booking" if flight_booking else "unsupported_stay", "booking_type": "flight" if flight_booking else "stay"}) is not None
    except Exception:
        return False


def capture_reviewed_booking(user_id: int, raw_email: Message | bytes | str, expected: dict, metadata: dict | None = None) -> str | None:
    return _create(user_id, raw_email, "reviewed", {"schema_version": 1, "reservations": expected.get("reservations", [])}, metadata)


def capture_submitted_eml(user_id: int, raw_email: bytes | str) -> str | None:
    """Store a .eml the signed-in traveller explicitly submits for review."""
    return _create(
        user_id,
        raw_email,
        "submitted",
        {"schema_version": 1, "reservations": []},
        {"reason": "user_submitted"},
    )


def _sanitize_expected(expected: dict | None) -> dict | None:
    if expected is None:
        return None
    def clean(value):
        if isinstance(value, str):
            return _scrub_text(value, "parser-sample-v1")
        if isinstance(value, list):
            return [clean(item) for item in value]
        if isinstance(value, dict):
            output = {}
            for key, item in value.items():
                normalized = str(key).lower()
                if normalized in {"booking_reference", "pnr", "record_locator", "ticket_number", "loyalty_number", "card_number", "payment_reference"} and item:
                    output[str(key)] = "SAMPLE-REFERENCE"
                elif normalized in {"passenger_name", "customer_name", "traveller_name", "travelers_name"} and item:
                    output[str(key)] = "Sample Traveller"
                else:
                    output[str(key)] = clean(item)
            return output
        return value
    return clean(expected)


def attach_expected(user_id: int, message_id: str, reservations: list[dict]) -> bool:
    """Attach reviewed expected output to a captured sample via source hash lookup."""
    if not _enabled(user_id):
        return False
    _prune(user_id)
    digest = hashlib.sha256(message_id.strip().lower().encode()).hexdigest()
    with db_conn() as conn:
        row = conn.execute("SELECT s.id, s.status FROM parser_sample_sources p JOIN parser_samples s ON s.id=p.sample_id WHERE p.user_id=? AND p.source_key=?", (user_id, digest)).fetchone()
    if not row:
        return False
    allowed = {
        "stay": {"type", "name", "check_in", "check_out", "address", "country_code", "booking_reference"},
        "flight": {"type", "flight_number", "departure_airport", "arrival_airport", "departure_time", "arrival_time", "booking_reference"},
    }
    filtered: list[dict] = []
    for item in reservations:
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        if not isinstance(kind, str) or kind not in allowed:
            continue
        filtered.append({key: value for key, value in item.items() if key in allowed[kind]})
    expected = _sanitize_expected({"schema_version": 1, "reservations": filtered})
    _atomic_write(_sample_dir() / str(user_id) / row["id"] / "expected.json", json.dumps(expected, sort_keys=True, indent=2).encode())
    with db_write() as conn:
        conn.execute("UPDATE parser_samples SET expected=?, status=CASE WHEN status='incomplete' THEN 'incomplete' ELSE 'pending' END WHERE id=? AND user_id=?", (json.dumps(expected), row["id"], user_id))
    return True


def _prune(user_id: int | None = None, cleanup_orphans: bool = False) -> None:
    root = _sample_dir()
    if not root.exists():
        return
    cutoff = datetime.now(UTC).isoformat()
    with db_write() as conn:
        expired = conn.execute(
            "SELECT user_id, id FROM parser_samples WHERE expires_at < ?", (cutoff,)
        ).fetchall()
        conn.execute("DELETE FROM parser_samples WHERE expires_at < ?", (cutoff,))
        owners = [user_id] if user_id is not None else [r[0] for r in conn.execute("SELECT DISTINCT user_id FROM parser_samples")]
        for owner in owners:
            rows = conn.execute("SELECT id FROM parser_samples WHERE user_id=? ORDER BY created_at DESC", (owner,)).fetchall()
            kept = 0
            for row in rows:
                folder = root / str(owner) / row["id"]
                if kept < settings.PARSER_SAMPLES_MAX_PER_USER:
                    kept += 1
                    continue
                conn.execute("DELETE FROM parser_samples WHERE id=?", (row["id"],))
                shutil.rmtree(folder, ignore_errors=True)
        # Storage is one operator-wide budget. The per-user count above remains
        # a separate fairness limit; then the oldest remaining artifacts leave
        # until the configured total is respected.
        all_rows = conn.execute("SELECT user_id, id FROM parser_samples ORDER BY created_at DESC").fetchall()
        total = 0
        for row in all_rows:
            folder = root / str(row["user_id"]) / row["id"]
            size = sum(p.stat().st_size for p in folder.rglob("*") if p.is_file()) if folder.exists() else 0
            if total + size <= settings.PARSER_SAMPLES_MAX_STORAGE_MB * 1024 * 1024:
                total += size
                continue
            conn.execute("DELETE FROM parser_samples WHERE id=?", (row["id"],))
            shutil.rmtree(folder, ignore_errors=True)
    for row in expired:
        shutil.rmtree(root / str(row["user_id"]) / row["id"], ignore_errors=True)
    # Only the daily maintenance job removes orphan directories. Capture writes
    # files before the row transaction, so request-time cleanup could race an
    # in-flight capture. Require UUID names and a one-hour grace period too.
    if cleanup_orphans:
        with db_conn() as conn:
            live = {(str(row["user_id"]), row["id"]) for row in conn.execute("SELECT user_id,id FROM parser_samples")}
        grace = datetime.now(UTC).timestamp() - 3600
        for owner_dir in root.iterdir():
            if owner_dir.is_symlink() or not owner_dir.is_dir() or not owner_dir.name.isdigit():
                continue
            for sample_dir in owner_dir.iterdir():
                try:
                    uuid.UUID(sample_dir.name)
                except (ValueError, AttributeError):
                    continue
                if sample_dir.is_symlink() or not sample_dir.is_dir() or (owner_dir.name, sample_dir.name) in live:
                    continue
                if sample_dir.stat().st_mtime < grace:
                    shutil.rmtree(sample_dir, ignore_errors=True)
            if not any(owner_dir.iterdir()):
                owner_dir.rmdir()


def list_samples(user_id: int, status: str | None = None) -> list[dict]:
    _prune(user_id)
    with db_conn() as conn:
        if status:
            rows = conn.execute("SELECT * FROM parser_samples WHERE user_id=? AND status=? ORDER BY created_at DESC", (user_id, status)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM parser_samples WHERE user_id=? ORDER BY created_at DESC", (user_id,)).fetchall()
    return [
        {
            "id": row["id"],
            "source": row["source"],
            "status": row["status"],
            "metadata": json.loads(row["metadata"]),
            "expected": json.loads(row["expected"]) if row["expected"] else None,
            "created_at": row["created_at"],
            "expires_at": row["expires_at"],
        }
        for row in rows
    ]


def prune_samples() -> None:
    """Scheduled retention and orphan-artifact cleanup."""
    _prune(cleanup_orphans=True)


def get_sample(user_id: int, sample_id: str) -> dict | None:
    _prune(user_id)
    with db_conn() as conn:
        row = conn.execute("SELECT * FROM parser_samples WHERE id=? AND user_id=?", (sample_id, user_id)).fetchone()
    if not row:
        return None
    folder = _sample_dir() / str(user_id) / sample_id
    raw = (folder / "confirmation.eml").read_bytes() if (folder / "confirmation.eml").exists() else b""
    message = email.message_from_bytes(raw, policy=email.policy.default)
    chunks = [f"From: {message.get('From', '')}", f"Subject: {message.get('Subject', '')}", ""]
    for part in message.walk():
        if part.get_content_type() not in {"text/plain", "text/html"}:
            continue
        try:
            content = str(part.get_content())
        except Exception:
            content = ""
        if part.get_content_type() == "text/html":
            content = re.sub(r"(?is)<[^>]+>", " ", content)
            content = html.unescape(content)
        chunks.append(content)
    return {
        "id": row["id"],
        "source": row["source"],
        "status": row["status"],
        "metadata": json.loads(row["metadata"]),
        "expected": json.loads(row["expected"]) if row["expected"] else None,
        "created_at": row["created_at"],
        "expires_at": row["expires_at"],
        "preview": "\n\n".join(chunks),
    }


def _edit_sanitized_eml(raw: bytes, redactions: list[str], date_delta: int) -> bytes:
    message = email.message_from_bytes(raw, policy=email.policy.default)

    def edit(text: str) -> str:
        for value in redactions:
            if value and len(value) < 200:
                text = text.replace(value, "[redacted]")
        return _shift_dates(text, date_delta)

    for header in ("Subject", "From"):
        if message.get(header):
            value = edit(str(message.get(header)))
            del message[header]
            message[header] = value
    for part in message.walk():
        if part.get_content_type() not in {"text/plain", "text/html"}:
            continue
        try:
            value = str(part.get_content())
        except Exception:
            continue
        part.set_content(edit(value), subtype="html" if part.get_content_type() == "text/html" else "plain", charset="utf-8")
    return message.as_bytes(policy=email.policy.SMTP)


def _shift_dates(value: Any, days: int) -> Any:
    if isinstance(value, dict):
        return {key: _shift_dates(item, days) for key, item in value.items()}
    if isinstance(value, list):
        return [_shift_dates(item, days) for item in value]
    if not isinstance(value, str) or not days:
        return value

    def replace(match: re.Match) -> str:
        try:
            shifted = datetime.strptime(match.group(0), "%Y-%m-%d").date() + timedelta(days=days)
        except ValueError:
            return match.group(0)
        return shifted.isoformat()

    return re.sub(r"\b\d{4}-\d{2}-\d{2}(?=T|\b)", replace, value)


def _validate_expected(expected: dict) -> dict:
    if expected.get("schema_version") != 1 or not isinstance(expected.get("reservations"), list):
        raise ValueError("Expected results must use schema_version 1 and a reservations list")
    schemas = {
        "stay": {"type", "name", "check_in", "check_out", "address", "country_code", "booking_reference"},
        "flight": {"type", "flight_number", "departure_airport", "arrival_airport", "departure_time", "arrival_time", "booking_reference"},
    }
    for reservation in expected["reservations"]:
        if not isinstance(reservation, dict) or reservation.get("type") not in schemas:
            raise ValueError("Each expected reservation must be a stay or flight object")
        if set(reservation) - schemas[reservation["type"]]:
            raise ValueError("Expected reservation has unsupported fields")
        if any(value is not None and not isinstance(value, str) for value in reservation.values()):
            raise ValueError("Expected reservation values must be strings or null")
    return expected


def update_sample(
    user_id: int,
    sample_id: str,
    expected: dict,
    redactions: list[str] | None = None,
    date_shift_days: int = 0,
) -> bool:
    expected = _validate_expected(expected)
    item = get_sample(user_id, sample_id)
    if not item:
        return False
    if item["status"] == "incomplete" or item["metadata"].get("incomplete"):
        raise ValueError("Samples with removed attachments cannot be approved")
    folder = _sample_dir() / str(user_id) / sample_id
    eml_path = folder / "confirmation.eml"
    previous_shift = int(item["metadata"].get("date_shift_days", 0))
    date_shift_days = max(-3650, min(3650, date_shift_days))
    delta = date_shift_days - previous_shift
    eml = _edit_sanitized_eml(eml_path.read_bytes(), redactions or [], delta)
    metadata = {**item["metadata"], "date_shift_days": date_shift_days}
    expected = _shift_dates(expected, delta)
    _atomic_write(eml_path, eml)
    safe_expected = _sanitize_expected(expected)
    if safe_expected is None:
        raise ValueError("Expected results are required")
    expected = safe_expected
    _atomic_write(folder / "expected.json", json.dumps(expected, sort_keys=True, indent=2).encode())
    _atomic_write(folder / "metadata.json", json.dumps(metadata, sort_keys=True, indent=2).encode())
    with db_write() as conn:
        conn.execute("UPDATE parser_samples SET expected=?, metadata=?, status='approved' WHERE id=? AND user_id=?", (json.dumps(expected), json.dumps(metadata), sample_id, user_id))
    return True


def delete_sample(user_id: int, sample_id: str) -> bool:
    with db_write() as conn:
        cur = conn.execute("DELETE FROM parser_samples WHERE id=? AND user_id=?", (sample_id, user_id))
    if cur.rowcount > 0:
        shutil.rmtree(_sample_dir() / str(user_id) / sample_id, ignore_errors=True)
    return cur.rowcount > 0


def sample_zip(user_id: int, sample_id: str) -> bytes | None:
    item = get_sample(user_id, sample_id)
    if not item or item["status"] != "approved":
        return None
    folder = _sample_dir() / str(user_id) / sample_id
    if not (folder / "expected.json").exists():
        return None
    import io

    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in ("confirmation.eml", "expected.json", "metadata.json"):
            archive.write(folder / name, name)
    return out.getvalue()


def preference(user_id: int) -> bool:
    with db_conn() as conn:
        row = conn.execute("SELECT enabled FROM parser_sample_preferences WHERE user_id=?", (user_id,)).fetchone()
    return bool(row and row["enabled"])

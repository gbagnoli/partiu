"""Marriott reservation confirmation emails, parsed from their own labels."""

import re
from datetime import date as date_type
from email.utils import getaddresses

from .engine import _decoded_text_parts, candidate_senders, candidate_subjects, parse_flight_date
from .schema_org import DEFAULT_CHECK_IN_TIME, DEFAULT_CHECK_OUT_TIME
from .shared import html_to_text, parse_money

__all__ = ["extract_marriott_stays", "is_marriott_sender"]

_CONFIRM_RE = re.compile(
    r"\bReservation Confirmation\s*#\s*(\d{8})\s+for\s+.+?\s*$", re.IGNORECASE
)
_CANCEL_RE = re.compile(r"\b(?:cancel(?:led|lation)?|canceled|voided)\b", re.IGNORECASE)
_SUBJECT_NAME_RE = re.compile(
    r"Reservation Confirmation\s*#\s*\d{8}\s+for\s+(.+?)\s*$", re.IGNORECASE
)
_BODY_CANCEL_RE = re.compile(r"\bthis reservation (?:has been|was) (?:cancelled|canceled)\b", re.I)
_DATE_RE = re.compile(r"(?:[A-Za-z]{3,9},?\s+)?[A-Za-z]{3,9}\.?\s+\d{1,2},?\s+\d{4}", re.I)
_CLOCK_RE = re.compile(r"\b(\d{1,2}):(\d{2})\s*(AM|PM)\b", re.I)
_CHECK_LABEL_RE = re.compile(r"\bCheck\s*[-–—]?\s*(In|Out)\b\s*:?\s*(.*)$", re.I)
_PHONE_RE = re.compile(r"^\+?[\d\s().-]{7,}$")
_GUEST_RE = re.compile(r"\b(\d+)\s+Adults?\b", re.I)


def is_marriott_sender(sender: str) -> bool:
    return any(address.rsplit("@", 1)[-1].casefold() == "res-marriott.com"
               for _, address in getaddresses([sender or ""]) if "@" in address)


def _lines(text: str) -> list[str]:
    lines = []
    for raw in (text or "").splitlines():
        line = raw.replace("\u00a0", " ").replace("\u2011", "-").replace("\u2010", "-").strip()
        line = re.sub(r"^(?:>\s*)+", "", line).strip()
        line = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", line)
        line = re.sub(r"^\[Address\]\s*", "", line, flags=re.I)
        if line:
            lines.append(line)
    return lines


def _date_time(lines: list[str], label: str, default: str) -> str | None:
    wanted = label.split("-")[-1].casefold()
    i = -1
    first = None
    for index, line in enumerate(lines):
        candidate = _CHECK_LABEL_RE.match(line)
        if candidate and candidate[1].casefold() == wanted:
            i, first = index, candidate
            break
    if first is None:
        return None
    # Keep each label's values in its own section. Marriott puts the date and
    # clock on separate lines in some messages and inline in others.
    section = [first[2]] if first[2] else []
    for line in lines[i + 1 : i + 4]:
        if _CHECK_LABEL_RE.match(line):
            break
        section.append(line)
    window = " ".join(section)
    match = _DATE_RE.search(window)
    if not match:
        return None
    day: date_type | None = parse_flight_date(match.group())
    if day is None:
        return None
    clock = _CLOCK_RE.search(window, match.end())
    hhmm = default
    if clock:
        hour, minute, meridiem = int(clock[1]), int(clock[2]), clock[3].upper()
        if 1 <= hour <= 12 and minute < 60:
            hour = hour % 12 + (12 if meridiem == "PM" else 0)
            hhmm = f"{hour:02d}:{minute:02d}"
    return f"{day.isoformat()}T{hhmm}"


def _property_details(lines: list[str]) -> tuple[str | None, str | None, str | None]:
    # The first block after Marriott's template marker carries the property
    # identity. A repeated block appears later in some mail renderings.
    for i, line in enumerate(lines):
        if not line.startswith("ReplyCode:"):
            continue
        values = lines[i + 1 : i + 4]
        if len(values) == 3:
            name, address, phone = values
            return name, address, phone if _PHONE_RE.fullmatch(phone) else None
    # Text/plain variants may omit the ReplyCode marker. Marriott starts these
    # with the same three-line property block before the greeting.
    if len(lines) >= 3 and _PHONE_RE.fullmatch(lines[2]):
        return lines[0], lines[1], lines[2]
    return None, None, None


def _value_after_label(lines: list[str], label: str, count: int = 2) -> str:
    rx = re.compile(r"^" + re.escape(label) + r"\s*:?\s*(.*)$", re.I)
    for i, line in enumerate(lines):
        match = rx.match(line)
        if match:
            return " ".join([match.group(1), *lines[i + 1 : i + 1 + count]]).strip()
    return ""


def _price(lines: list[str]) -> tuple[float, str] | None:
    for i, line in enumerate(lines):
        if line.casefold().rstrip(":") == "total for stay":
            # Only the value directly under this label is the final total.
            return parse_money(lines[i + 1]) if i + 1 < len(lines) else None
    return None


def extract_marriott_stays(email_msg) -> list[dict]:
    """Return the stay in a Marriott reservation confirmation, if recognized."""
    if not any(is_marriott_sender(s) for s in candidate_senders(email_msg)):
        return []
    subjects = candidate_subjects(email_msg)
    if any(_CANCEL_RE.search(subject) for subject in subjects):
        return []
    confirmation = next((_CONFIRM_RE.search(s) for s in subjects if _CONFIRM_RE.search(s)), None)
    if not confirmation:
        return []
    texts = []
    html_body = getattr(email_msg, "html_body", None)
    if html_body:
        texts.append(html_to_text(html_body))
    if getattr(email_msg, "body", None):
        texts.append(email_msg.body)
    raw = getattr(email_msg, "raw_eml", None)
    if isinstance(raw, bytes):
        texts.extend(_decoded_text_parts(raw))
    texts = list(dict.fromkeys(t for t in texts if t))
    if any(_BODY_CANCEL_RE.search(text) for text in texts):
        return []
    # Prefer the first complete rendering, so a placeholder HTML alternative
    # cannot mask complete plain text and two alternatives cannot duplicate it.
    complete = None
    for text in texts:
        candidate_lines = _lines(text)
        candidate_in = _date_time(candidate_lines, "Check-In", DEFAULT_CHECK_IN_TIME)
        candidate_out = _date_time(candidate_lines, "Check-Out", DEFAULT_CHECK_OUT_TIME)
        if candidate_in and candidate_out:
            complete = (candidate_lines, candidate_in, candidate_out)
            break
    lines, check_in, check_out = complete if complete else ([], None, None)
    name, address, phone = _property_details(lines)
    if not name:
        match = next((_SUBJECT_NAME_RE.search(s) for s in subjects if _SUBJECT_NAME_RE.search(s)), None)
        name = match.group(1).strip() if match else None
    if not (name and check_in and check_out) or check_out <= check_in:
        return []

    room_type = None
    # The label can be rendered with the number on the same line.
    for i, line in enumerate(lines):
        match = re.match(r"Confirmation Number:\s*(\d{8})\s*$", line, re.I)
        if match:
            if i + 1 < len(lines) and lines[i + 1].casefold() not in {"guests per room:", "total cash rate"}:
                room_type = lines[i + 1]
            break
    if not room_type:
        # In the HTML text layout the reference is directly under its label.
        for i, line in enumerate(lines):
            if line.casefold() == "confirmation number:" and i + 2 < len(lines):
                if re.fullmatch(r"\d{8}", lines[i + 1]):
                    room_type = lines[i + 2]
                    break
    guests_text = _value_after_label(lines, "Guests per room:", 3)
    guest_match = _GUEST_RE.search(guests_text)
    return [{
        "name": name,
        "address": address,
        "city": None,
        "country_code": None,
        "check_in_datetime": check_in,
        "check_out_datetime": check_out,
        "booking_reference": confirmation.group(1),
        "contact": phone,
        "room_type": room_type,
        "guests": int(guest_match.group(1)) if guest_match else None,
        "price": _price(lines),
    }]

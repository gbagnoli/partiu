"""Read confirmed TableCheck restaurant reservations from their email template."""

import re
from email.utils import getaddresses

from .engine import candidate_senders, candidate_subjects, parse_flight_date
from .shared import html_to_text

_SUBJECT_RE = re.compile(r"^reservation booked at\s+(.+?)\s*$", re.IGNORECASE)
_FULL_DATE_RE = re.compile(
    r"^\s*(?:(?:\w+,\s*)?\d{1,2}\s+[\w.]+\s+\d{4}|"
    r"[\w.]+\s+\d{1,2},?\s+\d{4})(?:\s*\([^)]*\))?\s*$"
)
_TIME_RE = re.compile(r"^\s*(\d{1,2}):(\d{2})\s*(AM|PM)\s*$", re.IGNORECASE)


def extract_tablecheck_bookings(email_msg) -> list[dict]:
    """Return a confirmed restaurant booking in the planner-item shape."""
    sender_addresses = {
        address.casefold()
        for sender in candidate_senders(email_msg)
        for _name, address in getaddresses([sender])
    }
    if "no-reply@tablecheck.com" not in sender_addresses:
        return []

    subjects = candidate_subjects(email_msg)
    title = next((match.group(1).strip() for subject in subjects if (match := _SUBJECT_RE.match(subject.strip()))), None)
    if not title:
        return []

    text = getattr(email_msg, "body", "") or ""
    html = getattr(email_msg, "html_body", None)
    if html and "reservation accepted" not in text.casefold() and "reservation accepted" in html.casefold():
        text = html_to_text(html)
    lowered = text.casefold()
    cancellation_notice = any(
        re.search(r"\breservation\s+(?:cancelled|canceled)\b", subject, re.IGNORECASE)
        for subject in subjects
    ) or bool(
        re.search(
            r"^\s*(?:your\s+)?(?:reservation|booking)\s+(?:(?:has been|was)\s+)?(?:cancelled|canceled)\b",
            text,
            re.IGNORECASE | re.MULTILINE,
        )
    )
    if cancellation_notice:
        return []
    if "reservation accepted" not in lowered or "successfully booked your reservation" not in lowered:
        return []

    lines = [line.strip() for line in text.splitlines() if line.strip()]
    confirmation_index = next(
        (index for index, line in enumerate(lines) if line.casefold() == "reservation accepted"),
        None,
    )
    if confirmation_index is None:
        return []
    lines = lines[confirmation_index:]
    date_lines = [line for line in lines if _FULL_DATE_RE.fullmatch(line)]
    if len(date_lines) != 1:
        return []
    date_line = date_lines[0]
    parsed_date = parse_flight_date(date_line)
    if parsed_date is None:
        return []

    date_index = lines.index(date_line)
    clock_lines = [line for line in lines[date_index + 1 : date_index + 4] if _TIME_RE.fullmatch(line)]
    if len(clock_lines) != 1:
        return []
    clock_line = clock_lines[0]
    clock = _TIME_RE.fullmatch(clock_line)
    assert clock is not None
    hour, minute, meridiem = int(clock.group(1)), int(clock.group(2)), clock.group(3).upper()
    if not 1 <= hour <= 12 or minute > 59:
        return []
    hour = hour % 12 + (12 if meridiem == "PM" else 0)
    time = f"{hour:02d}:{minute:02d}"

    return [{
        "title": title,
        "date": parsed_date.isoformat(),
        "time": time,
        "place_name": title,
        "lat": None,
        "lon": None,
        "notes": None,
    }]

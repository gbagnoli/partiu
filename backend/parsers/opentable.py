"""Read confirmed OpenTable restaurant reservations from confirmation emails."""

import re
from email.utils import getaddresses

from .engine import candidate_senders, candidate_subjects, parse_flight_date
from .shared import html_to_text

OPENTABLE_SENDER_PATTERN = r"@opentable\.com(?:>|$)"

_SUBJECT_RE = re.compile(r"^your reservation confirmation for\s+(.+?)\s*$", re.IGNORECASE)
_CONFIRMATION_RE = re.compile(r"^reservation confirmed\s*$", re.IGNORECASE)
_TABLE_RE = re.compile(
    r"^table for\s+(\d{1,2})\s+on\s+(.+?)\s+at\s+(\d{1,2}:\d{2})\s*(am|pm)\s*$",
    re.IGNORECASE,
)
_YEAR_RE = re.compile(r"\b(?:19|20)\d{2}\b")
_CANCEL_SUBJECT_RE = re.compile(r"\breservation\s+(?:cancelled|canceled)\b", re.IGNORECASE)
_CANCEL_NOTICE_RE = re.compile(
    r"^\s*(?:your\s+)?reservation\s+(?:(?:has been|was)\s+)?(?:cancelled|canceled)\b",
    re.IGNORECASE | re.MULTILINE,
)


def extract_opentable_bookings(email_msg) -> list[dict]:
    """Return confirmed OpenTable bookings in the planner-item shape."""
    sender_addresses = {
        address.casefold()
        for sender in candidate_senders(email_msg)
        for _name, address in getaddresses([sender])
    }
    if not any(address.endswith("@opentable.com") for address in sender_addresses):
        return []

    subjects = candidate_subjects(email_msg)
    title = next(
        (match.group(1).strip() for subject in subjects
         if (match := _SUBJECT_RE.fullmatch(subject.strip()))),
        None,
    )
    if not title:
        return []

    text = getattr(email_msg, "body", "") or ""
    html = getattr(email_msg, "html_body", None)
    if html:
        text = html_to_text(html)
    if any(_CANCEL_SUBJECT_RE.search(subject) for subject in subjects) or _CANCEL_NOTICE_RE.search(text):
        return []
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    confirmations = [i for i, line in enumerate(lines) if _CONFIRMATION_RE.fullmatch(line)]
    if len(confirmations) != 1:
        return []
    evidence = lines[confirmations[0] + 1 :]
    table_lines = [line for line in evidence if _TABLE_RE.fullmatch(line)]
    if len(table_lines) != 1:
        return []
    table_index = evidence.index(table_lines[0])
    if not any(line.casefold() == title.casefold() for line in evidence[:table_index]):
        return []
    match = _TABLE_RE.fullmatch(table_lines[0])
    assert match is not None
    party_size, date_text, clock_text, meridiem = match.groups()
    if int(party_size) < 1 or not _YEAR_RE.search(date_text):
        return []
    parsed_date = parse_flight_date(date_text)
    if parsed_date is None:
        return []

    clock = re.fullmatch(r"(\d{1,2}):(\d{2})", clock_text)
    assert clock is not None
    hour, minute = int(clock.group(1)), int(clock.group(2))
    if not 1 <= hour <= 12 or minute > 59:
        return []
    hour = hour % 12 + (12 if meridiem.casefold() == "pm" else 0)
    return [{
        "title": title,
        "date": parsed_date.isoformat(),
        "time": f"{hour:02d}:{minute:02d}",
        "place_name": title,
        "lat": None,
        "lon": None,
        "notes": f"Party of {party_size}",
    }]

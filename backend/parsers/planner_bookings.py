"""Native readers for planner bookings whose mail KDE does not read reliably."""

from .opentable import extract_opentable_bookings
from .tablecheck import extract_tablecheck_bookings
from .ticketweb import extract_ticketweb_bookings


def extract_native_planner_bookings(email_msg) -> tuple[str | None, list[dict]]:
    """Return the first provider-recognized booking result, without double parsing.

    Readers return a booking only for a confirmed native template. Empty
    results let KDE's broader provider support have a chance to read the mail.
    """
    for provider, extractor in (
        ("tablecheck", extract_tablecheck_bookings),
        ("opentable", extract_opentable_bookings),
        ("ticketweb", extract_ticketweb_bookings),
    ):
        bookings = extractor(email_msg)
        if bookings:
            return provider, bookings
    return None, []

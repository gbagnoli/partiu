"""Private, opt-in archive of sanitised parser examples."""

from .service import (
    attach_expected,
    capture_reviewed_booking,
    capture_submitted_eml,
    capture_unsupported_booking,
)

__all__ = [
    "attach_expected",
    "capture_reviewed_booking",
    "capture_submitted_eml",
    "capture_unsupported_booking",
]

"""Whitelisted query-string sanitization helpers for safe return navigation."""

from datetime import date
import re

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DMY_DATE_RE = re.compile(r"^([0-9]{2})/([0-9]{2})/([0-9]{4})$")
_ASCII_ISO_DATE_RE = re.compile(r"^([0-9]{4})-([0-9]{2})-([0-9]{2})$")
_MAX_PAGE_DIGITS = 9


def append_query(url: str, query_string: str) -> str:
    """Append a pre-encoded ``query_string`` to ``url`` when non-empty."""
    return f"{url}?{query_string}" if query_string else url


def clean_positive_int(raw_value, *, max_digits: int = _MAX_PAGE_DIGITS) -> str:
    """Return a positive ASCII integer (> 0) as string, or ``""`` when absent/invalid."""
    if not isinstance(raw_value, str):
        return ""
    value = raw_value.strip()
    if not value.isascii() or not value.isdigit() or len(value) > max_digits:
        return ""
    num = int(value)
    return str(num) if num > 0 else ""


def clean_positive_page(raw_page) -> str:
    """Return a positive page number (> 1) as string, or ``""`` when absent/invalid."""
    value = clean_positive_int(raw_page, max_digits=_MAX_PAGE_DIGITS)
    return value if value and int(value) > 1 else ""


def clean_search_text(raw_value, *, max_length: int) -> str:
    """Normalize whitespace and drop empty, NUL-containing, or overlong values."""
    if not isinstance(raw_value, str) or "\x00" in raw_value:
        return ""
    cleaned = " ".join(raw_value.split())
    if not cleaned or len(cleaned) > max_length:
        return ""
    return cleaned


def clean_choice(raw_value, allowed_values) -> str:
    """Return ``raw_value`` when it matches ``allowed_values``, otherwise ``""``."""
    if isinstance(raw_value, str) and raw_value in allowed_values:
        return raw_value
    return ""


def clean_iso_date(raw_value) -> date | None:
    """Parse a strict ``YYYY-MM-DD`` date string, or return ``None`` if invalid."""
    if not isinstance(raw_value, str):
        return None
    value = raw_value.strip()
    if not _ISO_DATE_RE.match(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def clean_date(raw_value) -> date | None:
    """Parse a strict ``dd/mm/yyyy`` or ``YYYY-MM-DD`` date string, or ``None``."""
    if not isinstance(raw_value, str):
        return None
    value = raw_value.strip()
    dmy_match = _DMY_DATE_RE.fullmatch(value)
    if dmy_match:
        day, month, year = (
            int(dmy_match.group(1)),
            int(dmy_match.group(2)),
            int(dmy_match.group(3)),
        )
        try:
            return date(year, month, day)
        except ValueError:
            return None
    iso_match = _ASCII_ISO_DATE_RE.fullmatch(value)
    if iso_match:
        year, month, day = (
            int(iso_match.group(1)),
            int(iso_match.group(2)),
            int(iso_match.group(3)),
        )
        try:
            return date(year, month, day)
        except ValueError:
            return None
    return None

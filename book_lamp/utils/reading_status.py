"""Which Reading currently represents a Book.

A Book accumulates Readings as it is started, abandoned and restarted.
Exactly one record at a time represents the Book. This module owns the rule that
decides which, so every caller reaches the same answer whatever order the
storage adapter happened to return its records in.
"""

import logging
from typing import Any, Dict, Iterable, List, Mapping, Optional

logger = logging.getLogger("book_lamp")

#: The statuses that give a Book a Reading Status. A Book whose current record
#: sits outside this set (a Reading List entry, say) is not in the Reading Log.
READING_STATUSES = ("In Progress", "Completed", "Abandoned")


def _as_identifier(value: Any) -> Optional[int]:
    """Normalise an identifier to a positive int, or None when unusable."""
    try:
        identifier = int(value)
    except (TypeError, ValueError):
        return None
    return identifier if identifier > 0 else None


def _order_key(record: Mapping[str, Any], reading_id: int) -> tuple[str, int]:
    """Order records by when they started, then by the order they were added."""
    return (str(record.get("start_date") or ""), reading_id)


def latest_reading_by_book(
    records: Iterable[Mapping[str, Any]],
) -> Dict[int, Dict[str, Any]]:
    """Map each Book id to the Reading that currently represents it.

    The current record is the one that started latest; when two started on the
    same date, the one added last wins. The answer deliberately does not depend
    on the order ``records`` arrives in, so the adapters agree with each other
    even though one returns records newest-first and the other in insertion
    order.

    Records whose ``book_id`` or ``id`` is not a usable identifier are skipped,
    since they cannot be attributed or ordered.

    Returns:
        A dict keyed by Book id, holding the raw Reading dicts.
    """
    latest: Dict[int, Dict[str, Any]] = {}
    latest_keys: Dict[int, tuple[str, int]] = {}

    for record in records:
        book_id = _as_identifier(record.get("book_id"))
        reading_id = _as_identifier(record.get("id"))
        if book_id is None or reading_id is None:
            logger.debug(
                "Skipping Reading with unusable identifiers: book_id=%r, id=%r",
                record.get("book_id"),
                record.get("id"),
            )
            continue

        key = _order_key(record, reading_id)
        incumbent = latest_keys.get(book_id)
        if incumbent is None or key > incumbent:
            latest[book_id] = dict(record)
            latest_keys[book_id] = key

    return latest


#: The fields of a Current Reading a Book card reads. The rest of the record —
#: notes, when it was added — belongs to the Reading History, not to every Book.
CURRENT_READING_FIELDS = ("id", "status", "start_date", "end_date", "rating")


def with_current_reading(
    books: Iterable[Mapping[str, Any]],
    records: Iterable[Mapping[str, Any]],
) -> List[Dict[str, Any]]:
    """Books carrying the Reading that currently represents each, and how many.

    A surface that says how each Book is going — My Books, or a search result —
    would otherwise have to fetch the whole Reading History and repeat the rule
    above to answer it. ``current_reading`` is that Reading's own fields, so a
    card can name its outcome and measure it; ``reading_count`` counts every
    Reading the Book has gathered, so a card can say a Book holds more than one
    attempt.

    Books without a Reading are kept, carrying ``None``: which Books belong on a
    surface is the caller's decision, not this fold's.

    Returns:
        New book dicts, in the order they were given.
    """
    latest = latest_reading_by_book(records)
    counts: Dict[int, int] = {}
    for record in records:
        book_id = _as_identifier(record.get("book_id"))
        if book_id is not None:
            counts[book_id] = counts.get(book_id, 0) + 1

    books_with_readings: List[Dict[str, Any]] = []
    for book in books:
        book_id = _as_identifier(book.get("id"))
        current = latest.get(book_id) if book_id is not None else None
        books_with_readings.append(
            {
                **book,
                "current_reading": (
                    {field: current.get(field) for field in CURRENT_READING_FIELDS} if current else None
                ),
                "reading_count": counts.get(book_id, 0) if book_id is not None else 0,
            }
        )

    return books_with_readings


def with_reading_status(
    books: Iterable[Mapping[str, Any]],
    records: Iterable[Mapping[str, Any]],
) -> List[Dict[str, Any]]:
    """Books that have a Reading Status, each carrying ``latest_status``.

    Books with no Reading, and books whose current record sits outside
    :data:`READING_STATUSES`, are omitted.

    The given books are left untouched: each result is a copy carrying one extra
    key, so this is safe to call on a storage adapter's own data. Results keep
    the order the books were given in.

    Returns:
        New book dicts.
    """
    latest = latest_reading_by_book(records)
    books_with_status: List[Dict[str, Any]] = []

    for book in books:
        book_id = _as_identifier(book.get("id"))
        if book_id is None:
            continue

        record = latest.get(book_id)
        if record is None:
            continue

        status = record.get("status")
        if status not in READING_STATUSES:
            continue

        books_with_status.append({**book, "latest_status": status})

    return books_with_status

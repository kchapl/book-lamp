"""The rules a Reading must satisfy when it is written.

A Reading has two ends: the date it started and the date it ended. A status that
says the Reading has stopped — Completed or Abandoned — therefore cannot be
written without an end date. This module owns that rule, so the API, the
importers and the MCP tools all reach the same answer.

A rating, by contrast, is a verdict on a finished Reading: only a Completed
Reading may carry one. That rule lives here too, for the same reason.

The Readings of a Book also form one chronology: no two may overlap, and an
open Reading is always the last one. That rule lives here as well, so the API,
the importers, the MCP tools and both storage adapters reach the same answer.
"""

from typing import Any, Dict, Iterable, List, Mapping, Optional

from book_lamp.utils.reading_status import READING_STATUSES

#: The status of a Reading the reader has started but not finished.
IN_PROGRESS_STATUS = "In Progress"

#: Statuses that end a Reading. A Reading in one of these has stopped.
ENDING_STATUSES = ("Completed", "Abandoned")


def iso_date_string(value: Any) -> Any:
    """A date or datetime as an ISO string; anything else is left alone."""
    return value.isoformat() if hasattr(value, "isoformat") else value


class ReadingEndsWithoutADate(ValueError):
    """Raised when a Reading is given an ending status but no end date."""


def end_date_problem(status: str, end_date: Optional[str]) -> Optional[str]:
    """Return why this status may not be written with this end date.

    Returns:
        A sentence naming the problem, or ``None`` when the pair is writable.
    """
    if status in ENDING_STATUSES and not end_date:
        return f"an end date is required when a Reading is {status}"
    if status == IN_PROGRESS_STATUS and end_date:
        return "an In Progress Reading cannot have an end date"
    return None


def require_end_date(status: str, end_date: Optional[str]) -> None:
    """Raise :class:`ReadingEndsWithoutADate` when the pair breaks the rule."""
    problem = end_date_problem(status, end_date)
    if problem:
        raise ReadingEndsWithoutADate(problem)


#: A Reading may not overlap the Book's other Readings, or start after an open one.
class ReadingOverlapsAnother(ValueError):
    """Raised when a Reading would overlap another Reading of the same Book."""


def _day(value: Any) -> Optional[str]:
    """A Reading date as the day it names, or ``None`` when it has none."""
    return str(iso_date_string(value)) if value else None


def _other_reading(reading: Mapping[str, Any]) -> Optional[str]:
    """Describe the Reading a proposed one would overlap."""
    start = _day(reading.get("start_date"))
    if not start:
        return None
    if reading.get("status") == IN_PROGRESS_STATUS:
        return f"the Reading that started {start} is still open"
    return f"the Reading that started {start} ended {_day(reading.get('end_date'))}"


def chronology_problem(
    readings: Iterable[Mapping[str, Any]],
    status: str,
    start_date: Any,
    end_date: Any,
    reading_id: Optional[int] = None,
) -> Optional[str]:
    """Return why this Reading may not join the Book's chronology, or ``None``.

    A Reading occupies every day from its start through its end, both included.
    An open Reading (``In Progress``) has no last day, so it occupies its start
    and every day after it. Two Readings of one Book may not share a day: an
    ended Reading must end strictly before the next one starts, and nothing may
    start on or after an open Reading's start.

    Only the three Reading Statuses take part. A row with any other status is
    legacy or imported text, not an attempt at the Book, so it neither blocks a
    Reading nor is blocked by one.

    Args:
        readings: The Book's existing Readings, as the adapter holds them.
        status: The status the proposed Reading would have.
        start_date: The day the proposed Reading starts.
        end_date: The day it ends, if it has one.
        reading_id: The Reading being edited, which is not compared with itself.

    Returns:
        A sentence naming the conflict and what to do, or ``None``.
    """
    if status not in READING_STATUSES:
        return None

    start = _day(start_date)
    if not start:
        return None

    # An open Reading has no last day, and its status is what makes it open; a
    # legacy end date beside 'In Progress' does not close it.
    if status == IN_PROGRESS_STATUS:
        end = None
    else:
        end = _day(end_date)

    for reading in readings:
        if reading_id is not None and reading.get("id") == reading_id:
            continue
        if reading.get("status") not in READING_STATUSES:
            continue

        other_start = _day(reading.get("start_date"))
        if not other_start:
            continue

        if reading.get("status") == IN_PROGRESS_STATUS:
            other_end = None
        else:
            other_end = _day(reading.get("end_date"))

        # Whole days, inclusive: touching at one end is still sharing a day.
        starts_after_other_end = other_end is not None and start > other_end
        ends_before_other_start = end is not None and end < other_start
        if starts_after_other_end or ends_before_other_start:
            continue

        description = _other_reading(reading)
        if description:
            return (
                f"a Reading cannot overlap another: {description}. "
                "End that Reading, edit it, or choose dates that do not overlap"
            )

    return None


#: The only Reading Status that may carry a rating.
RATED_STATUS = "Completed"


class RatingBeforeCompleted(ValueError):
    """Raised when a Reading that has not been Completed is given a rating."""


def rating_problem(status: str, rating: int) -> Optional[str]:
    """Return why this status may not carry this rating, or ``None``.

    A rating is the reader's verdict on a Reading, so it belongs to one that
    reached Completed. Abandoned ends a Reading but is not a verdict on it, and
    an open Reading has nothing to rate yet.
    """
    if status != RATED_STATUS and int(rating or 0):
        return f"a rating is only allowed once a Reading is {RATED_STATUS}"
    return None


def require_rating(status: str, rating: int) -> None:
    """Raise :class:`RatingBeforeCompleted` when the pair breaks the rule."""
    problem = rating_problem(status, rating)
    if problem:
        raise RatingBeforeCompleted(problem)


#: The orders the Reading Log offers, as the page's `sort` parameter names them.
LOG_SORTS = ("date_desc", "date_asc", "rating_desc", "title")


def filter_reading_log(
    readings: Iterable[Mapping[str, Any]],
    status: Optional[str] = None,
    min_rating: Optional[int] = None,
    year: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """The Reading Log narrowed by the reader's filters.

    The parameters mirror the query string the Reading Log page sends, so the
    page and the MCP tools answer the same question the same way.

    Args:
        readings: Readings as the storage adapters hand them over.
        status: Keep only this Reading Status.
        min_rating: Keep only Readings rated at least this.
        year: Keep Readings that ended in this year, or — when a Reading has no
            end date — those that started in it.

    Returns:
        New dicts, in the order they were given.
    """
    kept: List[Dict[str, Any]] = []
    for reading in readings:
        if status and reading.get("status") != status:
            continue

        if min_rating is not None and int(reading.get("rating") or 0) < min_rating:
            continue

        if year:
            end_date = str(reading.get("end_date") or "")
            start_date = str(reading.get("start_date") or "")
            in_year = (end_date[:4] == year) if end_date else (start_date[:4] == year)
            if not in_year:
                continue

        kept.append(dict(reading))

    return kept


def sort_reading_log(
    readings: Iterable[Mapping[str, Any]],
    sort_by: str = "date_desc",
) -> List[Dict[str, Any]]:
    """Order the Reading Log, keyed the way the page's `sort` parameter is.

    An unknown order is left alone rather than raising: the page falls back to
    its default when the parameter is unrecognised.
    """
    ordered = [dict(reading) for reading in readings]

    if sort_by == "date_desc":
        ordered.sort(key=lambda r: str(r.get("end_date") or r.get("start_date") or ""), reverse=True)
    elif sort_by == "date_asc":
        ordered.sort(key=lambda r: str(r.get("end_date") or r.get("start_date") or ""))
    elif sort_by == "rating_desc":
        ordered.sort(key=lambda r: int(r.get("rating") or 0), reverse=True)
    elif sort_by == "title":
        ordered.sort(key=lambda r: str(r.get("book_title") or "").lower())

    return ordered

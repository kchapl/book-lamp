"""Tests for the rule that an ended Reading says when it ended.

The rule is pure, so these are table-driven tests over the pair that decides it.
``tests/test_api_routes.py`` covers the routes turning it into a 400,
``tests/test_libib_import.py`` covers the importer satisfying it, and the last
test here covers the storage seam enforcing it for every writer.
"""

import pytest

from book_lamp.services.mock_storage import MockStorage
from book_lamp.utils.readings import (
    ENDING_STATUSES,
    ReadingEndDateProblem,
    ReadingOverlapsAnother,
    chronology_problem,
    end_date_problem,
    is_open_reading,
    require_end_date,
)


@pytest.mark.parametrize("status", ENDING_STATUSES)
def test_an_ended_reading_must_say_when_it_ended(status: str) -> None:
    assert end_date_problem(status, None) is not None

    with pytest.raises(ReadingEndDateProblem):
        require_end_date(status, None)


@pytest.mark.parametrize("status", ["In Progress", "Not begun", "", "Plan to Read"])
def test_an_open_reading_needs_no_end_date(status: str) -> None:
    assert end_date_problem(status, None) is None

    require_end_date(status, None)


@pytest.mark.parametrize("status", ENDING_STATUSES)
def test_an_ended_reading_with_a_date_is_writable(status: str) -> None:
    assert end_date_problem(status, "2026-10-12") is None


def test_the_message_names_the_status_that_ended() -> None:
    message = end_date_problem("Abandoned", None)

    assert message is not None
    assert "Abandoned" in message


def _row(
    reading_id: int,
    start: str,
    end: str | None = None,
    status: str = "Completed",
) -> dict[str, object]:
    return {"id": reading_id, "status": status, "start_date": start, "end_date": end}


def test_a_reading_may_follow_an_ended_one() -> None:
    readings = [_row(1, "2026-01-01", "2026-01-05")]

    assert chronology_problem(readings, "In Progress", "2026-01-06", None) is None


def test_a_reading_may_not_start_the_day_another_ended() -> None:
    """Days are inclusive, so ending and starting on one date is overlapping."""
    readings = [_row(1, "2026-01-01", "2026-01-05")]

    problem = chronology_problem(readings, "In Progress", "2026-01-05", None)

    assert problem is not None
    assert "2026-01-01" in problem
    assert "2026-01-05" in problem


def test_a_reading_may_not_overlap_an_open_one() -> None:
    readings = [_row(1, "2026-02-01", None, "In Progress")]

    assert chronology_problem(readings, "Completed", "2026-01-01", "2026-02-01") is not None
    assert chronology_problem(readings, "Completed", "2026-02-02", "2026-02-10") is not None


def test_an_ended_reading_may_sit_before_an_open_one() -> None:
    readings = [_row(1, "2026-02-01", None, "In Progress")]

    assert chronology_problem(readings, "Completed", "2026-01-01", "2026-01-31") is None


def test_nothing_may_be_added_after_an_open_reading() -> None:
    readings = [_row(1, "2026-02-01", None, "In Progress")]

    problem = chronology_problem(readings, "In Progress", "2026-02-02", None)

    assert problem is not None
    assert "still open" in problem


def test_a_second_open_reading_is_refused_even_when_it_starts_first() -> None:
    readings = [_row(1, "2026-02-01", None, "In Progress")]

    assert chronology_problem(readings, "In Progress", "2026-01-31", None) is not None


def test_two_ended_readings_may_not_overlap() -> None:
    readings = [_row(1, "2026-01-01", "2026-01-10")]

    assert chronology_problem(readings, "Completed", "2026-01-05", "2026-01-15") is not None
    assert chronology_problem(readings, "Abandoned", "2026-01-01", "2026-01-10") is not None


def test_two_ended_readings_may_follow_one_another() -> None:
    readings = [_row(1, "2026-01-01", "2026-01-10")]

    assert chronology_problem(readings, "Completed", "2026-01-11", "2026-01-20") is None


def test_the_reading_being_edited_is_not_compared_with_itself() -> None:
    readings = [_row(5, "2026-02-01", None, "In Progress")]

    assert chronology_problem(readings, "Completed", "2026-02-01", "2026-02-10", reading_id=5) is None


def test_an_edit_that_overlaps_another_reading_is_refused() -> None:
    readings = [_row(5, "2026-01-01", "2026-01-10"), _row(6, "2026-01-11", "2026-01-20")]

    assert chronology_problem(readings, "Completed", "2026-01-05", "2026-01-15", reading_id=6) is not None


def test_a_legacy_ended_reading_without_an_end_date_occupies_only_its_start() -> None:
    """Rows from before the end-date rule must not block the Book for ever."""
    readings = [_row(1, "2026-01-01", None)]

    problem = chronology_problem(readings, "In Progress", "2026-01-01", None)
    assert problem is not None
    assert "no recorded end date" in problem
    assert chronology_problem(readings, "In Progress", "2026-01-02", None) is None


def test_a_legacy_in_progress_row_with_an_end_date_is_closed_on_it() -> None:
    """The index and the chronology use the one definition of open."""
    legacy = _row(1, "2026-01-01", "2026-01-05", "In Progress")

    assert not is_open_reading(legacy)
    assert chronology_problem([legacy], "In Progress", "2026-01-05", None) is not None
    assert chronology_problem([legacy], "In Progress", "2026-01-06", None) is None


def test_a_row_without_a_reading_status_is_outside_the_chronology() -> None:
    readings = [_row(1, "2026-01-01", None, "Plan to read")]

    assert chronology_problem(readings, "In Progress", "2026-01-01", None) is None
    assert chronology_problem(readings, "Plan to read", "2026-01-01", None) is None


def test_an_in_progress_reading_may_not_carry_an_end_date() -> None:
    problem = end_date_problem("In Progress", "2026-01-01")

    assert problem is not None
    assert "In Progress" in problem
    with pytest.raises(ReadingEndDateProblem):
        require_end_date("In Progress", "2026-01-01")


def test_the_storage_seam_refuses_a_second_open_reading() -> None:
    storage = MockStorage()
    storage.set_authorised(True)
    book = storage.add_book(isbn13="9780000000002", title="A Book", authors=["An Author"])
    storage.add_reading(book["id"], "In Progress", "2026-01-01")

    with pytest.raises(ReadingOverlapsAnother):
        storage.add_reading(book["id"], "In Progress", "2026-01-02")

    assert len(storage.get_readings(book_id=book["id"])) == 1


def test_the_storage_seam_refuses_an_overlapping_reading() -> None:
    storage = MockStorage()
    storage.set_authorised(True)
    book = storage.add_book(isbn13="9780000000002", title="A Book", authors=["An Author"])
    storage.add_reading(book["id"], "Completed", "2026-01-01", "2026-01-10")

    with pytest.raises(ReadingOverlapsAnother):
        storage.add_reading(book["id"], "Abandoned", "2026-01-05", "2026-01-15")

    assert len(storage.get_readings(book_id=book["id"])) == 1


def test_a_refused_start_leaves_the_reading_list_untouched() -> None:
    storage = MockStorage()
    storage.set_authorised(True)
    book = storage.add_book(isbn13="9780000000002", title="A Book", authors=["An Author"])
    other = storage.add_book(isbn13="9780000000003", title="Other Book", authors=["An Author"])
    storage.add_reading(book["id"], "In Progress", "2026-01-01")
    storage.add_to_reading_list(other["id"])

    with pytest.raises(ReadingOverlapsAnother):
        storage.start_reading(book["id"])

    assert [item["book_id"] for item in storage.get_reading_list()] == [other["id"]]


def test_a_new_reading_may_start_after_the_open_one_ends() -> None:
    storage = MockStorage()
    storage.set_authorised(True)
    book = storage.add_book(isbn13="9780000000002", title="A Book", authors=["An Author"])
    first = storage.add_reading(book["id"], "In Progress", "2026-01-01")

    storage.update_reading(first["id"], "Completed", "2026-01-01", "2026-01-10")
    second = storage.add_reading(book["id"], "In Progress", "2026-01-11")

    assert second["start_date"] == "2026-01-11"


def test_the_storage_seam_refuses_an_in_progress_reading_with_an_end_date() -> None:
    storage = MockStorage()
    storage.set_authorised(True)
    book = storage.add_book(isbn13="9780000000002", title="A Book", authors=["An Author"])

    with pytest.raises(ReadingEndDateProblem):
        storage.add_reading(book["id"], "In Progress", "2026-01-01", "2026-01-02")


def test_the_storage_seam_refuses_an_ended_reading_without_a_date() -> None:
    """Enforced where every writer meets, not only in the routes.

    The MCP service reaches the storage seam directly, so a rule that lived in
    the Flask routes alone would not be true for it.
    """
    storage = MockStorage()
    storage.set_authorised(True)
    book = storage.add_book(isbn13="9780000000002", title="A Book", authors=["An Author"])

    with pytest.raises(ReadingEndDateProblem):
        storage.add_reading(book["id"], "Completed", "2026-10-12")

    open_reading = storage.add_reading(book["id"], "In Progress", "2026-10-12")

    with pytest.raises(ReadingEndDateProblem):
        storage.update_reading(open_reading["id"], "Completed", "2026-10-12")

    ended = storage.update_reading(open_reading["id"], "Completed", "2026-10-12", "2026-10-20")
    assert ended["end_date"] == "2026-10-20"

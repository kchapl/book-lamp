"""Tests for the recommendation service logic."""

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

from book_lamp.services.recommendations import (
    CACHE_TTL_DAYS,
    STATE_ALL_KNOWN,
    STATE_FAILED,
    STATE_NO_LIKED_BOOKS,
    STATE_OK,
    _is_cache_stale,
    exclude_known_books,
    get_all_known_titles,
    get_liked_books,
    get_or_refresh_recommendations,
    refresh_recommendations,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_storage(books=None, records=None, cached_recs=None):
    storage = MagicMock()
    storage.get_all_books.return_value = books or []
    storage.get_readings.return_value = records or []
    storage.get_recommendations.return_value = cached_recs or []
    return storage


def _make_llm(recs=None):
    llm = MagicMock()
    llm.generate_recommendations.return_value = recs or []
    return llm


def _fresh_ts():
    return datetime.now(timezone.utc).isoformat()


def _stale_ts():
    return (datetime.now(timezone.utc) - timedelta(days=CACHE_TTL_DAYS + 1)).isoformat()


# ---------------------------------------------------------------------------
# _is_cache_stale
# ---------------------------------------------------------------------------


def test_stale_when_empty():
    assert _is_cache_stale([]) is True


def test_stale_when_old_timestamp():
    recs = [{"created_at": _stale_ts()}]
    assert _is_cache_stale(recs) is True


def test_fresh_when_recent_timestamp():
    recs = [{"created_at": _fresh_ts()}]
    assert _is_cache_stale(recs) is False


def test_stale_when_created_at_missing():
    assert _is_cache_stale([{"created_at": None}]) is True


# ---------------------------------------------------------------------------
# get_liked_books
# ---------------------------------------------------------------------------


def test_get_liked_books_filters_by_rating():
    books = [{"id": 1, "title": "Dune", "author": "Herbert"}]
    records = [
        {"book_id": 1, "status": "Completed", "rating": 5, "end_date": "2024-01-01"},
        {"book_id": 1, "status": "Completed", "rating": 2, "end_date": "2023-01-01"},
    ]
    storage = _make_storage(books=books, records=records)
    liked = get_liked_books(storage)
    assert len(liked) == 1
    assert liked[0]["title"] == "Dune"


def test_get_liked_books_needs_five_stars():
    """A four-star Book is good, not a favourite to recommend from."""
    books = [
        {"id": 1, "title": "Dune", "author": "Herbert"},
        {"id": 2, "title": "Piranesi", "author": "Clarke"},
    ]
    records = [
        {"book_id": 1, "status": "Completed", "rating": 5, "end_date": "2024-01-01"},
        {"book_id": 2, "status": "Completed", "rating": 4, "end_date": "2024-02-01"},
    ]
    storage = _make_storage(books=books, records=records)

    assert [book["title"] for book in get_liked_books(storage)] == ["Dune"]


def test_get_liked_books_only_completed():
    books = [{"id": 1, "title": "Dune", "author": "Herbert"}]
    records = [
        {"book_id": 1, "status": "In Progress", "rating": 5, "end_date": ""},
    ]
    storage = _make_storage(books=books, records=records)
    assert get_liked_books(storage) == []


def test_a_series_names_the_volume_the_reader_rated():
    """Every volume shares a main title, so the prompt needs the subtitle too."""
    books = [
        {"id": 1, "title": "The Expanse", "subtitle": "Leviathan Wakes", "author": "James S. A. Corey"},
        {"id": 2, "title": "The Expanse", "subtitle": "Caliban's War", "author": "James S. A. Corey"},
    ]
    records = [
        {"book_id": 1, "status": "Completed", "rating": 5, "end_date": "2024-01-01"},
        {"book_id": 2, "status": "Completed", "rating": 5, "end_date": "2024-02-01"},
    ]
    storage = _make_storage(books=books, records=records)

    liked = get_liked_books(storage)

    assert [b["title"] for b in liked] == [
        "The Expanse: Caliban's War",
        "The Expanse: Leviathan Wakes",
    ]
    # Both projections the prompt is built from carry the whole name.
    assert get_all_known_titles(storage) == [
        "The Expanse: Leviathan Wakes",
        "The Expanse: Caliban's War",
    ]


def test_get_liked_books_sorted_by_end_date():
    books = [
        {"id": 1, "title": "Book A", "author": "Author"},
        {"id": 2, "title": "Book B", "author": "Author"},
    ]
    records = [
        {"book_id": 1, "status": "Completed", "rating": 5, "end_date": "2023-01-01"},
        {"book_id": 2, "status": "Completed", "rating": 5, "end_date": "2024-06-01"},
    ]
    storage = _make_storage(books=books, records=records)
    liked = get_liked_books(storage)
    assert liked[0]["title"] == "Book B"  # Most recent first


# ---------------------------------------------------------------------------
# exclude_known_books
# ---------------------------------------------------------------------------


def _recommendation(title="Foundation", author="Isaac Asimov", isbn13="9780553293357", **extra):
    recommendation = {"title": title, "author": author, "isbn13": isbn13, "justification": "Test"}
    recommendation.update(extra)
    return recommendation


def test_a_book_in_the_reading_history_is_not_recommended():
    """The model was told not to, but the collection is what makes it true."""
    books = [
        {"id": 1, "title": "The Kraken Wakes", "author": "John Wyndham"},
        {"id": 2, "title": "Dune", "author": "Frank Herbert"},
    ]
    records = [{"book_id": 2, "status": "Completed", "rating": 5, "end_date": "2024-01-01"}]
    known = _recommendation(title="The Kraken Wakes", author="John Wyndham", isbn13="9780722180976")
    unknown = _recommendation()
    storage = _make_storage(books=books, records=records)
    llm = _make_llm(recs=[known, unknown])

    result = refresh_recommendations(storage, llm)

    assert result.books == [unknown]
    assert result.state == STATE_OK
    # The cache holds the model's answer; the reader's collection decides what
    # is shown, so the known Book is kept for the next read to filter out.
    storage.save_recommendations.assert_called_once_with([known, unknown])


def test_refresh_says_every_answer_is_already_known():
    books = [
        {"id": 1, "title": "The Kraken Wakes", "author": "John Wyndham"},
        {"id": 2, "title": "Dune", "author": "Frank Herbert"},
    ]
    records = [{"book_id": 2, "status": "Completed", "rating": 5, "end_date": "2024-01-01"}]
    known = _recommendation(title="The Kraken Wakes", author="John Wyndham", isbn13="9780722180976")
    storage = _make_storage(books=books, records=records)
    llm = _make_llm(recs=[known])

    result = refresh_recommendations(storage, llm)

    assert result.books == []
    assert result.state == STATE_ALL_KNOWN
    # The answer is cached even so, or the next page load asks again.
    storage.save_recommendations.assert_called_once_with([known])


def test_a_book_with_no_reading_yet_is_not_recommended():
    """A Book the reader has but has not started is still one they have."""
    books = [
        {"id": 1, "title": "The Kraken Wakes", "author": "John Wyndham"},
        {"id": 2, "title": "Dune", "author": "Frank Herbert"},
    ]
    storage = _make_storage(books=books)
    queued = _recommendation(title="The Kraken Wakes", author="John Wyndham", isbn13="9780722180976")

    assert exclude_known_books(storage, [queued]) == []


def test_an_isbn_matches_even_when_the_title_is_written_differently():
    books = [{"id": 1, "title": "Dune", "isbn13": "9780441013593", "author": "Frank Herbert"}]
    storage = _make_storage(books=books)
    edition = _recommendation(title="Dune: Deluxe Edition", author="Frank Herbert", isbn13="978-0-441-01359-3")

    assert exclude_known_books(storage, [edition]) == []


def test_a_main_title_matches_an_owned_edition_that_has_a_subtitle():
    books = [
        {
            "id": 1,
            "title": "The Kraken Wakes",
            "subtitle": "A Novel",
            "author": "John Wyndham",
        }
    ]
    storage = _make_storage(books=books)
    suggestion = _recommendation(
        title="The Kraken Wakes",
        author="John Wyndham",
        isbn13="9780722180976",
    )

    assert exclude_known_books(storage, [suggestion]) == []


def test_another_volume_in_the_same_series_is_still_recommended():
    """A whole title names the volume; the main title alone would hide the sequel."""
    books = [
        {
            "id": 1,
            "title": "The Expanse",
            "subtitle": "Leviathan Wakes",
            "author": "James S. A. Corey",
        }
    ]
    storage = _make_storage(books=books)
    sequel = _recommendation(
        title="The Expanse: Caliban's War",
        author="James S. A. Corey",
        isbn13="9780316129060",
    )

    assert exclude_known_books(storage, [sequel]) == [sequel]


def test_an_owned_book_without_a_subtitle_hides_an_edition_that_has_one():
    """An empty subtitle is unknown, not a different work."""
    books = [{"id": 1, "title": "Dune", "author": "Frank Herbert"}]
    storage = _make_storage(books=books)
    edition = _recommendation(
        title="Dune: Book One of the Dune Chronicles",
        author="Frank Herbert",
        isbn13="9780593099322",
    )

    assert exclude_known_books(storage, [edition]) == []


def test_a_different_author_under_the_same_title_is_still_recommended():
    """A title alone does not name a work: two people can write a ``Home``."""
    books = [{"id": 1, "title": "Home", "author": "Marilynne Robinson"}]
    storage = _make_storage(books=books)
    other = _recommendation(title="Home", author="Toni Morrison", isbn13="9780307594006")

    assert exclude_known_books(storage, [other]) == [other]


def test_the_same_author_under_the_same_title_is_not_recommended():
    """The Author agrees, so the title names a Book the reader has."""
    books = [{"id": 1, "title": "Home", "author": "Marilynne Robinson"}]
    storage = _make_storage(books=books)
    edition = _recommendation(title="Home", author="Marilynne Robinson", isbn13="9780374533557")

    assert exclude_known_books(storage, [edition]) == []


def test_a_fresh_cache_drops_a_book_the_reader_has_since_added():
    cached = [
        _recommendation(
            title="The Kraken Wakes",
            author="John Wyndham",
            isbn13="9780722180976",
            created_at=_fresh_ts(),
        ),
        _recommendation(title="Foundation", created_at=_fresh_ts()),
    ]
    books = [{"id": 1, "title": "The Kraken Wakes", "author": "John Wyndham"}]
    storage = _make_storage(books=books, cached_recs=cached)
    llm = _make_llm()

    result = get_or_refresh_recommendations(storage, llm)

    assert [book["title"] for book in result.books] == ["Foundation"]
    llm.generate_recommendations.assert_not_called()


def test_an_all_known_refresh_is_shown_instead_of_the_stale_cache():
    """The model answered; the list it replaced is not that answer."""
    cached = [_recommendation(title="Foundation", author="Isaac Asimov", created_at=_stale_ts())]
    books = [{"id": 1, "title": "The Kraken Wakes", "author": "John Wyndham"}]
    records = [{"book_id": 1, "status": "Completed", "rating": 5, "end_date": "2024-01-01"}]
    known = _recommendation(title="The Kraken Wakes", author="John Wyndham", isbn13="9780722180976")
    storage = _make_storage(books=books, records=records, cached_recs=cached)
    llm = _make_llm(recs=[known])

    result = get_or_refresh_recommendations(storage, llm)

    assert result.books == []
    assert result.state == STATE_ALL_KNOWN


def test_a_fresh_cache_of_only_known_books_is_not_asked_again():
    """The cache is fresh, so the model is not asked on every page load."""
    cached = [
        _recommendation(
            title="The Kraken Wakes",
            author="John Wyndham",
            isbn13="9780722180976",
            created_at=_fresh_ts(),
        )
    ]
    books = [
        {"id": 1, "title": "The Kraken Wakes", "author": "John Wyndham"},
        {"id": 2, "title": "Dune", "author": "Frank Herbert"},
    ]
    records = [{"book_id": 2, "status": "Completed", "rating": 5, "end_date": "2024-01-01"}]
    storage = _make_storage(books=books, records=records, cached_recs=cached)
    llm = _make_llm(recs=[_recommendation()])

    result = get_or_refresh_recommendations(storage, llm)

    assert result.books == []
    assert result.state == STATE_ALL_KNOWN
    llm.generate_recommendations.assert_not_called()


# ---------------------------------------------------------------------------
# refresh_recommendations
# ---------------------------------------------------------------------------


def test_refresh_says_when_nothing_was_liked():
    storage = _make_storage()
    llm = _make_llm()
    result = refresh_recommendations(storage, llm)
    assert result.books == []
    assert result.state == STATE_NO_LIKED_BOOKS
    llm.generate_recommendations.assert_not_called()


def test_refresh_says_when_the_llm_returned_nothing():
    books = [{"id": 1, "title": "Dune", "author": "Herbert"}]
    records = [{"book_id": 1, "status": "Completed", "rating": 5, "end_date": "2024-01-01"}]
    storage = _make_storage(books=books, records=records)
    llm = _make_llm(recs=[])
    result = refresh_recommendations(storage, llm)
    assert result.books == []
    assert result.state == STATE_FAILED
    storage.save_recommendations.assert_not_called()


def test_refresh_saves_and_returns_recs():
    books = [{"id": 1, "title": "Dune", "author": "Herbert"}]
    records = [{"book_id": 1, "status": "Completed", "rating": 5, "end_date": "2024-01-01"}]
    new_recs = [
        {
            "title": "Foundation",
            "author": "Asimov",
            "isbn13": "9780553293357",
            "justification": "Test",
        }
    ]
    storage = _make_storage(books=books, records=records)
    llm = _make_llm(recs=new_recs)
    result = refresh_recommendations(storage, llm)
    assert result.books == new_recs
    assert result.state == STATE_OK
    storage.save_recommendations.assert_called_once_with(new_recs)


# ---------------------------------------------------------------------------
# get_or_refresh_recommendations
# ---------------------------------------------------------------------------


def test_returns_cache_when_fresh():
    cached = [{"title": "Foundation", "created_at": _fresh_ts()}]
    storage = _make_storage(cached_recs=cached)
    llm = _make_llm()
    result = get_or_refresh_recommendations(storage, llm)
    assert result.books == cached
    assert result.state == STATE_OK
    llm.generate_recommendations.assert_not_called()


def test_refreshes_when_stale():
    old_recs = [{"title": "Old Book", "created_at": _stale_ts()}]
    books = [{"id": 1, "title": "Dune", "author": "Herbert"}]
    records = [{"book_id": 1, "status": "Completed", "rating": 5, "end_date": "2024-01-01"}]
    new_recs = [
        {
            "title": "Foundation",
            "author": "Asimov",
            "isbn13": "9780553293357",
            "justification": "Great read",
        }
    ]

    storage = _make_storage(books=books, records=records, cached_recs=old_recs)
    llm = _make_llm(recs=new_recs)
    result = get_or_refresh_recommendations(storage, llm)
    assert result.books == new_recs
    assert result.state == STATE_OK


def test_returns_stale_cache_when_refresh_fails():
    """If the LLM fails, we should still return the old cache rather than nothing."""
    old_recs = [{"title": "Old Book", "created_at": _stale_ts()}]
    storage = _make_storage(cached_recs=old_recs)
    llm = _make_llm(recs=[])  # LLM returns nothing
    result = get_or_refresh_recommendations(storage, llm)
    assert result.books == old_recs
    assert result.state == STATE_OK

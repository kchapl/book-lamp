"""Pure logic for generating AI book recommendations.

This module is the orchestration layer: it reads the user's reading history,
decides whether fresh recommendations are needed, calls the LLM adapter, and
persists the results to the storage backend.

Following the book-lamp architecture philosophy this module is kept *pure*:
it receives all its dependencies (storage, llm_client) as arguments rather than
importing them directly, making it trivially testable without real API calls.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, NamedTuple

from book_lamp.utils.books import WorkKey, full_title, isbn10_to_isbn13, normalize_isbn, same_work, work_key

logger = logging.getLogger(__name__)

# How many days before the cached recommendations are considered stale.
CACHE_TTL_DAYS = 7

#: Only a five-star Book is a favourite strong enough to recommend from.
FAVOURITE_RATING = 5

# Number of recent liked books to feed into the prompt.
MAX_LIKED_BOOKS = 5

#: Why a list of recommendations is empty, so the page can say which empty it
#: is rather than reading as a section that has not finished loading.
STATE_OK = "ok"
STATE_NO_LIKED_BOOKS = "no_liked_books"
#: Every suggestion was a Book the reader already has. That is a healthy answer,
#: not a failure, so the page says so rather than reading as an error.
STATE_ALL_KNOWN = "all_known"
STATE_FAILED = "failed"


class Recommendations(NamedTuple):
    """The recommendations to show, and why the list is empty when it is."""

    books: List[Dict[str, Any]]
    state: str


def _is_cache_stale(recommendations: List[Dict[str, Any]]) -> bool:
    """Return True if the recommendations are missing or older than CACHE_TTL_DAYS."""
    if not recommendations:
        return True

    # All rows share the same created_at from save_recommendations, so check the first.
    created_at_str = recommendations[0].get("created_at")
    if not created_at_str:
        return True

    try:
        created_at = datetime.fromisoformat(created_at_str)
        age_days = (datetime.now(timezone.utc) - created_at).days
        return age_days >= CACHE_TTL_DAYS
    except (ValueError, TypeError):
        return True


def get_liked_books(storage: Any) -> List[Dict[str, Any]]:
    """Return the reader's five-star Books from completed readings (pure)."""
    all_books = storage.get_all_books()
    all_records = storage.get_readings()

    book_map = {b["id"]: b for b in all_books}

    liked: List[Dict[str, Any]] = []
    for record in all_records:
        if record.get("status") != "Completed":
            continue
        rating = record.get("rating", 0)
        if isinstance(rating, str):
            try:
                rating = int(float(rating))
            except (ValueError, TypeError):
                rating = 0
        if rating < FAVOURITE_RATING:
            continue

        book = book_map.get(record["book_id"])
        if book:
            liked.append(
                {
                    # The title and its subtitle are one name: every volume of a
                    # series shares its main title, so the prompt would otherwise
                    # name them all alike and lose which one was rated.
                    "title": full_title(book["title"], book.get("subtitle")),
                    "author": book.get("author", ""),
                    "series": book.get("series") or "",
                    "end_date": record.get("end_date") or "",
                }
            )

    # Sort by end_date descending to get the most recent reads first.
    liked.sort(key=lambda x: x["end_date"], reverse=True)
    return liked[:MAX_LIKED_BOOKS]


def get_all_known_titles(storage: Any) -> List[str]:
    """Return titles of every book the user has already read or intends to read (pure)."""
    return [full_title(b["title"], b.get("subtitle")) for b in storage.get_all_books()]


def _isbn13(value: object) -> str:
    """An ISBN as ISBN-13, so the 10-digit and 13-digit forms of one edition meet."""
    isbn = normalize_isbn(str(value or ""))
    if len(isbn) == 10:
        return isbn10_to_isbn13(isbn) or isbn
    return isbn


def exclude_known_books(storage: Any, recommendations: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Drop suggestions for Books the reader already has (pure).

    The prompt asks the model not to name a Book that is already read or
    queued, but a model's answer is not a guarantee. Matching the answer against
    the collection here is what makes the promise true: an ISBN names the
    edition, and the title with its Author names the work. A suggestion that
    names only the main title matches an edition the reader has with a subtitle;
    a suggestion that names a subtitle matches only that same volume, so the
    next book in a series is still recommended.
    """
    known_isbns: set[str] = set()
    known_works: dict[str, list[WorkKey]] = {}
    for book in storage.get_all_books():
        isbn = _isbn13(book.get("isbn13"))
        if isbn:
            known_isbns.add(isbn)
        key = work_key(book)
        if not key.main:
            continue
        known_works.setdefault(key.main, []).append(key)

    kept: List[Dict[str, Any]] = []
    for recommendation in recommendations:
        isbn = _isbn13(recommendation.get("isbn13"))
        if isbn and isbn in known_isbns:
            continue
        key = work_key(recommendation)
        if any(same_work(key, owned) for owned in known_works.get(key.main, [])):
            continue
        kept.append(recommendation)
    return kept


def refresh_recommendations(storage: Any, llm_client: Any) -> Recommendations:
    """Regenerate and cache AI recommendations.

    The answer says why the list is empty when it is: there was nothing liked
    enough to recommend from, or the LLM did not answer.
    """
    liked_books = get_liked_books(storage)
    if not liked_books:
        logger.info("No highly-rated books found; skipping recommendation generation.")
        return Recommendations([], STATE_NO_LIKED_BOOKS)

    existing_titles = get_all_known_titles(storage)
    recs = llm_client.generate_recommendations(liked_books, existing_titles)

    if not recs:
        logger.warning("LLM returned empty recommendations.")
        return Recommendations([], STATE_FAILED)

    unknown = exclude_known_books(storage, recs)
    # The cache holds the model's answer; the read path filters it.
    storage.save_recommendations(recs)
    if not unknown:
        logger.info("Every recommendation was already in the reader's collection.")
        return Recommendations([], STATE_ALL_KNOWN)
    if len(unknown) < len(recs):
        logger.info(f"Dropped {len(recs) - len(unknown)} recommendation(s) already in the reader's collection.")

    logger.info(f"Saved {len(recs)} recommendation(s), {len(unknown)} of them new.")
    return Recommendations(list(unknown), STATE_OK)


def get_or_refresh_recommendations(storage: Any, llm_client: Any) -> Recommendations:
    """Return cached recommendations, regenerating them if stale.

    This is the primary entry point for the Flask route. A stale list that could
    not be refreshed is still shown, because the reasons in it do not expire.
    """
    # The collection may have grown since the cache was written, so the cache is
    # filtered on read. A fresh cache that filters to nothing is still fresh.
    cached_all = list(storage.get_recommendations())
    cached = exclude_known_books(storage, cached_all)
    if not _is_cache_stale(cached_all):
        logger.debug("Returning fresh cached recommendations.")
        return Recommendations(cached, STATE_OK if cached else STATE_ALL_KNOWN)

    logger.info("Recommendations are stale or missing — refreshing.")
    fresh = refresh_recommendations(storage, llm_client)
    # A refresh that answered "all known" is shown: the stale list it replaced is
    # not what the model just said.
    if fresh.books or fresh.state == STATE_ALL_KNOWN or not cached:
        return fresh
    return Recommendations(cached, STATE_OK)

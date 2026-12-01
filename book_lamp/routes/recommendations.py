"""AI-powered book recommendations routes."""

from typing import Any

from flask import Blueprint, current_app, jsonify

from book_lamp.middleware.auth import authorisation_required
from book_lamp.services.recommendations import get_liked_books, get_or_refresh_recommendations
from book_lamp.services.storage_factory import get_llm_client, get_storage
from book_lamp.utils.books import normalize_isbn

recommendations_bp = Blueprint("recommendations", __name__)

#: Why the list is empty, so the page can say something rather than nothing.
NOT_CONFIGURED = "not_configured"
NO_LIKED_BOOKS = "no_liked_books"
FAILED = "failed"
OK = "ok"


def _with_book_ids(storage: Any, recommendations: list[dict]) -> list[dict]:
    """Attach the collection's Book id to each recommendation that has one.

    A recommendation is a Book the reader does not have, so usually there is no
    page to open. The page used to link to the recommendation's own row id,
    which sent the reader to `/books/266` — a recommendation, not a Book.
    """
    by_isbn = {
        normalize_isbn(str(book.get("isbn13") or "")): book["id"]
        for book in storage.get_all_books()
        if book.get("isbn13")
    }
    enriched = []
    for record in recommendations:
        isbn = normalize_isbn(str(record.get("isbn13") or ""))
        enriched.append({**record, "isbn13": isbn, "book_id": by_isbn.get(isbn)})
    return enriched


@recommendations_bp.route("/api/recommendations", methods=["GET"])
@authorisation_required
def api_recommendations():
    """Return (possibly cached) AI book recommendations, and why there are none."""
    storage = get_storage()
    llm = get_llm_client()

    if not llm.client:
        # Not a failure: the feature is off until a key is set, and saying so is
        # the difference between a switched-off section and a page still loading.
        return jsonify({"recommendations": [], "state": NOT_CONFIGURED})

    try:
        recommendations = get_or_refresh_recommendations(storage, llm)
    except Exception:
        current_app.logger.exception("Failed to generate recommendations")
        return jsonify({"recommendations": [], "state": FAILED})

    if not recommendations:
        # Two different empties: nothing liked enough to recommend from, or a
        # generation that did not answer. The page says which.
        state = NO_LIKED_BOOKS if not get_liked_books(storage) else FAILED
        return jsonify({"recommendations": [], "state": state})

    return jsonify({"recommendations": _with_book_ids(storage, recommendations), "state": OK})

"""AI-powered book recommendations routes."""

from typing import Any

from flask import Blueprint, current_app, jsonify

from book_lamp.middleware.auth import authorisation_required
from book_lamp.services.recommendations import (
    STATE_FAILED,
    STATE_NO_LIKED_BOOKS,
    STATE_OK,
    get_or_refresh_recommendations,
)
from book_lamp.services.storage_factory import get_llm_client, get_storage
from book_lamp.utils.books import normalize_isbn

recommendations_bp = Blueprint("recommendations", __name__)

#: Why the list is empty, so the page can say something rather than nothing.
#: The other three come from the service, which is what decides them.
NOT_CONFIGURED = "not_configured"
NO_LIKED_BOOKS = STATE_NO_LIKED_BOOKS
FAILED = STATE_FAILED
OK = STATE_OK


def _with_book_ids(storage: Any, recommendations: list[dict]) -> list[dict]:
    """Attach the collection's Book id to each recommendation that has one.

    A recommendation is a Book the reader does not have, so usually there is no
    Book to open and no id to give; an id on the record is the recommendation's
    own row, which is not a Book.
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
        result = get_or_refresh_recommendations(storage, llm)
    except Exception:
        current_app.logger.exception("Failed to generate recommendations")
        return jsonify({"recommendations": [], "state": FAILED})

    if not result.books:
        # The service chose which empty this is; nothing is re-read to ask again.
        return jsonify({"recommendations": [], "state": result.state})

    return jsonify({"recommendations": _with_book_ids(storage, result.books), "state": OK})

"""AI-powered book recommendations routes."""

from flask import Blueprint, current_app, jsonify

from book_lamp.middleware.auth import authorisation_required
from book_lamp.services.recommendations import (
    STATE_FAILED,
    STATE_OK,
    get_or_refresh_recommendations,
)
from book_lamp.services.storage_factory import get_llm_client, get_storage

recommendations_bp = Blueprint("recommendations", __name__)

#: Why the list is empty, so the page can say something rather than nothing. The
#: feature being switched off is this route's to know; the other three come from
#: the service, which is what decides them.
NOT_CONFIGURED = "not_configured"


@recommendations_bp.route("/api/recommendations", methods=["GET"])
@authorisation_required
def api_recommendations():
    """Return (possibly cached) AI book recommendations, and why there are none."""
    storage = get_storage()
    llm = get_llm_client()

    if not llm.lm:
        # Not a failure: the feature is off until a key is set, and saying so is
        # the difference between a switched-off section and a page still loading.
        return jsonify({"recommendations": [], "state": NOT_CONFIGURED})

    try:
        result = get_or_refresh_recommendations(storage, llm)
    except Exception:
        current_app.logger.exception("Failed to generate recommendations")
        return jsonify({"recommendations": [], "state": STATE_FAILED})

    if not result.books:
        # The service chose which empty this is; nothing is re-read to ask again.
        return jsonify({"recommendations": [], "state": result.state})

    return jsonify({"recommendations": result.books, "state": STATE_OK})

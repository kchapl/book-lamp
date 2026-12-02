"""Reading list queue management routes."""

from flask import Blueprint, jsonify, request

from book_lamp.middleware.auth import authorisation_required
from book_lamp.middleware.csrf import csrf_protect
from book_lamp.services.storage_factory import get_storage
from book_lamp.utils.readings import IN_PROGRESS_STATUS

reading_list_bp = Blueprint("reading_list", __name__)


@reading_list_bp.route("/api/reading-list", methods=["GET"])
@authorisation_required
def api_get_reading_list():
    """API endpoint to get reading list."""
    storage = get_storage()
    rl_items = storage.get_reading_list()
    # A Book that already has an open Reading cannot be started again, so the
    # queue says so rather than offering an action the API will refuse.
    open_books = {
        reading["book_id"]
        for reading in storage.get_readings()
        if reading.get("status") == IN_PROGRESS_STATUS and not reading.get("end_date")
    }
    books = []
    for item in rl_items:
        book = {
            "id": item["book_id"],
            "title": item["title"],
            "subtitle": item.get("subtitle"),
            "author": item["author"],
            "thumbnail_url": item.get("thumbnail_url"),
            "has_open_reading": item["book_id"] in open_books,
        }
        books.append(book)
    return jsonify({"books": books})


@reading_list_bp.route("/api/reading-list/reorder", methods=["POST"])
@authorisation_required
@csrf_protect
def api_reorder_reading_list():
    """Reorder the reading list from a JSON payload."""
    storage = get_storage()
    data = request.get_json(silent=True) or {}
    book_ids = data.get("book_ids", [])
    storage.update_reading_list_order(book_ids)
    return jsonify({"success": True})


@reading_list_bp.route("/api/reading-list/remove/<int:book_id>", methods=["POST"])
@authorisation_required
@csrf_protect
def api_remove_from_reading_list(book_id: int):
    """Remove a book from the reading list and return JSON."""
    storage = get_storage()
    storage.remove_from_reading_list(book_id)
    return jsonify({"success": True})

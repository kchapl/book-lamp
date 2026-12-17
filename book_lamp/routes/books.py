"""Books catalog management routes."""

import csv
import io
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Union

from flask import Blueprint, Response, current_app, jsonify, request, session

from book_lamp.middleware.auth import authorisation_required
from book_lamp.middleware.csrf import csrf_protect
from book_lamp.services.cover_placeholders import PLACEHOLDER_HOSTS, CoverFingerprints
from book_lamp.services.job_queue import get_job_queue
from book_lamp.services.mock_storage import MockStorage
from book_lamp.services.pg_storage import PostgresStorage
from book_lamp.services.stats_calculator import normalise_physical_format
from book_lamp.services.storage_factory import TEST_ISBN, _mock_storage_singleton, get_storage, is_test_mode
from book_lamp.utils import (
    SORT_OPTIONS,
    category_label,
    category_label_for_book,
    category_labels_for_book,
    is_valid_isbn13,
    parse_publication_year,
    sort_books,
    subjects_for_book,
)
from book_lamp.utils.authors import (
    AUTHOR_PARTS_NOT_OBJECT_MESSAGE,
    AUTHOR_PARTS_NOT_PARALLEL_MESSAGE,
    INCOMPLETE_AUTHOR_PARTS_MESSAGE,
    IncompleteAuthorNameParts,
    MismatchedAuthorNameParts,
    author_parts_mismatch_message,
    display,
    parse,
    stated_name_parts,
)
from book_lamp.utils.books import (
    cover_is_blank,
    full_title,
    isbn10_to_isbn13,
    normalise_title_pair,
    normalize_isbn,
)
from book_lamp.utils.publishers import publisher_slug
from book_lamp.utils.reading_status import latest_reading_by_book, with_current_reading, with_reading_status
from book_lamp.utils.readings import READING_LIST_OPEN_READING_ERROR, BookHasOpenReading

logger = logging.getLogger("book_lamp")
books_bp = Blueprint("books", __name__)


def _background_fetch_missing_data(job_id: str, user_id: int):
    """Background task: bulk fetch missing data (covers, metadata) for all books."""
    from book_lamp.services.book_lookup import enhance_books_batch

    try:
        storage: Union[MockStorage, PostgresStorage]
        if is_test_mode():
            storage = _mock_storage_singleton
        else:
            storage = PostgresStorage(user_id=user_id)

        books = storage.get_all_books()
        logger.info(f"Background job {job_id}: checking {len(books)} books for missing data...")

        # A Book's name is the reader's: an edit is how a wrong split is undone,
        # and a provider knows nothing of that choice. The write leaves both
        # name fields alone too, because this snapshot predates the lookups.
        updated_count = enhance_books_batch(
            books,
            force_refresh=True,
            skip_fields=("title", "subtitle"),
        )

        items_to_update = [{"book": b, "record": None} for b in books]
        storage.bulk_import(items_to_update, write_names=False)

        result_msg = (
            f"Found and updated missing data for {updated_count} book(s)."
            if updated_count > 0
            else "No missing data found to update."
        )
        logger.info(f"Background job {job_id}: completed - {result_msg}")
        return result_msg
    except Exception:
        logger.exception(f"Background job {job_id} failed")
        raise


def _stored_placeholders(book: dict, fingerprints: CoverFingerprints) -> tuple[list[str], set[str]]:
    """The cover URLs a Book holds, and the ones that serve a placeholder."""
    stored: list[str] = []
    for field in ("thumbnail_url", "cover_url"):
        value = book.get(field)
        if isinstance(value, str) and value.strip():
            stored.append(value.strip())
    return stored, {url for url in stored if fingerprints.is_placeholder(url)}


def _background_fill_missing_covers(job_id: str, book_ids: list[int], user_id: int):
    """Background task: fill in covers for the Books that have none.

    A Book is considered when it has no cover, or when its stored cover is a
    registered placeholder. Only a Book's cover fields are written, and a real
    cover — added before the run or while it looks — is never replaced.
    """
    from book_lamp.services.book_lookup import _get_session, look_up_missing_covers

    try:
        storage: Union[MockStorage, PostgresStorage]
        if is_test_mode():
            storage = _mock_storage_singleton
        else:
            storage = PostgresStorage(user_id=user_id)

        fingerprints = CoverFingerprints(session_factory=_get_session)
        books = storage.get_books_missing_covers(
            book_ids or None,
            placeholder_hosts=list(PLACEHOLDER_HOSTS),
        )
        job_queue = get_job_queue()

        # A Book whose cover sits on a host that serves placeholders is only a
        # candidate when the bytes really are one; a real cover there is not
        # missing, and the registry host alone does not make it so. A registry
        # host serves one URL per edition, so these downloads are not shared
        # between Books: they run in the pool rather than one after another on
        # the job thread, and the job reports them as they settle.
        candidates: list[tuple[dict, set[str]]] = []
        scanned = 0
        with ThreadPoolExecutor(max_workers=5) as pool:
            futures = {pool.submit(_stored_placeholders, book, fingerprints): book for book in books}
            for future in as_completed(futures):
                book = futures[future]
                stored, placeholders = future.result()
                if placeholders:
                    # The snapshot is the Book as the run found it: the write
                    # guard compares it with the row, so the reader's mid-run
                    # edit is visible as a difference rather than folded in.
                    candidates.append((dict(book), placeholders))
                elif not stored:
                    candidates.append((dict(book), set()))
                scanned += 1
                if books:
                    job_queue.update_progress(job_id, int(scanned * 50 / len(books)))

        total = len(candidates)
        if total == 0:
            logger.info(f"Background job {job_id}: no books are missing a cover")
            return "No books are missing a cover."

        def report_progress(done: int, count: int) -> None:
            # Fingerprinting the stored covers filled the first half of the bar.
            job_queue.update_progress(job_id, 50 + int(done * 50 / count))

        # The ISBN each lookup answers for is the one the row had when the run
        # started, so it is read once, before any provider is asked.
        isbn_by_id = {book["id"]: str(book.get("isbn13") or "") for book, _ in candidates}

        covers = look_up_missing_covers(
            [book for book, _ in candidates],
            on_progress=report_progress,
            fingerprints=fingerprints,
        )
        filled = 0
        replaced = 0
        for book, placeholder_urls in candidates:
            cover = covers.get(book["id"])
            if not cover:
                continue
            # Only a field that was empty or a fingerprinted placeholder may be
            # written: a real cover of the reader's is left exactly as it is.
            payload = {
                field: url
                for field, url in cover.items()
                if field in ("thumbnail_url", "cover_url")
                and (cover_is_blank(book.get(field)) or str(book.get(field)).strip() in placeholder_urls)
            }
            if not payload:
                continue
            # Requiring that ISBN to still match keeps a Book the reader
            # corrected mid-run from getting the old edition's cover.
            if storage.set_book_cover(
                book["id"],
                isbn_by_id[book["id"]],
                replace_urls=sorted(placeholder_urls),
                **payload,
            ):
                if placeholder_urls:
                    replaced += 1
                else:
                    filled += 1
        still_missing = total - filled - replaced
        result_msg = (
            f"Checked {total} book(s) without a cover: "
            f"filled {filled}, replaced {replaced} placeholders, "
            f"{still_missing} still missing."
        )
        logger.info(f"Background job {job_id}: completed - {result_msg}")
        return result_msg
    except Exception:
        logger.exception(f"Background job {job_id} failed")
        raise


def _payload_authors(data: dict) -> list[str]:
    """The Authors a create or edit payload names.

    A list is taken as given. A lone ``author`` field is text that lists names,
    so the authorship module reads it — once, here at the edge — rather than
    every path below the seam having to tell names from separators.
    """
    given = data.get("authors")
    if isinstance(given, list):
        names = [str(name).strip() for name in given if str(name).strip()]
        if names:
            return names
    return parse(str(data.get("author", "") or ""))


def _payload_author_parts(data: dict, authors: list[str]) -> tuple[list[dict[str, str] | None] | None, str | None]:
    """The given names and family names a payload states beside its Authors.

    The list is parallel to `authors`; a null entry leaves that Author to the
    split its name states. A pair that does not compose its name is refused
    here, at the edge, rather than stored as a disagreement.

    Returns:
        The parts, or a fixed error message naming the problem.
    """
    raw = data.get("author_parts")
    if raw is None:
        return None, None
    if not isinstance(raw, list) or len(raw) != len(authors):
        return None, AUTHOR_PARTS_NOT_PARALLEL_MESSAGE

    parts: list[dict[str, str] | None] = []
    for name, item in zip(authors, raw):
        if item is None:
            parts.append(None)
            continue
        if not isinstance(item, dict):
            return None, AUTHOR_PARTS_NOT_OBJECT_MESSAGE
        given_names = item.get("given_names")
        family_name = item.get("family_name")
        if given_names is None and family_name is None:
            parts.append(None)
            continue
        try:
            given_names, family_name = stated_name_parts(name, given_names, family_name)
        except IncompleteAuthorNameParts:
            return None, INCOMPLETE_AUTHOR_PARTS_MESSAGE
        except MismatchedAuthorNameParts:
            return None, author_parts_mismatch_message(name)
        parts.append({"given_names": given_names, "family_name": family_name})
    return parts, None


def _book_data_authors(book_data: dict) -> list[str]:
    """The Authors a lookup result names.

    A provider that gives a list is taken as given; one that gives a single
    value — iTunes' artist, say — names one Author, because no list was ever
    involved.
    """
    listed = book_data.get("authors")
    if isinstance(listed, list):
        names = [str(name).strip() for name in listed if str(name).strip()]
        if names:
            return names
    single = str(book_data.get("author") or "").strip()
    return [single] if single else []


def _safe_csv_cell(value):
    """Prevent spreadsheet programs from evaluating exported text as a formula."""
    if isinstance(value, str) and value.lstrip(" \t\r\n")[:1] in ("=", "+", "-", "@"):
        return "'" + value
    return value


@books_bp.route("/api/export/csv", methods=["GET"])
@authorisation_required
def api_export_csv():
    """Download the current user's books and reading history as CSV."""
    storage = get_storage()
    books = storage.get_all_books()
    records_by_book: dict[int, list[dict]] = {}
    for record in storage.get_readings():
        records_by_book.setdefault(record["book_id"], []).append(record)

    reading_list = {item["book_id"]: item["position"] for item in storage.get_reading_list()}
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(
        [
            "ISBN-13",
            "Title",
            "Author",
            "Publication year",
            "Publisher",
            "Series",
            "Description",
            "Category",
            "Language",
            "Page count",
            "Format",
            "Edition",
            "Thumbnail URL",
            "Cover URL",
            "Reading status",
            "Start date",
            "End date",
            "Rating",
            "On reading list",
            "Reading list position",
        ]
    )
    for book in books:
        records = records_by_book.get(book["id"]) or [None]
        authors = book.get("authors") or []
        for record in records:
            writer.writerow(
                _safe_csv_cell(value)
                for value in [
                    book.get("isbn13", ""),
                    # The export keeps one full-title column, so existing
                    # spreadsheets do not change shape.
                    full_title(book.get("title"), book.get("subtitle")),
                    display(authors),
                    book.get("publication_year", ""),
                    book.get("publisher", ""),
                    book.get("series", ""),
                    book.get("description", ""),
                    book.get("bisac_category", ""),
                    book.get("language", ""),
                    book.get("page_count", ""),
                    book.get("physical_format", ""),
                    book.get("edition", ""),
                    book.get("thumbnail_url", ""),
                    book.get("cover_url", ""),
                    record.get("status", "") if record else "",
                    record.get("start_date", "") if record else "",
                    record.get("end_date", "") if record else "",
                    record.get("rating", "") if record else "",
                    "Yes" if book["id"] in reading_list else "No",
                    reading_list.get(book["id"], ""),
                ]
            )

    return Response(
        "\ufeff" + output.getvalue(),
        mimetype="text/csv",
        headers={
            "Content-Disposition": "attachment; filename=book-lamp-export.csv",
            "Cache-Control": "private, no-store",
        },
    )


@books_bp.route("/api/books", methods=["GET"])
@authorisation_required
def api_list_books():
    """API endpoint for books list."""
    storage = get_storage()

    books = storage.get_all_books()
    all_records = storage.get_readings()

    sort_by = request.args.get("sort", "reading_date")
    if sort_by not in SORT_OPTIONS:
        sort_by = "reading_date"

    author_parts = storage.get_author_name_parts([book["id"] for book in books]) if sort_by == "author" else None
    books = sort_books(books, sort_by=sort_by, readings=all_records, author_parts=author_parts)

    latest_records = latest_reading_by_book(all_records)
    books = with_reading_status(books, all_records)

    status_filter = request.args.get("status")
    if status_filter:
        books = [b for b in books if b.get("latest_status") == status_filter]

    year_filter = request.args.get("year")
    if year_filter and year_filter.isdigit():
        filtered_books = []
        for b in books:
            record = latest_records.get(b.get("id"))
            if record and record.get("status") == "Completed":
                end_date = record.get("end_date")
                if end_date and end_date[:4] == year_filter:
                    filtered_books.append(b)
        books = filtered_books

    month_filter = request.args.get("month")
    if month_filter and month_filter.isdigit():
        month_idx = f"{int(month_filter):02d}"
        filtered_books = []
        for b in books:
            record = latest_records.get(b.get("id"))
            if record and record.get("status") == "Completed":
                end_date = record.get("end_date")
                if end_date and end_date[5:7] == month_idx:
                    filtered_books.append(b)
        books = filtered_books

    rating_filter = request.args.get("rating")
    if rating_filter and rating_filter.isdigit():
        filtered_books = []
        for b in books:
            record = latest_records.get(b.get("id"))
            if record and record.get("status") == "Completed":
                if str(record.get("rating")) == rating_filter:
                    filtered_books.append(b)
        books = filtered_books

    category_filter = request.args.get("category")
    if category_filter:
        filtered_books = []
        for b in books:
            # A Book matches on any subject it carries, not only the first.
            if any(label.lower() == category_filter.lower() for label in category_labels_for_book(b)):
                filtered_books.append(b)
        books = filtered_books

    all_categories = set()
    for b in storage.get_all_books():
        all_categories.update(category_labels_for_book(b))
    sorted_categories = sorted(list(all_categories))

    # Each card says where the reader stands with its Book, so the list carries
    # the Current Reading's own fields rather than making every client fetch the
    # Reading History and pick the same record again.
    books = with_current_reading(books, all_records)

    return jsonify(
        {
            "books": books,
            "sort": sort_by,
            "sort_options": {key: label for key, (label, _) in SORT_OPTIONS.items()},
            "filters": {
                "status": status_filter,
                "year": year_filter,
                "month": month_filter,
                "rating": rating_filter,
                "category": category_filter,
            },
            "categories": sorted_categories,
        }
    )


@books_bp.route("/api/books", methods=["POST"])
@csrf_protect
@authorisation_required
def api_create_book():
    """Create a new book from a JSON payload and put it in the reading list.

    The catalogue is shared: `books` is one row per ISBN for every reader, so a
    Reading List row or a Reading is what links a Book to someone. Adding a Book
    is the reader saying they mean to read it, which is why both paths below — a
    Book new to the catalogue and one the reader already had — write that row.
    """
    storage = get_storage()
    data = request.get_json(silent=True) or {}

    isbn = normalize_isbn(str(data.get("isbn", "") or ""))
    # Store a canonical ISBN-13: the form accepts ISBN-10s, and keeping the
    # 10-digit form would break de-duplication against 13-digit entries.
    if len(isbn) == 10:
        isbn = isbn10_to_isbn13(isbn) or isbn
    title = str(data.get("title", "") or "").strip()
    authors = _payload_authors(data)

    if not isbn:
        # A Book is identified by its ISBN: storage keys rows on it and an
        # insert upserts on that key, so a Book without one would overwrite
        # whichever ISBN-less Book came before it, keeping its id and readings.
        # Until storage can tell such Books apart, refuse to create one.
        return jsonify({"error": "isbn is required"}), 400

    existing = storage.get_book_by_isbn(isbn)
    if existing:
        try:
            storage.add_to_reading_list(existing["id"])
        except BookHasOpenReading:
            return jsonify({"error": READING_LIST_OPEN_READING_ERROR}), 400
        except Exception as exc:
            # A queue that did not happen is a failed request, not a success.
            current_app.logger.warning(
                f"api_create_book: reading-list add failed for existing book {existing['id']}: {exc}"
            )
            return jsonify({"error": "Could not add the book to your Reading List"}), 500
        return jsonify(existing), 200

    if title and authors:
        book_data = {
            "title": title,
            "subtitle": data.get("subtitle"),
            "authors": authors,
            "publisher": data.get("publisher"),
            "publish_date": data.get("publication_year"),
            "thumbnail_url": data.get("thumbnail_url"),
            "cover_url": data.get("cover_url"),
            "description": data.get("description"),
            "bisac_category": data.get("bisac_category"),
            "subjects": data.get("subjects"),
            "physical_format": data.get("physical_format"),
        }
    elif title:
        # A Book has at least one Author, and a title alone is not a lookup: the
        # reader was writing the details themselves and left the name out.
        return jsonify({"error": "at least one author is required"}), 400
    else:
        from book_lamp.services.book_lookup import lookup_book_by_isbn13

        if is_test_mode() and isbn == TEST_ISBN:
            book_data = {
                "title": "Test Book",
                "authors": ["Test Author"],
                "publish_date": "2019-05-02",
                "thumbnail_url": "http://example.com/thumb.jpg",
            }
        else:
            try:
                book_data = lookup_book_by_isbn13(isbn)
            except Exception:
                current_app.logger.exception(f"api_create_book: ISBN lookup failed for {isbn}")
                return jsonify({"error": "ISBN lookup failed"}), 502

        if not book_data:
            return jsonify({"error": f"No book data found for ISBN {isbn}"}), 404

    # A provider that separates the subtitle is believed; a combined one is
    # split by the same rule everywhere else uses, and a subtitle the title
    # already repeats is held once. The split happens here, at the write, so
    # every surface reads the stored parts.
    title, subtitle = normalise_title_pair(book_data.get("title"), book_data.get("subtitle"))
    authors = _book_data_authors(book_data)

    if not title or not authors:
        return (
            jsonify({"error": "Could not determine title or author for this ISBN"}),
            422,
        )

    # The stored name is the one the pair was checked against, so a long name
    # cannot pass validation and then be rejected by the truncated write.
    authors = [name[:200] for name in authors]
    author_parts, author_parts_error = _payload_author_parts(data, authors)
    if author_parts_error:
        return jsonify({"error": author_parts_error}), 400

    publish_date = book_data.get("publish_date")
    year = parse_publication_year(str(publish_date) if publish_date else None)
    thumbnail_url = book_data.get("thumbnail_url")

    try:
        created = storage.add_book(
            isbn13=isbn,
            title=title[:300],
            subtitle=(subtitle[:300] if subtitle else None),
            authors=authors,
            author_parts=author_parts,
            publication_year=year,
            thumbnail_url=(thumbnail_url[:500] if thumbnail_url else None),
            publisher=book_data.get("publisher"),
            description=book_data.get("description"),
            bisac_category=book_data.get("bisac_category"),
            subjects=book_data.get("subjects"),
            language=book_data.get("language"),
            page_count=book_data.get("page_count"),
            physical_format=book_data.get("physical_format"),
            edition=book_data.get("edition"),
            cover_url=book_data.get("cover_url"),
        )
        current_app.logger.info(f"BOOK_CREATED (API): id={created['id']}, isbn={isbn}, title='{title}'")
    except Exception as exc:
        current_app.logger.error(f"api_create_book: storage.add_book failed: {exc}", exc_info=True)
        return jsonify({"error": "Failed to create book"}), 500

    try:
        storage.add_to_reading_list(created["id"])
    except Exception as exc:
        # The Book exists, but the queue the caller asked for does not.
        current_app.logger.warning(f"api_create_book: add_to_reading_list failed for book {created['id']}: {exc}")
        return jsonify({"error": "Could not add the book to your Reading List"}), 500

    return jsonify(created), 201


@books_bp.route("/api/books/<int:book_id>", methods=["GET"])
@authorisation_required
def api_book_detail(book_id: int):
    """API endpoint for book detail."""
    storage = get_storage()
    book = storage.get_book_by_id(book_id)
    if not book:
        return jsonify({"error": "Book not found"}), 404

    all_records = storage.get_readings()
    book["readings"] = [r for r in all_records if r["book_id"] == book_id]
    book["readings"].sort(key=lambda r: r.get("start_date", ""), reverse=True)

    rl_items = storage.get_reading_list()
    is_planned = any(item["book_id"] == book_id for item in rl_items)
    book["is_planned"] = is_planned

    # The placard links to pages the collection already has: the author and
    # publisher routes, and the category filter. Every subject is returned with
    # its label, derived by the same rule the filter uses, so the links and the
    # filter cannot disagree.
    subjects = subjects_for_book(book)
    book["subjects"] = [{**subject, "label": category_label(subject["main"])} for subject in subjects]
    book["bisac_category_label"] = category_label_for_book(book)
    # The page shows the binding a value names, not the raw stored value: old
    # rows carry media types and language codes that are not bindings at all.
    book["physical_format_label"] = normalise_physical_format(book.get("physical_format"))
    if book.get("publisher"):
        book["publisher_slug"] = publisher_slug(book["publisher"])

    return jsonify(book)


@books_bp.route("/api/books/<int:book_id>/edit", methods=["POST"])
@authorisation_required
@csrf_protect
def api_update_book(book_id: int):
    """Update an existing book's details from a JSON payload."""
    storage = get_storage()
    data = request.get_json(silent=True) or {}

    # An edit states both fields, so a title is stored as typed: a reader who
    # clears the subtitle can keep "Foo Bar: Baz" whole and undo a wrong split.
    # Only a title that still carries the subtitle submitted beside it is
    # reduced, so no surface reads the subtitle twice.
    title, subtitle = normalise_title_pair(data.get("title"), data.get("subtitle"), infer_subtitle=False)
    authors = [name[:200] for name in _payload_authors(data)]
    author_parts, author_parts_error = _payload_author_parts(data, authors)
    if author_parts_error:
        return jsonify({"error": author_parts_error}), 400

    if not title or not authors:
        return jsonify({"error": "title and at least one author are required"}), 400

    isbn13 = str(data.get("isbn13", "") or "").strip().replace("-", "")
    if not isbn13:
        # A Book is identified by its ISBN: clearing it would leave a row keyed
        # on the empty string, which reads as a second copy of the real Book.
        return jsonify({"error": "isbn is required"}), 400
    if not is_valid_isbn13(isbn13) and not (is_test_mode() and isbn13 == TEST_ISBN):
        return jsonify({"error": "Invalid ISBN-13"}), 400

    publication_year = None
    year_str = str(data.get("publication_year", "") or "").strip()
    if year_str:
        try:
            publication_year = int(year_str)
        except ValueError:
            pass

    # A blank format from the form is a clear, not an absent field: the reader
    # chose "Not recorded" and the stored binding must go. Presence of the key
    # is what tells the two apart.
    physical_format_provided = "physical_format" in data

    try:
        storage.update_book(
            book_id=book_id,
            isbn13=isbn13,
            title=title[:300],
            subtitle=(subtitle[:300] if subtitle else None),
            authors=authors,
            author_parts=author_parts,
            publication_year=publication_year,
            thumbnail_url=(str(data.get("thumbnail_url", "") or "").strip() or None),
            publisher=(str(data.get("publisher", "") or "").strip() or None),
            description=(str(data.get("description", "") or "").strip() or None),
            series=(str(data.get("series", "") or "").strip() or None),
            bisac_category=(str(data.get("bisac_category", "") or "").strip() or None),
            physical_format=(str(data.get("physical_format", "") or "").strip() or None),
            physical_format_provided=physical_format_provided,
            cover_url=(str(data.get("cover_url", "") or "").strip() or None),
        )
        current_app.logger.info(f"BOOK_UPDATED (API): book_id={book_id}")
        return jsonify({"success": True})
    except Exception as exc:
        current_app.logger.error(f"api_update_book: failed for book_id={book_id}: {exc}")
        return jsonify({"error": "Failed to update book"}), 500


@books_bp.route("/api/books/<int:book_id>/delete", methods=["POST"])
@authorisation_required
@csrf_protect
def api_delete_book(book_id: int):
    """Delete a book by ID."""
    storage = get_storage()
    success = storage.delete_book(book_id)
    if not success:
        return jsonify({"error": "Book not found"}), 404
    current_app.logger.info(f"BOOK_DELETED (API): book_id={book_id}")
    return jsonify({"success": True})


@books_bp.route("/api/books/search", methods=["GET"])
@authorisation_required
def api_search_books():
    """Search books and return JSON results."""
    storage = get_storage()
    query = request.args.get("q", "").strip()
    if not query:
        return jsonify({"books": [], "search_query": ""})

    try:
        all_records = storage.get_readings()
        books = with_current_reading(with_reading_status(storage.search(query), all_records), all_records)
        return jsonify({"books": books, "search_query": query})
    except Exception as exc:
        current_app.logger.error(f"api_search_books: search failed: {exc}")
        return jsonify({"error": "Search failed"}), 500


@books_bp.route("/api/books/lookup", methods=["GET"])
@authorisation_required
def api_lookup_isbn():
    """Look up a book by ISBN without storing it."""
    isbn = request.args.get("isbn", "").strip()
    if not isbn:
        return jsonify({"error": "isbn query parameter is required"}), 400

    if is_test_mode() and isbn == TEST_ISBN:
        return jsonify(
            {
                "title": "Test Book",
                "author": "Test Author",
                "isbn13": TEST_ISBN,
            }
        )

    from book_lamp.services.book_lookup import lookup_book_by_isbn13

    try:
        data = lookup_book_by_isbn13(isbn)
        if data:
            # The form edits publication_year, but the metadata services report a
            # free-text publish_date; expose the parsed year so it can prefill.
            if data.get("publication_year") is None:
                data["publication_year"] = parse_publication_year(data.get("publish_date"))
        return jsonify(data)
    except Exception as exc:
        current_app.logger.error(f"api_lookup_isbn: lookup failed for {isbn}: {exc}")
        return jsonify({"error": "Lookup failed"}), 502


@books_bp.route("/api/books/matches", methods=["GET"])
@authorisation_required
def api_book_matches():
    """Find candidate Books by title and author, each with an ISBN.

    A reader who knows a title and an author but not the ISBN is one lookup away
    from the field, not missing it: answering with the matching editions lets
    the Add Book form fill the ISBN in from what they do know.
    """
    title = request.args.get("title", "").strip()
    author = request.args.get("author", "").strip()
    if not title:
        return jsonify({"error": "title query parameter is required"}), 400

    from book_lamp.services.book_lookup import search_books_by_title_author

    try:
        books = search_books_by_title_author(title, author)
    except Exception as exc:
        current_app.logger.error(f"api_book_matches: search failed for title='{title}', author='{author}': {exc}")
        return jsonify({"error": "Lookup failed"}), 502

    return jsonify({"books": books})


@books_bp.route("/api/books/discover", methods=["GET"])
@authorisation_required
def api_discover_books():
    """Find candidate Books by title or author, excluding Books already logged.

    The answer is what the Add a Book page shows when the reader is looking for
    something they do not own yet. A candidate already in the collection is not
    a candidate — the existing Book is the one to queue — so those are dropped
    by ISBN. The create endpoint de-duplicates again for a result that arrived
    before another tab added the same Book.
    """
    query = request.args.get("q", "").strip()
    if not query:
        return jsonify({"error": "q query parameter is required"}), 400

    storage = get_storage()
    owned_isbns = {
        normalize_isbn(str(book.get("isbn13") or "")) for book in storage.get_all_books() if book.get("isbn13")
    }

    from book_lamp.services.book_lookup import BookSearchUnavailable, search_books

    try:
        books = search_books(query)
    except BookSearchUnavailable:
        current_app.logger.warning(f"api_discover_books: every provider failed for '{query}'")
        return jsonify({"error": "Book search is unavailable right now"}), 502
    except Exception:
        current_app.logger.exception(f"api_discover_books: search failed for '{query}'")
        return jsonify({"error": "Book search failed"}), 502

    candidates = [b for b in books if normalize_isbn(str(b.get("isbn13") or "")) not in owned_isbns]
    return jsonify({"books": candidates, "query": query})


@books_bp.route("/api/books/fetch-covers", methods=["POST"])
@authorisation_required
@csrf_protect
def api_fill_missing_covers():
    """Queue a job that fills in covers for the Books that have none.

    An empty or absent ``book_ids`` means the whole collection. Books that
    already have a cover are never considered, whatever the request names.
    """
    payload = request.get_json(silent=True) or {}
    raw_ids = payload.get("book_ids") or []
    if not isinstance(raw_ids, list):
        return jsonify({"error": "book_ids must be a list"}), 400
    try:
        book_ids = [int(value) for value in raw_ids]
    except (TypeError, ValueError):
        return jsonify({"error": "book_ids must be integers"}), 400

    job_queue = get_job_queue()
    job_id = job_queue.submit_job(
        "fill_missing_covers",
        _background_fill_missing_covers,
        book_ids,
        session["user_id"],
    )
    return jsonify({"job_id": job_id})

"""Tests for the JSON API routes added in improvement #2.

Each test exercises a new /api/* endpoint that the React SPA calls.
All tests use TEST_MODE=1 so no real PostgreSQL connection is required.
"""

import csv
import io
import json
from unittest.mock import patch

import pytest

from book_lamp.app import get_storage

# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------


def _json(resp):
    """Decode a Flask test response as JSON."""
    return json.loads(resp.data)


# ---------------------------------------------------------------------------
# Data export
# ---------------------------------------------------------------------------


def test_api_export_csv_includes_books_readings_and_reading_list(authenticated_client):
    """The authenticated CSV export contains catalogue, history, and list data."""
    storage = get_storage()
    book = storage.add_book(
        isbn13="9780306406157",
        title="Exported Book",
        authors=["Jane Doe, John Smith"],
        publication_year=2020,
        publisher="Example Press",
        description="A book for export",
        series="Example Series",
        bisac_category="FICTION / General",
        language="eng",
        page_count=240,
        physical_format="Paperback",
        edition="2nd",
        thumbnail_url="https://example.com/thumb.jpg",
        cover_url="https://example.com/cover.jpg",
    )
    storage.add_reading(book["id"], "Completed", "2024-01-01", "2024-01-10", 5)
    storage.add_reading(book["id"], "In Progress", "2025-02-03")
    queued = storage.add_book(isbn13="9780306406158", title="Queued Book", authors=["An Author"])
    storage.add_to_reading_list(queued["id"])

    response = authenticated_client.get("/api/export/csv")

    assert response.status_code == 200
    assert response.mimetype == "text/csv"
    assert response.headers["Content-Disposition"] == "attachment; filename=book-lamp-export.csv"
    assert response.headers["Cache-Control"] == "private, no-store"
    assert response.data.startswith(b"\xef\xbb\xbf")

    rows = list(csv.DictReader(io.StringIO(response.data.decode("utf-8-sig"))))
    exported = [row for row in rows if row["Title"] == "Exported Book"]
    assert len(exported) == 2
    completed = next(row for row in exported if row["Reading status"] == "Completed")
    in_progress = next(row for row in exported if row["Reading status"] == "In Progress")
    assert completed["ISBN-13"] == "9780306406157"
    assert completed["Author"] == "Jane Doe, John Smith"
    assert completed["Description"] == "A book for export"
    assert completed["Start date"] == "2024-01-01"
    assert completed["Rating"] == "5"
    assert completed["On reading list"] == "No"
    assert in_progress["End date"] == ""
    queued_row = next(row for row in rows if row["Title"] == "Queued Book")
    assert queued_row["Reading status"] == ""
    assert queued_row["On reading list"] == "Yes"
    assert queued_row["Reading list position"] == "1"


def test_api_export_csv_escapes_spreadsheet_formulas(authenticated_client):
    """Exported user-controlled text cannot execute as a spreadsheet formula."""
    storage = get_storage()
    storage.add_book(isbn13="9780306406157", title='=HYPERLINK("https://example.com")', authors=["+SUM(1,1)"])

    response = authenticated_client.get("/api/export/csv")
    rows = list(csv.DictReader(io.StringIO(response.data.decode("utf-8-sig"))))

    assert rows[0]["Title"] == '\'=HYPERLINK("https://example.com")'
    assert rows[0]["Author"] == "'+SUM(1,1)"


def test_api_export_csv_requires_authentication(client, monkeypatch):
    """CSV export does not expose a reader's data to anonymous requests."""
    monkeypatch.setattr("book_lamp.middleware.auth.is_test_mode", lambda: False)
    response = client.get("/api/export/csv")

    assert response.status_code == 401
    assert response.json == {"error": "Unauthorized"}


def test_api_export_csv_keeps_one_full_title_column(authenticated_client):
    """The export's shape does not change: the subtitle joins the title."""
    storage = get_storage()
    storage.add_book(
        isbn13="9780241181346",
        title="The Spy and the Traitor",
        subtitle="The Greatest Espionage Story of the Cold War",
        authors=["Ben Macintyre"],
    )

    response = authenticated_client.get("/api/export/csv")
    rows = list(csv.DictReader(io.StringIO(response.data.decode("utf-8-sig"))))

    assert rows[0]["Title"] == "The Spy and the Traitor: The Greatest Espionage Story of the Cold War"
    assert "Subtitle" not in rows[0]


# ---------------------------------------------------------------------------
# Books – create
# ---------------------------------------------------------------------------


def test_api_create_book_manual_entry(authenticated_client):
    """POST /api/books with an ISBN plus title and author returns 201."""
    resp = authenticated_client.post(
        "/api/books",
        json={"title": "My New Book", "author": "Some Author", "isbn": "9780141439600"},
    )
    assert resp.status_code == 201
    body = _json(resp)
    assert body["title"] == "My New Book"
    assert body["author"] == "Some Author"


def test_api_create_book_upgrades_isbn10(authenticated_client):
    """POST /api/books with an ISBN-10 stores the equivalent ISBN-13."""
    resp = authenticated_client.post(
        "/api/books",
        json={"title": "Ten Digit", "author": "Someone", "isbn": "0143127741"},
    )
    assert resp.status_code == 201
    assert resp.get_json()["isbn13"] == "9780143127741"
    assert get_storage().get_book_by_isbn("9780143127741") is not None


def test_api_create_book_isbn_test_mode(authenticated_client):
    """POST /api/books with the special TEST_ISBN returns the test book."""
    resp = authenticated_client.post(
        "/api/books",
        json={"isbn": "9780000000000"},
    )
    assert resp.status_code == 201
    body = _json(resp)
    assert body["title"] == "Test Book"


def test_api_create_book_missing_isbn_and_title(authenticated_client):
    """POST /api/books with neither isbn nor title+author returns 400."""
    resp = authenticated_client.post("/api/books", json={})
    assert resp.status_code == 400


def test_api_create_book_without_isbn_is_rejected(authenticated_client):
    """POST /api/books with a title and author but no ISBN creates nothing.

    A Book is identified by its ISBN: storage upserts on it, so an ISBN-less
    Book would overwrite the ISBN-less Book created before it.
    """
    storage = get_storage()

    resp = authenticated_client.post(
        "/api/books",
        json={"title": "No ISBN", "author": "Nobody"},
    )

    assert resp.status_code == 400
    assert _json(resp)["error"] == "isbn is required"
    assert storage.get_all_books() == []


def test_api_create_book_takes_authors_as_a_list(authenticated_client):
    """A payload that names the Authors as a list keeps them apart."""
    resp = authenticated_client.post(
        "/api/books",
        json={
            "isbn": "9780060853983",
            "title": "Good Omens",
            "authors": ["Neil Gaiman", "Terry Pratchett"],
        },
    )

    assert resp.status_code == 201
    body = _json(resp)
    assert body["authors"] == ["Neil Gaiman", "Terry Pratchett"]
    assert body["author"] == "Neil Gaiman, Terry Pratchett"


def test_api_create_book_credits_one_author_once(authenticated_client):
    """A provider that names the same person twice must not double the credit.

    Production stored `Graham Swift, Graham Swift` as one Author's name; the
    write now folds the repeat away, and by case as well as by exact spelling.
    """
    resp = authenticated_client.post(
        "/api/books",
        json={
            "isbn": "9781471171376",
            "title": "Wish You Were Here",
            "authors": ["Graham Swift", "Graham Swift"],
        },
    )
    assert resp.status_code == 201
    assert _json(resp)["authors"] == ["Graham Swift"]

    resp = authenticated_client.post(
        "/api/books",
        json={
            "isbn": "9781471171377",
            "title": "The Light of Day",
            "authors": ["Tristan gooley", "Tristan  Gooley", "Terry Pratchett"],
        },
    )
    assert resp.status_code == 201
    assert _json(resp)["authors"] == ["Tristan gooley", "Terry Pratchett"]


def test_api_create_book_refuses_a_title_with_no_author(authenticated_client):
    """At least one Author is an invariant, not something the lookup can supply."""
    resp = authenticated_client.post(
        "/api/books",
        json={"isbn": "9780060853984", "title": "Nobody Wrote This", "authors": []},
    )

    assert resp.status_code == 400
    assert _json(resp)["error"] == "at least one author is required"
    assert get_storage().get_all_books() == []


def test_api_create_book_deduplication(authenticated_client):
    """POST /api/books for an existing ISBN returns 200 with existing book."""
    storage = get_storage()
    storage.add_book(isbn13="9780306406157", title="Existing", authors=["Author"])

    resp = authenticated_client.post(
        "/api/books",
        json={"isbn": "9780306406157"},
    )
    assert resp.status_code == 200
    body = _json(resp)
    assert body["title"] == "Existing"


def test_api_create_book_queues_the_new_book(authenticated_client):
    """Creating a Book puts it in the reading list, in the same request."""
    resp = authenticated_client.post(
        "/api/books",
        json={"title": "Added", "author": "Some Author", "isbn": "9780141439600"},
    )

    assert resp.status_code == 201
    body = _json(resp)
    assert [item["book_id"] for item in get_storage().get_reading_list()] == [body["id"]]


def test_api_create_book_queues_an_isbn_the_reader_already_has(authenticated_client):
    """Books are shared, so a Book the reader already has is queued too."""
    storage = get_storage()
    book = storage.add_book(isbn13="9780306406157", title="Existing", authors=["Author"])

    resp = authenticated_client.post("/api/books", json={"isbn": "9780306406157"})

    assert resp.status_code == 200
    assert _json(resp)["id"] == book["id"]
    assert [item["book_id"] for item in storage.get_reading_list()] == [book["id"]]


# ---------------------------------------------------------------------------
# Books – update
# ---------------------------------------------------------------------------


def test_api_update_book_success(authenticated_client):
    """POST /api/books/<id>/edit updates the book and returns success."""
    storage = get_storage()
    book = storage.add_book(isbn13="111", title="Old Title", authors=["Old Author"])

    resp = authenticated_client.post(
        f"/api/books/{book['id']}/edit",
        json={"title": "New Title", "author": "New Author", "isbn13": "9780306406157"},
    )
    assert resp.status_code == 200
    assert _json(resp) == {"success": True}

    updated = storage.get_book_by_id(book["id"])
    assert updated["title"] == "New Title"


def test_api_update_book_normalises_a_title_that_carries_its_subtitle(authenticated_client):
    """A Book edited during the deploy is saved as its parts, not doubled.

    The previous instance writes the combined title while 0011 lands, and its
    edit form sends that title beside the stored subtitle. Saving must store
    the two fields apart again, or the page shows the subtitle twice.
    """
    storage = get_storage()
    book = storage.add_book(isbn13="557", title="Piranesi", subtitle="A Novel", authors=["Susanna Clarke"])

    resp = authenticated_client.post(
        f"/api/books/{book['id']}/edit",
        json={
            "title": "Piranesi: A Novel",
            "subtitle": "A Novel",
            "author": "Susanna Clarke",
            "isbn13": "9780306406157",
        },
    )

    assert resp.status_code == 200
    updated = storage.get_book_by_id(book["id"])
    assert updated["title"] == "Piranesi"
    assert updated["subtitle"] == "A Novel"


def test_api_update_book_stores_a_title_a_reader_meant_whole(authenticated_client):
    """An edit can undo a split: clearing the subtitle keeps the title whole."""
    storage = get_storage()
    book = storage.add_book(isbn13="558", title="Foo Bar", subtitle="Baz", authors=["An Author"])

    resp = authenticated_client.post(
        f"/api/books/{book['id']}/edit",
        json={
            "title": "Foo Bar: Baz",
            "subtitle": "",
            "author": "An Author",
            "isbn13": "9780306406157",
        },
    )

    assert resp.status_code == 200
    updated = storage.get_book_by_id(book["id"])
    assert updated["title"] == "Foo Bar: Baz"
    assert not updated["subtitle"]


def test_api_update_book_keeps_the_names_it_is_given(authenticated_client):
    """An edit that carries the list replaces the Authors with exactly those."""
    storage = get_storage()
    book = storage.add_book(
        isbn13="555",
        title="Good Omens",
        authors=["Neil Gaiman", "Terry Pratchett"],
    )

    resp = authenticated_client.post(
        f"/api/books/{book['id']}/edit",
        json={
            "title": "Good Omens",
            "isbn13": "9780306406157",
            "author": "Neil Gaiman, Terry Pratchett",
            "authors": ["Neil Gaiman", "Terry Pratchett"],
        },
    )

    assert resp.status_code == 200
    assert storage.get_book_by_id(book["id"])["authors"] == ["Neil Gaiman", "Terry Pratchett"]


def test_api_update_book_reads_a_new_author_string(authenticated_client):
    """A typed author field is text that lists names, so it is read once."""
    storage = get_storage()
    book = storage.add_book(isbn13="556", title="T", authors=["Old Name"])

    resp = authenticated_client.post(
        f"/api/books/{book['id']}/edit",
        json={"title": "T", "author": "Gaiman; Pratchett", "isbn13": "9780306406157"},
    )

    assert resp.status_code == 200
    assert storage.get_book_by_id(book["id"])["authors"] == ["Gaiman", "Pratchett"]


def test_api_update_book_refuses_a_book_with_no_authors(authenticated_client):
    """An edit cannot leave a Book with nobody credited."""
    storage = get_storage()
    book = storage.add_book(isbn13="557", title="T", authors=["An Author"])

    resp = authenticated_client.post(
        f"/api/books/{book['id']}/edit",
        json={"title": "T", "authors": [], "isbn13": "9780306406157"},
    )

    assert resp.status_code == 400
    assert storage.get_book_by_id(book["id"])["authors"] == ["An Author"]


def test_api_update_book_rewrites_the_category_pair(authenticated_client):
    """A new category from the edit form brings its major and sub with it.

    The form sends the full category and nothing else, so the pair is derived
    from it rather than left behind on the category being replaced (ADR-0002).
    """
    storage = get_storage()
    book = storage.add_book(
        isbn13="444",
        title="T",
        authors=["A"],
        bisac_category="HISTORY / Ancient / General",
        bisac_main_category="HISTORY",
        bisac_sub_category="Ancient / General",
    )

    resp = authenticated_client.post(
        f"/api/books/{book['id']}/edit",
        json={"title": "T", "author": "A", "isbn13": "9780306406157", "bisac_category": "FICTION / Literary"},
    )
    assert resp.status_code == 200

    updated = storage.get_book_by_id(book["id"])
    assert updated["bisac_category"] == "FICTION / Literary"
    assert updated["bisac_main_category"] == "FICTION"
    assert updated["bisac_sub_category"] == "Literary"


def test_api_update_book_missing_fields(authenticated_client):
    """POST /api/books/<id>/edit without title+author returns 400."""
    storage = get_storage()
    book = storage.add_book(isbn13="222", title="T", authors=["A"])

    resp = authenticated_client.post(
        f"/api/books/{book['id']}/edit",
        json={"title": "", "isbn13": "9780306406157"},
    )
    assert resp.status_code == 400


def test_api_update_book_invalid_isbn(authenticated_client):
    """POST /api/books/<id>/edit with a bad ISBN-13 returns 400."""
    storage = get_storage()
    book = storage.add_book(isbn13="333", title="T", authors=["A"])

    resp = authenticated_client.post(
        f"/api/books/{book['id']}/edit",
        json={"title": "T", "author": "A", "isbn13": "000"},
    )
    assert resp.status_code == 400


def test_api_update_book_refuses_an_edit_without_an_isbn(authenticated_client):
    """An edit cannot clear a Book's ISBN: a Book is identified by it."""
    storage = get_storage()
    book = storage.add_book(isbn13="9780306406157", title="T", authors=["A"])

    resp = authenticated_client.post(
        f"/api/books/{book['id']}/edit",
        json={"title": "New Title", "author": "A"},
    )

    assert resp.status_code == 400
    assert _json(resp)["error"] == "isbn is required"
    assert storage.get_book_by_id(book["id"])["title"] == "T"


# ---------------------------------------------------------------------------
# Books – delete
# ---------------------------------------------------------------------------


def test_api_delete_book_success(authenticated_client):
    """POST /api/books/<id>/delete removes the book and returns success."""
    storage = get_storage()
    book = storage.add_book(isbn13="444", title="To Delete", authors=["A"])
    book_id = book["id"]

    resp = authenticated_client.post(f"/api/books/{book_id}/delete")
    assert resp.status_code == 200
    assert _json(resp) == {"success": True}
    assert storage.get_book_by_id(book_id) is None


def test_api_delete_book_not_found(authenticated_client):
    """POST /api/books/<id>/delete for a missing book returns 404."""
    resp = authenticated_client.post("/api/books/99999/delete")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# Books – search
# ---------------------------------------------------------------------------


def test_api_search_books_empty_query(authenticated_client):
    """GET /api/books/search with no query returns empty list."""
    resp = authenticated_client.get("/api/books/search")
    assert resp.status_code == 200
    body = _json(resp)
    assert body["books"] == []


def test_api_search_books_with_results(authenticated_client):
    """GET /api/books/search?q=... returns matching books."""
    storage = get_storage()
    b = storage.add_book(isbn13="555", title="Searchable Title", authors=["An Author"])
    storage.add_reading(b["id"], "Completed", "2024-01-01", "2024-01-15", 4)

    resp = authenticated_client.get("/api/books/search?q=Searchable")
    assert resp.status_code == 200
    body = _json(resp)
    assert any(bk["title"] == "Searchable Title" for bk in body["books"])


def test_api_search_finds_a_split_title_by_its_old_combined_name(authenticated_client):
    """A reader typing ``Piranesi: A Novel`` finds the Book stored as two parts.

    The split leaves neither field holding the separator, so the colon in the
    query must not become a token no stored part can match.
    """
    storage = get_storage()
    book = storage.add_book(
        isbn13="9781635575637",
        title="Piranesi",
        subtitle="A Novel",
        authors=["Susanna Clarke"],
    )
    storage.add_reading(book["id"], "Completed", "2024-01-01", "2024-01-15")

    resp = authenticated_client.get("/api/books/search?q=Piranesi%3A+A+Novel")

    assert resp.status_code == 200
    assert [b["title"] for b in _json(resp)["books"]] == ["Piranesi"]


# ---------------------------------------------------------------------------
# Books – ISBN lookup
# ---------------------------------------------------------------------------


def test_api_lookup_isbn_test_mode(authenticated_client):
    """GET /api/books/lookup?isbn=TEST_ISBN returns test book data."""
    resp = authenticated_client.get("/api/books/lookup?isbn=9780000000000")
    assert resp.status_code == 200
    body = _json(resp)
    assert body["title"] == "Test Book"


def test_api_lookup_isbn_missing_param(authenticated_client):
    """GET /api/books/lookup without isbn returns 400."""
    resp = authenticated_client.get("/api/books/lookup")
    assert resp.status_code == 400


@patch("book_lamp.services.book_lookup.lookup_book_by_isbn13")
def test_api_lookup_isbn_adds_publication_year(mock_lookup, authenticated_client):
    """The lookup response exposes publication_year parsed from publish_date."""
    mock_lookup.return_value = {
        "isbn13": "9780306406157",
        "title": "Example Book",
        "author": "Jane Doe",
        "publish_date": "Sep 08, 2015",
    }

    resp = authenticated_client.get("/api/books/lookup?isbn=9780306406157")

    assert resp.status_code == 200
    body = _json(resp)
    assert body["publication_year"] == 2015
    assert body["title"] == "Example Book"


# ---------------------------------------------------------------------------
# Readings – create
# ---------------------------------------------------------------------------


def test_api_create_reading_success(authenticated_client):
    """POST /api/books/<id>/readings creates a record and returns 201."""
    storage = get_storage()
    book = storage.add_book(isbn13="666", title="Book", authors=["Author"])

    resp = authenticated_client.post(
        f"/api/books/{book['id']}/readings",
        json={
            "status": "Completed",
            "start_date": "2024-01-01",
            "end_date": "2024-01-10",
            "rating": 4,
        },
    )
    assert resp.status_code == 201
    body = _json(resp)
    assert body["status"] == "Completed"


def test_api_create_reading_missing_fields(authenticated_client):
    """POST /api/books/<id>/readings without required fields returns 400."""
    storage = get_storage()
    book = storage.add_book(isbn13="777", title="B", authors=["A"])

    resp = authenticated_client.post(
        f"/api/books/{book['id']}/readings",
        json={"status": "Completed"},  # missing start_date
    )
    assert resp.status_code == 400


@pytest.mark.parametrize("status", ["Completed", "Abandoned"])
def test_api_create_reading_ended_without_an_end_date(authenticated_client, status):
    """A status that ends a Reading is refused when it carries no end date."""
    storage = get_storage()
    book = storage.add_book(isbn13="778", title="B", authors=["A"])

    resp = authenticated_client.post(
        f"/api/books/{book['id']}/readings",
        json={"status": status, "start_date": "2024-01-01"},
    )

    assert resp.status_code == 400
    assert "end date" in _json(resp)["error"]


def test_api_create_reading_in_progress_needs_no_end_date(authenticated_client):
    """An open Reading is writable without an end date."""
    storage = get_storage()
    book = storage.add_book(isbn13="779", title="B", authors=["A"])

    resp = authenticated_client.post(
        f"/api/books/{book['id']}/readings",
        json={"status": "In Progress", "start_date": "2024-01-01"},
    )

    assert resp.status_code == 201


def test_api_create_reading_refuses_a_second_open_one_on_the_same_date(authenticated_client):
    """Two open Readings on one day share a day, so the second is refused."""
    storage = get_storage()
    book = storage.add_book(isbn13="782", title="B", authors=["A"])

    payload = {"status": "In Progress", "start_date": "2024-01-01"}
    first = authenticated_client.post(f"/api/books/{book['id']}/readings", json=payload)
    second = authenticated_client.post(f"/api/books/{book['id']}/readings", json=payload)

    assert first.status_code == 201
    assert second.status_code == 400
    assert _json(second)["error"] == (
        "a Reading cannot overlap another Reading of the same Book. "
        "End that Reading, edit it, or choose dates that do not overlap"
    )

    records = storage.get_readings(book_id=book["id"])
    assert len(records) == 1


# ---------------------------------------------------------------------------
# Readings – update
# ---------------------------------------------------------------------------


def test_api_create_reading_refuses_an_overlapping_one(authenticated_client):
    """A Reading before an open one is fine; one that reaches into it is not."""
    storage = get_storage()
    book = storage.add_book(isbn13="783", title="B", authors=["A"])
    storage.add_reading(book["id"], "In Progress", "2024-02-01")

    resp = authenticated_client.post(
        f"/api/books/{book['id']}/readings",
        json={"status": "Completed", "start_date": "2024-01-01", "end_date": "2024-02-01"},
    )

    assert resp.status_code == 400
    assert "overlap" in _json(resp)["error"]
    assert len(storage.get_readings(book_id=book["id"])) == 1


def test_api_create_reading_allows_one_before_an_open_reading(authenticated_client):
    storage = get_storage()
    book = storage.add_book(isbn13="784", title="B", authors=["A"])
    storage.add_reading(book["id"], "In Progress", "2024-02-01")

    resp = authenticated_client.post(
        f"/api/books/{book['id']}/readings",
        json={"status": "Abandoned", "start_date": "2024-01-01", "end_date": "2024-01-31"},
    )

    assert resp.status_code == 201


def test_api_create_reading_refuses_an_end_date_on_an_open_one(authenticated_client):
    """An In Progress Reading is open, so it has no end date to give."""
    storage = get_storage()
    book = storage.add_book(isbn13="785", title="B", authors=["A"])

    resp = authenticated_client.post(
        f"/api/books/{book['id']}/readings",
        json={"status": "In Progress", "start_date": "2024-01-01", "end_date": "2024-01-02"},
    )

    assert resp.status_code == 400
    assert "In Progress" in _json(resp)["error"]


def test_api_start_reading_refuses_when_another_reading_is_open(authenticated_client):
    """A refused start leaves the queue untouched; nothing is half-started."""
    storage = get_storage()
    book = storage.add_book(isbn13="786", title="B", authors=["A"])
    other = storage.add_book(isbn13="787", title="Other", authors=["A"])
    storage.add_reading(book["id"], "In Progress", "2024-01-01")
    storage.add_to_reading_list(other["id"])

    resp = authenticated_client.post(f"/api/books/{book['id']}/start-reading")

    assert resp.status_code == 400
    assert "overlap" in _json(resp)["error"]
    assert [item["book_id"] for item in storage.get_reading_list()] == [other["id"]]


def test_api_update_reading_success(authenticated_client):
    """POST /api/readings/<id>/edit updates and returns success."""
    storage = get_storage()
    book = storage.add_book(isbn13="888", title="B", authors=["A"])
    record = storage.add_reading(book["id"], "In Progress", "2024-01-01")

    resp = authenticated_client.post(
        f"/api/readings/{record['id']}/edit",
        json={
            "status": "Completed",
            "start_date": "2024-01-01",
            "end_date": "2024-01-15",
            "rating": 5,
        },
    )
    assert resp.status_code == 200
    assert _json(resp) == {"success": True}


def test_api_update_reading_refuses_one_that_would_overlap(authenticated_client):
    storage = get_storage()
    book = storage.add_book(isbn13="787", title="B", authors=["A"])
    storage.add_reading(book["id"], "Completed", "2024-01-01", "2024-01-10")
    later = storage.add_reading(book["id"], "Completed", "2024-01-11", "2024-01-20")

    resp = authenticated_client.post(
        f"/api/readings/{later['id']}/edit",
        json={"status": "Completed", "start_date": "2024-01-05", "end_date": "2024-01-15"},
    )

    assert resp.status_code == 400
    assert "overlap" in _json(resp)["error"]


def test_api_update_reading_refuses_completed_without_an_end_date(authenticated_client):
    """Ending a Reading through the edit route is refused without an end date."""
    storage = get_storage()
    book = storage.add_book(isbn13="781", title="B", authors=["A"])
    record = storage.add_reading(book["id"], "In Progress", "2024-01-01")

    resp = authenticated_client.post(
        f"/api/readings/{record['id']}/edit",
        json={"status": "Completed", "start_date": "2024-01-01"},
    )

    assert resp.status_code == 400
    assert "end date" in _json(resp)["error"]


# ---------------------------------------------------------------------------
# Readings – delete
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("status", ["In Progress", "Abandoned"])
def test_api_create_reading_refuses_a_rating_before_completed(authenticated_client, status):
    """A rating is a verdict on a finished Reading, so an open one and an
    abandoned one cannot carry it."""
    storage = get_storage()
    book = storage.add_book(isbn13="783", title="B", authors=["A"])
    payload = {"status": status, "start_date": "2024-01-01", "rating": 5}
    if status == "Abandoned":
        payload["end_date"] = "2024-01-10"

    resp = authenticated_client.post(f"/api/books/{book['id']}/readings", json=payload)

    assert resp.status_code == 400
    assert "rating" in _json(resp)["error"]
    assert storage.get_readings(book_id=book["id"]) == []


def test_api_update_reading_refuses_a_rating_before_completed(authenticated_client):
    """An edit cannot give an open Reading a score."""
    storage = get_storage()
    book = storage.add_book(isbn13="784", title="B", authors=["A"])
    record = storage.add_reading(book["id"], "In Progress", "2024-01-01")

    resp = authenticated_client.post(
        f"/api/readings/{record['id']}/edit",
        json={"status": "Abandoned", "start_date": "2024-01-01", "end_date": "2024-01-10", "rating": 4},
    )

    assert resp.status_code == 400
    assert "rating" in _json(resp)["error"]
    stored = storage.get_readings(book_id=book["id"])[0]
    assert stored["status"] == "In Progress"
    assert stored["rating"] == 0


def test_api_delete_reading_success(authenticated_client):
    """POST /api/readings/<id>/delete removes the record."""
    storage = get_storage()
    book = storage.add_book(isbn13="999", title="B", authors=["A"])
    record = storage.add_reading(book["id"], "In Progress", "2024-01-01")

    resp = authenticated_client.post(f"/api/readings/{record['id']}/delete")
    assert resp.status_code == 200
    assert _json(resp) == {"success": True}


def test_api_delete_reading_not_found(authenticated_client):
    """POST /api/readings/<id>/delete for missing record returns 404."""
    resp = authenticated_client.post("/api/readings/99999/delete")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# Reading list – reorder, remove, start-reading, add-to-reading-list
# ---------------------------------------------------------------------------


def test_api_reorder_reading_list(authenticated_client):
    """POST /api/reading-list/reorder accepts a JSON list of book IDs."""
    storage = get_storage()
    b1 = storage.add_book(isbn13="r1", title="B1", authors=["A"])
    b2 = storage.add_book(isbn13="r2", title="B2", authors=["A"])
    storage.add_to_reading_list(b1["id"])
    storage.add_to_reading_list(b2["id"])

    resp = authenticated_client.post(
        "/api/reading-list/reorder",
        json={"book_ids": [b2["id"], b1["id"]]},
    )
    assert resp.status_code == 200
    assert _json(resp) == {"success": True}


def test_api_remove_from_reading_list(authenticated_client):
    """POST /api/reading-list/remove/<id> removes the book and returns success."""
    storage = get_storage()
    book = storage.add_book(isbn13="rm1", title="B", authors=["A"])
    storage.add_to_reading_list(book["id"])

    resp = authenticated_client.post(f"/api/reading-list/remove/{book['id']}")
    assert resp.status_code == 200
    assert _json(resp) == {"success": True}


def test_api_start_reading(authenticated_client):
    """POST /api/books/<id>/start-reading moves a book to the reading log."""
    storage = get_storage()
    book = storage.add_book(isbn13="sr1", title="B", authors=["A"])
    storage.add_to_reading_list(book["id"])

    resp = authenticated_client.post(f"/api/books/{book['id']}/start-reading")
    assert resp.status_code == 200
    assert _json(resp) == {"success": True}


def test_api_add_to_reading_list(authenticated_client):
    """POST /api/books/<id>/add-to-reading-list adds a book to the reading list."""
    storage = get_storage()
    book = storage.add_book(isbn13="al1", title="B", authors=["A"])

    resp = authenticated_client.post(f"/api/books/{book['id']}/add-to-reading-list")
    assert resp.status_code == 200
    assert _json(resp) == {"success": True}

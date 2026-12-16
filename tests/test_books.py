from unittest.mock import patch

from book_lamp.app import get_storage, is_valid_isbn13, parse_publication_year


def test_isbn13_validation():
    assert is_valid_isbn13("9780306406157") is True  # known valid
    assert is_valid_isbn13("9780306406158") is False  # wrong checksum
    assert is_valid_isbn13("123") is False


def test_parse_publication_year():
    assert parse_publication_year("2001") == 2001
    assert parse_publication_year("July 2019") == 2019
    assert parse_publication_year(None) is None


@patch("book_lamp.services.book_lookup._lookup_google_books")
@patch("book_lamp.services.book_lookup._lookup_open_library")
def test_lookup_upgrades_isbn10_to_isbn13(mock_open_library, mock_google_books):
    """A 10-digit ISBN is upgraded to ISBN-13 before hitting the metadata APIs."""
    from book_lamp.services.book_lookup import lookup_book_by_isbn13

    mock_open_library.return_value = {
        "title": "Upgraded Book",
        "author": "Someone",
        "thumbnail_url": "https://covers.openlibrary.org/b/id/1-M.jpg",
    }
    mock_google_books.return_value = None

    result = lookup_book_by_isbn13("0143127741")

    assert mock_open_library.call_args[0][0] == "9780143127741"
    assert mock_google_books.call_args[0][0] == "9780143127741"
    assert result["isbn13"] == "9780143127741"
    assert result["title"] == "Upgraded Book"


@patch("book_lamp.services.book_lookup._get_session")
def test_add_book_success(mock_session_factory, authenticated_client):
    storage = get_storage()

    class MockResp:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {
                "ISBN:9780306406157": {
                    "title": "Example Book",
                    "authors": [{"name": "Jane Doe"}],
                    "publish_date": "2001",
                    "cover": {"medium": "https://covers.openlibrary.org/b/id/12345-M.jpg"},
                }
            }

    mock_session = mock_session_factory.return_value
    mock_session.get.return_value = MockResp()
    mock_session.head.return_value = MockResp()

    resp = authenticated_client.post("/api/books", json={"isbn": "9780306406157"})
    assert resp.status_code == 201
    assert resp.get_json()["title"] == "Example Book"

    book = storage.get_book_by_isbn("9780306406157")
    assert book["title"] == "Example Book"


def test_books_list_carries_each_books_current_reading(authenticated_client):
    """A Book card names its outcome without the page joining the Reading History."""
    storage = get_storage()
    book = storage.add_book(isbn13="9780306406157", title="Test Book", authors=["Test Author"])
    storage.add_reading(book["id"], "In Progress", "2024-05-01")

    resp = authenticated_client.get("/api/books")

    assert resp.status_code == 200
    [listed] = resp.get_json()["books"]
    assert listed["latest_status"] == "In Progress"
    assert listed["current_reading"]["start_date"] == "2024-05-01"
    assert listed["current_reading"]["end_date"] is None
    assert listed["reading_count"] == 1


def test_delete_book_success(authenticated_client):
    storage = get_storage()
    book = storage.add_book(isbn13="9780306406157", title="Test Book", authors=["Test Author"])
    book_id = book["id"]

    resp = authenticated_client.post(f"/api/books/{book_id}/delete")
    assert resp.status_code == 200
    assert storage.get_book_by_id(book_id) is None


def test_book_detail_carries_the_links_the_placard_needs(authenticated_client):
    """The detail payload supplies the label the filter uses and the publisher slug.

    The placard links to pages derived from a Book's metadata. The category
    link has to be the major label the collection filters by, derived here by
    the same function the filter uses, and the publisher link has to be the
    normalised slug the publisher page matches on.
    """
    storage = get_storage()
    book = storage.add_book(
        isbn13="9780441478125",
        title="The Left Hand of Darkness",
        authors=["Ursula K. Le Guin"],
        publisher="Harper & Row",
        bisac_category="Fiction / Science Fiction",
    )

    resp = authenticated_client.get(f"/api/books/{book['id']}")

    assert resp.status_code == 200
    data = resp.get_json()
    assert data["bisac_category"] == "Fiction / Science Fiction"
    assert data["bisac_category_label"] == "Fiction"
    assert data["publisher_slug"] == "harper-&-row"


def test_edit_book_success(authenticated_client):
    storage = get_storage()
    book = storage.add_book(isbn13="9780306406157", title="Original Title", authors=["Original Author"])

    updated_data = {
        "isbn13": "9780306406157",
        "title": "Updated Title",
        "author": "Updated Author",
        "publication_year": "2022",
    }
    resp = authenticated_client.post(f"/api/books/{book['id']}/edit", json=updated_data)
    assert resp.status_code == 200

    updated_book = storage.get_book_by_id(book["id"])
    assert updated_book["title"] == "Updated Title"


def test_create_stores_a_combined_title_as_two_parts(authenticated_client):
    """A reader-typed title is split once, at the write."""
    resp = authenticated_client.post(
        "/api/books",
        json={
            "isbn": "9780306406157",
            "title": "A History of England in 100 Places: From Stonehenge to the Gherkin",
            "author": "David Long",
        },
    )

    assert resp.status_code == 201
    body = resp.get_json()
    assert body["title"] == "A History of England in 100 Places"
    assert body["subtitle"] == "From Stonehenge to the Gherkin"

    stored = get_storage().get_book_by_isbn("9780306406157")
    assert stored["title"] == body["title"]
    assert stored["subtitle"] == body["subtitle"]


def test_re_adding_a_book_without_a_subtitle_keeps_the_stored_one(authenticated_client):
    """An add that carries no subtitle is not a reader clearing it.

    Postgres keeps the stored subtitle on an upsert, so the mock has to as well;
    otherwise mock-backed route tests cannot catch a regression here.
    """
    storage = get_storage()
    book = storage.add_book(
        isbn13="9781635575637",
        title="Piranesi",
        subtitle="A Novel",
        authors=["Susanna Clarke"],
    )

    storage.upsert_book(isbn13=book["isbn13"], title="Piranesi", authors=["Susanna Clarke"])

    assert storage.get_book_by_isbn(book["isbn13"])["subtitle"] == "A Novel"


def test_create_keeps_the_subtitle_the_provider_separated(authenticated_client):
    resp = authenticated_client.post(
        "/api/books",
        json={
            "isbn": "9780241181346",
            "title": "The Spy and the Traitor",
            "subtitle": "The Greatest Espionage Story of the Cold War",
            "author": "Ben Macintyre",
        },
    )

    assert resp.status_code == 201
    body = resp.get_json()
    assert body["title"] == "The Spy and the Traitor"
    assert body["subtitle"] == "The Greatest Espionage Story of the Cold War"


def test_edit_stores_a_corrected_subtitle(authenticated_client):
    storage = get_storage()
    book = storage.add_book(
        isbn13="9780306406157",
        title="The Spy and the Traitor",
        subtitle="A Novel",
        authors=["Ben Macintyre"],
    )

    resp = authenticated_client.post(
        f"/api/books/{book['id']}/edit",
        json={
            "isbn13": "9780306406157",
            "title": "The Spy and the Traitor",
            "subtitle": "The Greatest Espionage Story of the Cold War",
            "author": "Ben Macintyre",
        },
    )

    assert resp.status_code == 200
    stored = storage.get_book_by_id(book["id"])
    assert stored["title"] == "The Spy and the Traitor"
    assert stored["subtitle"] == "The Greatest Espionage Story of the Cold War"


def test_a_title_sort_orders_by_subtitle_when_the_main_titles_match():
    from book_lamp.utils.sorting import sort_books

    books = [
        {"title": "The Expanse", "subtitle": "Leviathan Wakes"},
        {"title": "The Expanse", "subtitle": "Abaddon's Gate"},
    ]

    ordered = sort_books(books, sort_by="title")

    assert [book["subtitle"] for book in ordered] == ["Abaddon's Gate", "Leviathan Wakes"]


def test_an_edit_can_state_an_authors_name_parts(authenticated_client):
    """The write path accepts the pair beside the name it belongs to."""
    storage = get_storage()
    book = storage.add_book(isbn13="9780306406157", title="Music", authors=["Ludwig van Beethoven"])

    resp = authenticated_client.post(
        f"/api/books/{book['id']}/edit",
        json={
            "isbn13": "9780306406157",
            "title": "Music",
            "authors": ["Ludwig van Beethoven"],
            "author_parts": [{"given_names": "Ludwig", "family_name": "van Beethoven"}],
        },
    )

    assert resp.status_code == 200
    assert storage.get_author_name_parts([book["id"]])[book["id"]] == [
        {"given_names": "Ludwig", "family_name": "van Beethoven"}
    ]


def test_an_edit_refuses_malformed_author_parts(authenticated_client):
    """The edge refuses parts that are not a parallel, composable list."""
    storage = get_storage()
    book = storage.add_book(isbn13="9780306406157", title="Music", authors=["Ludwig van Beethoven"])
    payload = {
        "isbn13": "9780306406157",
        "title": "Music",
        "authors": ["Ludwig van Beethoven"],
    }

    for parts, expected_error in (
        ({}, "author_parts must be a list parallel to authors"),
        ([], "author_parts must be a list parallel to authors"),
        ([42], "each author_parts entry must be an object or null"),
        ([{"given_names": "Ludwig"}], "given names and family name must be written together"),
        (
            [{"given_names": "Wolfgang", "family_name": "Beethoven"}],
            "the name parts do not read the Author's name 'Ludwig van Beethoven'",
        ),
    ):
        resp = authenticated_client.post(f"/api/books/{book['id']}/edit", json={**payload, "author_parts": parts})
        assert resp.status_code == 400, parts
        assert resp.get_json()["error"] == expected_error, parts


def test_an_empty_author_parts_entry_keeps_a_stored_correction(authenticated_client):
    """An empty entry is no statement, so it cannot undo a corrected pair."""
    storage = get_storage()
    book = storage.add_book(
        isbn13="9780306406157",
        title="Music",
        authors=["Ludwig van Beethoven"],
        author_parts=[{"given_names": "Ludwig", "family_name": "van Beethoven"}],
    )

    resp = authenticated_client.post(
        f"/api/books/{book['id']}/edit",
        json={
            "isbn13": "9780306406157",
            "title": "Music",
            "authors": ["Ludwig van Beethoven"],
            "author_parts": [{}],
        },
    )

    assert resp.status_code == 200
    assert storage.get_author_name_parts([book["id"]])[book["id"]] == [
        {"given_names": "Ludwig", "family_name": "van Beethoven"}
    ]


def test_a_repeated_credit_keeps_the_first_stated_name_parts():
    """The mock folds credits with their parts, exactly as Postgres does."""
    from book_lamp.services.mock_storage import MockStorage

    storage = MockStorage()
    book = storage.add_book(
        isbn13="313",
        title="Music",
        authors=["Ludwig van Beethoven", "Ludwig van Beethoven"],
        author_parts=[
            {"given_names": "Ludwig", "family_name": "van Beethoven"},
            {"given_names": "Ludwig van", "family_name": "Beethoven"},
        ],
    )

    assert storage.get_author_name_parts([book["id"]])[book["id"]] == [
        {"given_names": "Ludwig", "family_name": "van Beethoven"}
    ]


def test_an_author_sort_prefers_a_stored_family_name_and_falls_back_for_the_rest():
    """One shelf mixes a structured Author with one that has no stored parts."""
    from book_lamp.utils.sorting import sort_by_author

    books = [
        {"id": 1, "title": "Beethoven", "authors": ["Ludwig van Beethoven"]},
        {"id": 2, "title": "King", "authors": ["Stephen King"]},
    ]
    parts = {
        1: [{"given_names": "Ludwig", "family_name": "van Beethoven"}],
        2: [{"given_names": None, "family_name": None}],
    }

    ordered = sort_by_author(books, author_parts=parts)

    # The heuristic reads "Beethoven" and would put that Book first; the stored
    # family name starts with "van", so it comes after King.
    assert [book["title"] for book in ordered] == ["King", "Beethoven"]


def test_the_api_author_sort_uses_a_books_stated_name_parts(authenticated_client):
    """The route fetches the parts beside the payload, and the payload stays whole."""
    storage = get_storage()
    beethoven = storage.add_book(
        isbn13="311",
        title="Beethoven",
        authors=["Ludwig van Beethoven"],
        author_parts=[{"given_names": "Ludwig", "family_name": "van Beethoven"}],
    )
    king = storage.add_book(isbn13="312", title="King", authors=["Stephen King"])
    storage.add_reading(beethoven["id"], "Completed", "2023-01-01", "2023-01-10")
    storage.add_reading(king["id"], "Completed", "2023-02-01", "2023-02-10")

    data = authenticated_client.get("/api/books?sort=author").get_json()

    assert [book["title"] for book in data["books"]] == ["King", "Beethoven"]
    assert all("author_parts" not in book for book in data["books"])


def _titles(payload):
    return {b["title"] for b in payload["books"]}


def _two_books_out_of_title_order(authenticated_client):
    """Two Books whose title order and reading-date order disagree.

    "Apple" was started first, "Zebra" most recently, so a title sort and the
    default reading-date sort give opposite answers. A Book needs a Reading
    Status to be listed at all.
    """
    storage = get_storage()
    apple = storage.add_book(isbn13="301", title="Apple", authors=["A1"])
    zebra = storage.add_book(isbn13="302", title="Zebra", authors=["A2"])
    storage.add_reading(apple["id"], "Completed", "2024-01-01", "2024-01-10")
    storage.add_reading(zebra["id"], "Completed", "2024-02-01", "2024-02-10")


def test_books_sort_by_title(authenticated_client):
    """The `sort` parameter reorders the catalogue (see SORT_OPTIONS).

    The collection page keeps its sort in the URL and sends it here; nothing
    pinned that the request carried it, so a page that dropped it looked fine.
    """
    _two_books_out_of_title_order(authenticated_client)

    resp = authenticated_client.get("/api/books?sort=title")
    assert resp.status_code == 200
    payload = resp.get_json()
    assert [b["title"] for b in payload["books"]] == ["Apple", "Zebra"]
    assert payload["sort"] == "title"


def test_books_unknown_sort_falls_back_to_reading_date(authenticated_client):
    """A sort the server does not implement silently becomes the default.

    This is why the collection page offers only the server's sorts: a `rating`
    option was offered and quietly returned the default order.
    """
    _two_books_out_of_title_order(authenticated_client)

    resp = authenticated_client.get("/api/books?sort=rating")
    assert resp.status_code == 200
    payload = resp.get_json()
    assert payload["sort"] == "reading_date"
    # Most recently read first, which is not the order a title sort gives.
    assert [b["title"] for b in payload["books"]] == ["Zebra", "Apple"]


def test_books_year_filter(authenticated_client):
    """Test filtering the books API by year completed."""
    storage = get_storage()
    b1 = storage.add_book(isbn13="101", title="2024 Book", authors=["A1"])
    b2 = storage.add_book(isbn13="102", title="2023 Book", authors=["A2"])

    # b1 completed in 2024
    storage.add_reading(b1["id"], "Completed", "2024-01-01", "2024-01-15", rating=5)
    # b2 completed in 2023
    storage.add_reading(b2["id"], "Completed", "2023-12-01", "2023-12-31", rating=4)

    # Filter by year 2024
    resp = authenticated_client.get("/api/books?year=2024")
    assert resp.status_code == 200
    payload = resp.get_json()
    assert _titles(payload) == {"2024 Book"}
    assert payload["filters"]["year"] == "2024"

    # An 'In Progress' book started in 2024 must be excluded
    b3 = storage.add_book(isbn13="103", title="2024 In Progress", authors=["A3"])
    storage.add_reading(b3["id"], "In Progress", "2024-01-01")
    resp = authenticated_client.get("/api/books?year=2024")
    assert "2024 In Progress" not in _titles(resp.get_json())

    # Filter by year 2023
    resp = authenticated_client.get("/api/books?year=2023")
    assert _titles(resp.get_json()) == {"2023 Book"}


def test_books_month_filter(authenticated_client):
    """Test filtering the books API by month completed."""
    storage = get_storage()
    b1 = storage.add_book(isbn13="201", title="January Book", authors=["A1"])
    b2 = storage.add_book(isbn13="202", title="February Book", authors=["A2"])

    # b1 completed in January (any year)
    storage.add_reading(b1["id"], "Completed", "2024-01-01", "2024-01-15", rating=5)
    # b2 completed in February (any year)
    storage.add_reading(b2["id"], "Completed", "2023-02-01", "2023-02-28", rating=4)

    # Filter by month 1 (January)
    resp = authenticated_client.get("/api/books?month=1")
    assert resp.status_code == 200
    assert _titles(resp.get_json()) == {"January Book"}

    # An 'In Progress' book started in January must be excluded
    b3 = storage.add_book(isbn13="203", title="January In Progress", authors=["A3"])
    storage.add_reading(b3["id"], "In Progress", "2024-01-05")
    resp = authenticated_client.get("/api/books?month=1")
    assert "January In Progress" not in _titles(resp.get_json())

    # Filter by month 2 (February)
    resp = authenticated_client.get("/api/books?month=2")
    assert _titles(resp.get_json()) == {"February Book"}


def test_books_category_filter(authenticated_client):
    """Test filtering the books API by BISAC category."""
    storage = get_storage()
    # Science category
    b1 = storage.add_book(isbn13="301", title="Science Book", authors=["A1"], bisac_category="Science")
    # Fiction category
    b2 = storage.add_book(isbn13="302", title="Literature Book", authors=["A2"], bisac_category="Fiction")

    # Give them statuses so they show up in the library
    storage.add_reading(b1["id"], "Completed", "2024-01-01", "2024-01-15")
    storage.add_reading(b2["id"], "Completed", "2024-01-01", "2024-01-15")

    # Filter by Science
    resp = authenticated_client.get("/api/books?category=Science")
    assert resp.status_code == 200
    payload = resp.get_json()
    assert _titles(payload) == {"Science Book"}
    assert "Science" in payload["categories"]

    # Filter by Fiction
    resp = authenticated_client.get("/api/books?category=Fiction")
    assert _titles(resp.get_json()) == {"Literature Book"}


def test_books_rating_filter(authenticated_client):
    """Test filtering the books API by rating."""
    storage = get_storage()
    b1 = storage.add_book(isbn13="401", title="5 Star Book", authors=["A1"])
    b2 = storage.add_book(isbn13="402", title="4 Star Book", authors=["A2"])

    # b1 rated 5
    storage.add_reading(b1["id"], "Completed", "2024-01-01", "2024-01-15", rating=5)
    # b2 rated 4
    storage.add_reading(b2["id"], "Completed", "2024-01-01", "2024-01-15", rating=4)

    # Filter by rating 5
    resp = authenticated_client.get("/api/books?rating=5")
    assert resp.status_code == 200
    assert _titles(resp.get_json()) == {"5 Star Book"}

    # Filter by rating 4
    resp = authenticated_client.get("/api/books?rating=4")
    assert _titles(resp.get_json()) == {"4 Star Book"}


def test_books_status_filter(authenticated_client):
    """Test filtering the books API by status."""
    storage = get_storage()
    b1 = storage.add_book(isbn13="501", title="In Progress Book", authors=["A1"])
    b2 = storage.add_book(isbn13="502", title="Completed Book", authors=["A2"])

    # b1 in progress
    storage.add_reading(b1["id"], "In Progress", "2024-01-01")
    # b2 completed
    storage.add_reading(b2["id"], "Completed", "2024-01-01", "2024-01-15", rating=5)

    # Filter by status "In Progress"
    resp = authenticated_client.get("/api/books?status=In+Progress")
    assert resp.status_code == 200
    assert _titles(resp.get_json()) == {"In Progress Book"}

    # Filter by status "Completed"
    resp = authenticated_client.get("/api/books?status=Completed")
    assert _titles(resp.get_json()) == {"Completed Book"}


def test_books_filters_echoed_in_response(authenticated_client):
    """The API echoes the active filters so the SPA can render them."""
    resp = authenticated_client.get("/api/books?status=Completed&year=2024&month=1&rating=5&category=Fiction")
    assert resp.status_code == 200
    assert resp.get_json()["filters"] == {
        "status": "Completed",
        "year": "2024",
        "month": "1",
        "rating": "5",
        "category": "Fiction",
    }

"""Tests for reading history and reading management."""

from book_lamp.app import get_storage


def test_get_reading_history_empty(authenticated_client):
    """Test reading history when no records exist."""
    response = authenticated_client.get("/api/history")
    assert response.status_code == 200
    assert response.get_json()["history"] == []


def test_get_reading_history_populated(authenticated_client):
    """Test reading history with records; reading list items are excluded."""
    storage = get_storage()
    book = storage.add_book(isbn13="1", title="Pride and Prejudice", authors=["Jane Austen"])
    storage.add_reading(
        book_id=book["id"],
        status="Completed",
        start_date="2023-01-01",
        end_date="2023-01-15",
        rating=5,
    )
    # A later non-status record, such as one imported as "Plan to read", is not
    # a Reading in the Reading History. The old Completed Reading still appears, but the
    # Book's current record has no Reading Status, so the exhibit must not badge it.
    storage.add_to_reading_list(book["id"])
    storage.add_reading(book_id=book["id"], status="Plan to read", start_date="2023-02-01")

    response = authenticated_client.get("/api/history")
    assert response.status_code == 200
    history = response.get_json()["history"]
    assert len(history) == 1
    assert history[0]["book_title"] == "Pride and Prejudice"
    assert history[0]["book_title_main"] == "Pride and Prejudice"
    assert history[0]["book_author"] == "Jane Austen"
    assert history[0]["latest_status"] is None
    assert history[0]["status"] == "Completed"
    assert history[0]["start_date"] == "2023-01-01"
    assert history[0]["end_date"] == "2023-01-15"


def test_reading_history_filtering(authenticated_client):
    """Test filtering by status and rating."""
    storage = get_storage()
    b1 = storage.add_book(isbn13="1", title="Book 1", authors=["A1"])
    b2 = storage.add_book(isbn13="2", title="Book 2", authors=["A2"])

    storage.add_reading(b1["id"], "Completed", "2023-01-01", "2023-01-02", rating=5)
    storage.add_reading(b2["id"], "In Progress", "2023-02-01")

    # Filter by status
    response = authenticated_client.get("/api/history?status=Completed")
    history = response.get_json()["history"]
    assert [r["book_title"] for r in history] == ["Book 1"]
    assert history[0]["latest_status"] == "Completed"
    assert response.get_json()["filters"]["status"] == "Completed"


def test_reading_history_min_rating_filter(authenticated_client):
    """The Reading History's rating filter is a floor, and is sent as `min_rating`.

    The page used to send the same value as `rating`, which this route does not
    read, so the filter never reached the server.
    """
    storage = get_storage()
    b1 = storage.add_book(isbn13="1", title="Five Stars", authors=["A1"])
    b2 = storage.add_book(isbn13="2", title="Three Stars", authors=["A2"])
    b3 = storage.add_book(isbn13="3", title="Unrated", authors=["A3"])

    storage.add_reading(b1["id"], "Completed", "2023-01-01", "2023-01-02", rating=5)
    storage.add_reading(b2["id"], "Completed", "2023-01-01", "2023-01-03", rating=3)
    storage.add_reading(b3["id"], "Completed", "2023-01-01", "2023-01-04")

    response = authenticated_client.get("/api/history?min_rating=4")
    assert response.status_code == 200
    payload = response.get_json()
    assert [r["book_title"] for r in payload["history"]] == ["Five Stars"]
    assert payload["filters"]["rating"] == 4

    # A name the route does not read must not look like it filtered anything.
    response = authenticated_client.get("/api/history?rating=4")
    assert len(response.get_json()["history"]) == 3


def test_reading_history_sorting(authenticated_client):
    """Test sorting results."""
    storage = get_storage()
    b1 = storage.add_book(isbn13="1", title="Z Book", authors=["A1"])
    b2 = storage.add_book(isbn13="2", title="A Book", authors=["A2"])

    storage.add_reading(b1["id"], "Completed", "2023-01-01", "2023-01-10")
    storage.add_reading(b2["id"], "Completed", "2023-01-01", "2023-01-20")

    # Sort by title
    response = authenticated_client.get("/api/history?sort=title")
    history = response.get_json()["history"]
    titles = [r["book_title"] for r in history]
    assert titles.index("A Book") < titles.index("Z Book")
    assert response.get_json()["filters"]["sort"] == "title"


def test_stats_top_authors_only_completed(authenticated_client):
    """Stats endpoint should count authors based on completed books only."""
    storage = get_storage()
    # Author1 has two books but only one completed
    b1 = storage.add_book(isbn13="1", title="A", authors=["Author1"])
    b2 = storage.add_book(isbn13="2", title="B", authors=["Author1"])
    b3 = storage.add_book(isbn13="3", title="C", authors=["Author2"])
    storage.add_reading(b1["id"], "Completed", "2023-01-01", "2023-01-10")
    storage.add_reading(b2["id"], "In Progress", "2023-02-01")
    storage.add_reading(b3["id"], "Completed", "2023-03-01", "2023-03-10")
    # make sure reading list items also don't affect author counts
    storage.add_to_reading_list(b1["id"])
    storage.add_to_reading_list(b2["id"])

    resp = authenticated_client.get("/api/dashboard")
    assert resp.status_code == 200
    data = resp.get_json()
    top_authors = data.get("top_authors", [])
    author_map = {a["name"]: a["count"] for a in top_authors}
    assert author_map.get("Author1") == 1
    assert author_map.get("Author2") == 1


def test_stats_status_links(authenticated_client):
    """Books status endpoint filtering verification."""
    storage = get_storage()
    # create two books with different statuses
    b1 = storage.add_book(isbn13="1", title="Book One", authors=["A1"])
    b2 = storage.add_book(isbn13="2", title="Book Two", authors=["A2"])
    storage.add_reading(b1["id"], "Completed", "2023-01-01", "2023-01-05")
    storage.add_reading(b2["id"], "In Progress", "2023-02-01")

    resp2 = authenticated_client.get("/api/books?status=Completed")
    titles = {b["title"] for b in resp2.get_json()["books"]}
    assert titles == {"Book One"}


# --- Reading Management ---


def test_update_reading(authenticated_client):
    """Test updating an existing reading."""
    storage = get_storage()
    book = storage.add_book(isbn13="1", title="Test Book", authors=["Author"])
    record = storage.add_reading(book_id=book["id"], status="In Progress", start_date="2024-01-01")

    response = authenticated_client.post(
        f"/api/readings/{record['id']}/edit",
        json={
            "status": "Completed",
            "start_date": "2024-01-01",
            "end_date": "2024-01-05",
            "rating": 5,
        },
    )
    assert response.status_code == 200
    updated_record = storage.get_readings(book_id=book["id"])[0]
    assert updated_record["status"] == "Completed"
    assert updated_record["rating"] == 5


def test_delete_reading(authenticated_client):
    """Test deleting a reading."""
    storage = get_storage()
    book = storage.add_book(isbn13="1", title="Test Book", authors=["Author"])
    record = storage.add_reading(book_id=book["id"], status="In Progress", start_date="2024-01-01")

    assert len(storage.get_readings()) == 1
    response = authenticated_client.post(f"/api/readings/{record['id']}/delete")
    assert response.status_code == 200
    assert len(storage.get_readings()) == 0


def test_stats_top_authors_sorting(authenticated_client):
    """Stats page should sort top authors by count (desc) then by name (asc)."""
    storage = get_storage()
    # Rowling and Bryson both have 2 completed books
    # Rowling is added first to possibly ensure she came first in Counter
    storage.add_book(isbn13="1", title="R1", authors=["Rowling"])
    storage.add_book(isbn13="2", title="R2", authors=["Rowling"])
    storage.add_book(isbn13="3", title="B1", authors=["Bryson"])
    storage.add_book(isbn13="4", title="B2", authors=["Bryson"])
    # Tolkien has 3 completed books
    storage.add_book(isbn13="5", title="T1", authors=["Tolkien"])
    storage.add_book(isbn13="6", title="T2", authors=["Tolkien"])
    storage.add_book(isbn13="7", title="T3", authors=["Tolkien"])

    for book in storage.get_all_books():
        storage.add_reading(book["id"], "Completed", "2023-01-01", "2023-01-10")

    resp = authenticated_client.get("/api/dashboard")
    assert resp.status_code == 200
    data = resp.get_json()
    top_authors = data.get("top_authors", [])
    author_names = [a["name"] for a in top_authors]

    # Expected order: Tolkien (3), Bryson (2), Rowling (2)
    # Bryson should come before Rowling because of alphabetical name sort (secondary sort)
    assert author_names.index("Tolkien") < author_names.index("Bryson")
    assert author_names.index("Bryson") < author_names.index(
        "Rowling"
    ), "Bryson (B) should come before Rowling (R) for the same count"


def test_reading_history_year_filter(authenticated_client):
    """Test filtering reading history by year."""
    storage = get_storage()
    b1 = storage.add_book(isbn13="1", title="2024 Book", authors=["A1"])
    b2 = storage.add_book(isbn13="2", title="2023 Book", authors=["A2"])

    storage.add_reading(b1["id"], "Completed", "2024-01-01", "2024-01-15", rating=5)
    storage.add_reading(b2["id"], "Completed", "2023-12-01", "2023-12-31", rating=4)

    # Filter by year 2024
    response = authenticated_client.get("/api/history?year=2024")
    history = response.get_json()["history"]
    assert [r["book_title"] for r in history] == ["2024 Book"]

    # Filter by year 2023
    response = authenticated_client.get("/api/history?year=2023")
    history = response.get_json()["history"]
    assert [r["book_title"] for r in history] == ["2023 Book"]

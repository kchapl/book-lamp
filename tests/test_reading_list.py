import pytest

from book_lamp.services.mock_storage import MockStorage
from book_lamp.utils.readings import BookHasOpenReading


def test_reading_list_carries_a_books_subtitle(authenticated_client):
    from book_lamp.app import get_storage

    storage = get_storage()
    book = storage.add_book(
        isbn13="9780241181346",
        title="The Spy and the Traitor",
        subtitle="The Greatest Espionage Story of the Cold War",
        authors=["Ben Macintyre"],
    )
    storage.add_to_reading_list(book["id"])

    response = authenticated_client.get("/api/reading-list")

    assert response.get_json()["books"][0]["subtitle"] == ("The Greatest Espionage Story of the Cold War")


def test_the_queue_marks_a_queued_book_as_not_open(authenticated_client):
    from book_lamp.app import get_storage

    storage = get_storage()
    open_book = storage.add_book(isbn13="9780241181347", title="Already Reading", authors=["An Author"])
    waiting_book = storage.add_book(isbn13="9780241181348", title="Waiting", authors=["An Author"])
    storage.add_reading(open_book["id"], "In Progress", "2026-01-01")
    storage.add_to_reading_list(waiting_book["id"])

    response = authenticated_client.get("/api/reading-list")

    books = {book["title"]: book for book in response.get_json()["books"]}
    assert set(books) == {"Waiting"}
    assert books["Waiting"]["has_open_reading"] is False


def test_an_in_progress_book_cannot_be_added_to_the_reading_list():
    """A Book with an open Reading is being read, not waiting, so it cannot be queued."""
    storage = MockStorage()
    book = storage.add_book("3333333333334", "Being Read", "Author")
    storage.add_reading(book["id"], "In Progress", "2026-01-01")

    with pytest.raises(BookHasOpenReading):
        storage.add_to_reading_list(book["id"])

    assert storage.get_reading_list() == []


def test_the_add_to_reading_list_route_refuses_an_in_progress_book(authenticated_client):
    from book_lamp.app import get_storage

    storage = get_storage()
    book = storage.add_book(isbn13="9780241181349", title="Being Read", authors=["An Author"])
    storage.add_reading(book["id"], "In Progress", "2026-01-01")

    response = authenticated_client.post(f"/api/books/{book['id']}/add-to-reading-list")

    assert response.status_code == 400
    assert "open Reading" in response.get_json()["error"]
    assert authenticated_client.get("/api/reading-list").get_json()["books"] == []


def test_reading_list_mock_storage():
    storage = MockStorage()

    b1 = storage.add_book("1111111111111", "Book 1", "Author 1")
    b2 = storage.add_book("2222222222222", "Book 2", "Author 2")

    assert len(storage.get_reading_list()) == 0

    storage.add_to_reading_list(b1["id"])
    storage.add_to_reading_list(b2["id"])

    rl = storage.get_reading_list()
    assert len(rl) == 2
    assert rl[0]["book_id"] == b1["id"]
    assert rl[0]["position"] == 1
    assert rl[1]["book_id"] == b2["id"]
    assert rl[1]["position"] == 2

    storage.update_reading_list_order([b2["id"], b1["id"]])
    rl = storage.get_reading_list()
    assert rl[0]["book_id"] == b2["id"]
    assert rl[0]["position"] == 1
    assert rl[1]["book_id"] == b1["id"]
    assert rl[1]["position"] == 2

    records = storage.get_readings()
    assert len(records) == 0

    storage.remove_from_reading_list(b2["id"])
    rl = storage.get_reading_list()
    assert len(rl) == 1
    assert rl[0]["book_id"] == b1["id"]
    assert rl[0]["position"] == 1

    records = storage.get_readings()
    assert len(records) == 0


def test_an_in_progress_reading_takes_the_book_off_the_list():
    """The queue holds Books not yet started, so starting one empties its slot.

    Adding the Reading is how the Book Detail page records a start, so it has to
    do what `start_reading` does; otherwise a Book is queued and being read at
    once, which CONTEXT.md rules out.
    """
    storage = MockStorage()
    book = storage.add_book("3333333333333", "Book 3", "Author 3")
    storage.add_to_reading_list(book["id"])

    storage.add_reading(book_id=book["id"], status="In Progress", start_date="2026-11-01")

    assert storage.get_reading_list() == []


def test_starting_a_book_leaves_the_queue_numbered_from_one():
    """The CSV export writes the position it reads, so a gap would export a rank."""
    storage = MockStorage()
    first = storage.add_book("5555555555555", "Book 5", "Author 5")
    second = storage.add_book("6666666666666", "Book 6", "Author 6")
    storage.add_to_reading_list(first["id"])
    storage.add_to_reading_list(second["id"])

    storage.add_reading(book_id=first["id"], status="In Progress", start_date="2026-11-01")

    queue = storage.get_reading_list()
    assert [item["book_id"] for item in queue] == [second["id"]]
    assert queue[0]["position"] == 1


def test_editing_a_reading_to_in_progress_takes_the_book_off_the_list():
    """The rule is about the pair, not the path that wrote it."""
    storage = MockStorage()
    book = storage.add_book("7777777777777", "Book 7", "Author 7")
    storage.add_to_reading_list(book["id"])
    reading = storage.add_reading(
        book_id=book["id"], status="Abandoned", start_date="2026-01-01", end_date="2026-01-05"
    )

    storage.update_reading(reading_id=reading["id"], status="In Progress", start_date="2026-11-01", end_date=None)

    assert storage.get_reading_list() == []


def test_a_finished_reading_leaves_the_book_queued_for_a_later_read():
    """A Completed or Abandoned Reading can be historic; the queue is not."""
    storage = MockStorage()
    book = storage.add_book("4444444444444", "Book 4", "Author 4")
    storage.add_to_reading_list(book["id"])

    storage.add_reading(book_id=book["id"], status="Completed", start_date="2026-11-01", end_date="2026-11-02")

    assert [item["book_id"] for item in storage.get_reading_list()] == [book["id"]]


def test_the_reading_list_route_drops_a_book_once_its_reading_starts(authenticated_client):
    from book_lamp.app import get_storage

    storage = get_storage()
    book = storage.add_book(isbn13="9780241181346", title="The Spy and the Traitor", authors=["Ben Macintyre"])
    storage.add_to_reading_list(book["id"])

    response = authenticated_client.post(
        f"/api/books/{book['id']}/readings",
        json={"status": "In Progress", "start_date": "2026-11-01"},
    )

    assert response.status_code == 201, response.get_json()
    listed = authenticated_client.get("/api/reading-list").get_json()["books"]
    assert [item["id"] for item in listed] == []


def test_removing_a_book_leaves_the_queue_numbered_from_one():
    storage = MockStorage()
    first = storage.add_book("8888888888888", "Book 8", "Author 8")
    second = storage.add_book("9999999999999", "Book 9", "Author 9")

    storage.add_to_reading_list(first["id"])
    storage.add_to_reading_list(second["id"])
    storage.remove_from_reading_list(first["id"])

    queue = storage.get_reading_list()
    assert [item["book_id"] for item in queue] == [second["id"]]
    assert queue[0]["position"] == 1


def test_an_imported_in_progress_reading_leaves_the_queue():
    """The import path applies the rule the other paths do, on both backends."""
    storage = MockStorage()
    book = storage.add_book("3333333333333", "Waiting", ["Author 3"])
    storage.add_to_reading_list(book["id"])

    storage.bulk_import(
        [
            {
                "book": {"isbn13": "3333333333333", "title": "Waiting", "publication_year": 2024},
                "record": {"status": "In Progress", "start_date": "2024-02-01"},
            }
        ]
    )

    assert storage.get_reading_list() == []

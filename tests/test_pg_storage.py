"""PostgreSQL storage integration tests.

These tests need a running Postgres, which pytest-docker provides by bringing up
compose.yaml with podman-compose. A host that cannot start containers skips them
(see `podman_services` in conftest) rather than erroring.
"""

import os
import shutil
import threading
import time
from uuid import uuid4

import psycopg
import pytest
from psycopg.types.json import Jsonb

import book_lamp.services.pg_storage as pg_storage_module
from alembic import command
from alembic.config import Config
from book_lamp.services.pg_storage import PostgresStorage
from book_lamp.utils.authors import parse
from book_lamp.utils.readings import BookHasOpenReading, ReadingOverlapsAnother

# The compose command is only the first hurdle: whether the runtime can actually
# start a container is settled by the `podman_services` fixture.
pytestmark = pytest.mark.skipif(
    shutil.which("podman-compose") is None,
    reason="podman-compose is not installed",
)


@pytest.fixture(scope="session")
def db_url(docker_ip, podman_services):
    """Get the database URL for tests, waiting for the container to be ready."""
    port = podman_services.port_for("db", 5432)
    url = f"postgresql://book_lamp:book_lamp@{docker_ip}:{port}/book_lamp_test"

    # Wait for postgres to be ready
    def is_responsive(url):
        # Use 'postgres' database for responsiveness check as it always exists
        base_url = url.rsplit("/", 1)[0] + "/postgres"
        try:
            with psycopg.connect(base_url) as _:
                return True
        except Exception:

            return False

    podman_services.wait_until_responsive(timeout=30.0, pause=0.5, check=lambda: is_responsive(url))

    # Ensure the test database exists
    base_url = url.rsplit("/", 1)[0] + "/postgres"
    with psycopg.connect(base_url, autocommit=True) as conn:
        exists = conn.execute("SELECT 1 FROM pg_database WHERE datname = 'book_lamp_test'").fetchone()
        if not exists:
            conn.execute("CREATE DATABASE book_lamp_test")

    return url


@pytest.fixture(scope="session")
def setup_database(db_url):
    """Run migrations on the test database."""
    os.environ["DATABASE_URL"] = db_url

    # Create the test database if it doesn't exist (optional, depends on environment)
    # For now, assume it's provided by pytest-docker or manually.

    # Run alembic migrations
    alembic_cfg = Config("alembic.ini")
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(alembic_cfg, "head")

    yield db_url

    # Cleanup (optional)
    # command.downgrade(alembic_cfg, "base")


@pytest.fixture
def pg_storage(setup_database):
    """Return a PostgresStorage instance for user 1."""
    # Clear tables before each test
    with psycopg.connect(setup_database) as conn:
        with conn.transaction():
            conn.execute(
                "TRUNCATE users, books, authors, readings, reading_list, settings, recommendations RESTART IDENTITY CASCADE"
            )
            # Create a default user
            conn.execute("INSERT INTO users (id, email, name) VALUES (1, 'user1@example.com', 'User 1')")
            conn.execute("INSERT INTO users (id, email, name) VALUES (2, 'user2@example.com', 'User 2')")

    return PostgresStorage(user_id=1)


def test_add_book_and_get_by_isbn(pg_storage):
    pg_storage.add_book(isbn13="9780141036144", title="Brave New World", authors=["Aldous Huxley"])

    book = pg_storage.get_book_by_isbn("9780141036144")
    assert book is not None
    assert book["title"] == "Brave New World"
    assert "Aldous Huxley" in book["author"]
    assert book["authors"] == ["Aldous Huxley"]


def test_the_subtitle_fill_does_not_land_beside_an_edited_title(pg_storage):
    """A provider answer is dropped when the reader changed the title meanwhile.

    The edit route can store ``Piranesi: A Novel`` with no subtitle while the
    provider is being asked; writing ``A Novel`` beside that title would store
    the same words twice, so the write guards on the title it read.
    """
    from scripts.backfill_subtitles import _write_subtitle

    book = pg_storage.add_book(isbn13="9780241181346", title="Piranesi", authors=["Susanna Clarke"])
    read_book = {"id": book["id"], "title": "Piranesi"}
    pg_storage.update_book(
        book_id=book["id"],
        isbn13="9780241181346",
        title="Piranesi: A Novel",
        authors=["Susanna Clarke"],
    )

    wrote = _write_subtitle(pg_storage.pool, read_book, "9780241181346", "A Novel")

    assert wrote is False
    stored = pg_storage.get_book_by_id(book["id"])
    assert stored["title"] == "Piranesi: A Novel"
    assert stored["subtitle"] is None


def test_subtitle_is_stored_and_updated(pg_storage):
    pg_storage.add_book(
        isbn13="9780241181346",
        title="The Spy and the Traitor",
        subtitle="The Greatest Espionage Story of the Cold War",
        authors=["Ben Macintyre"],
    )
    book = pg_storage.get_book_by_isbn("9780241181346")
    assert book["title"] == "The Spy and the Traitor"
    assert book["subtitle"] == "The Greatest Espionage Story of the Cold War"

    pg_storage.update_book(
        book_id=book["id"],
        isbn13="9780241181346",
        title="The Spy and the Traitor",
        subtitle="A True Story",
        authors=["Ben Macintyre"],
    )
    assert pg_storage.get_book_by_id(book["id"])["subtitle"] == "A True Story"

    pg_storage.add_reading(book["id"], "Completed", "2024-01-01", "2024-01-10")
    assert pg_storage.get_reading_history()[0]["book_title"] == ("The Spy and the Traitor: A True Story")


def test_upsert_book_idempotency(pg_storage):
    # First insert
    pg_storage.upsert_book(isbn13="9780141036144", title="Brave New World", authors=["Aldous Huxley"])

    # Second call (update)
    pg_storage.upsert_book(
        isbn13="9780141036144",
        title="Brave New World (Special Edition)",
        authors=["Aldous Huxley"],
    )

    # Directly check the database books table for the upsert result
    with pg_storage.pool.connection() as conn:
        all_books = conn.execute("SELECT * FROM books WHERE isbn13 = '9780141036144'").fetchall()
    assert len(all_books) == 1
    assert all_books[0]["title"] == "Brave New World (Special Edition)"


def test_multi_user_isolation(pg_storage):
    storage2 = PostgresStorage(user_id=2)

    # Add book for user 1
    book = pg_storage.add_book(isbn13="123", title="Book 1", authors=["Author 1"])
    pg_storage.add_reading(book_id=book["id"], status="Completed", start_date="2024-01-01", end_date="2024-01-10")

    # Check user 2 sees no records
    assert len(storage2.get_readings()) == 0

    # Add record for user 2
    storage2.add_reading(book_id=book["id"], status="In Progress", start_date="2024-02-01")

    assert len(pg_storage.get_readings()) == 1
    assert pg_storage.get_readings()[0]["status"] == "Completed"

    assert len(storage2.get_readings()) == 1
    assert storage2.get_readings()[0]["status"] == "In Progress"


def test_bulk_import_keeps_a_title_the_reader_kept_whole(pg_storage):
    """A metadata backfill resends every stored Book; it must not re-split one.

    Clearing the subtitle is how a wrong split is undone, and the backfill runs
    even when a lookup finds nothing new, so the stored pair has to survive it.
    """
    book = pg_storage.add_book(isbn13="9780241181346", title="Foo Bar: Baz", authors=["An Author"])

    pg_storage.bulk_import(
        [
            {
                "book": {
                    "isbn13": "9780241181346",
                    "title": "Foo Bar: Baz",
                    "author": "An Author",
                    "publication_year": None,
                },
                "record": None,
            }
        ]
    )

    stored = pg_storage.get_book_by_id(book["id"])
    assert stored["title"] == "Foo Bar: Baz"
    assert stored["subtitle"] is None


def test_reading_history_matches_the_mock_adapter_shape(pg_storage):
    """Both adapters return ISO dates and the same Book fields for the Reading History."""
    from book_lamp.services.mock_storage import MockStorage

    isbn = "9780241181349"
    mock = MockStorage()
    books = {
        "pg": pg_storage.add_book(
            isbn13=isbn,
            title="Piranesi",
            subtitle="A Novel",
            authors=["Susanna Clarke"],
            publication_year=2020,
            cover_url="https://example.com/cover.jpg",
            thumbnail_url="https://example.com/thumb.jpg",
        ),
        "mock": mock.add_book(
            isbn13=isbn,
            title="Piranesi",
            subtitle="A Novel",
            authors=["Susanna Clarke"],
            publication_year=2020,
            cover_url="https://example.com/cover.jpg",
            thumbnail_url="https://example.com/thumb.jpg",
        ),
    }
    pg_storage.add_reading(books["pg"]["id"], "Completed", "2024-03-01", "2024-03-20", 5)
    mock.add_reading(books["mock"]["id"], "Completed", "2024-03-01", "2024-03-20", 5)

    rows = [pg_storage.get_reading_history()[0], mock.get_reading_history()[0]]
    for row in rows:
        assert row["start_date"] == "2024-03-01"
        assert row["end_date"] == "2024-03-20"
        assert isinstance(row["created_at"], str)
        assert row["book_title"] == "Piranesi: A Novel"
        assert row["book_title_main"] == "Piranesi"
        assert row["book_subtitle"] == "A Novel"
        assert row["book_author"] == "Susanna Clarke"
        assert row["book_cover_url"] == "https://example.com/cover.jpg"
        assert row["book_publication_year"] == 2020
        # The route adds the current status from every Reading, so it appears
        # once for both adapters rather than being duplicated in each of them.
        assert "latest_status" not in row


def test_bulk_import_can_leave_a_name_changed_since_the_snapshot(pg_storage):
    """A metadata refresh must not write the title its snapshot carried."""
    isbn = "9780241181348"
    book = pg_storage.add_book(isbn13=isbn, title="Piranesi: A Novel", authors=["An Author"])
    stale = dict(book)

    pg_storage.update_book(
        book_id=book["id"],
        isbn13=isbn,
        title="Piranesi",
        subtitle="A Novel",
        authors=["An Author"],
    )

    pg_storage.bulk_import([{"book": stale, "record": None}], write_names=False)

    stored = pg_storage.get_book_by_id(book["id"])
    assert (stored["title"], stored["subtitle"]) == ("Piranesi", "A Novel")


def test_bulk_import_splits_a_combined_title_only_when_asked(pg_storage):
    """An imported file is external text, so its caller asks for the split."""
    pg_storage.bulk_import(
        [
            {
                "book": {
                    "isbn13": "9780241181347",
                    "title": "Piranesi: A Novel",
                    "author": "Susanna Clarke",
                    "publication_year": None,
                },
                "record": None,
            }
        ],
        infer_subtitles=True,
    )

    stored = pg_storage.get_book_by_isbn("9780241181347")
    assert (stored["title"], stored["subtitle"]) == ("Piranesi", "A Novel")


def test_bulk_import_removes_a_started_book_from_the_queue(pg_storage):
    """An imported In Progress Reading leaves the queue, as one added by hand does."""
    book = pg_storage.add_book(isbn13="9780571324843", title="Waiting", authors=["Someone"])
    pg_storage.add_to_reading_list(book["id"])

    pg_storage.bulk_import(
        [
            {
                "book": {"isbn13": "9780571324843", "title": "Waiting", "publication_year": 2024},
                "record": {"status": "In Progress", "start_date": "2024-02-01"},
            }
        ]
    )

    assert pg_storage.get_reading_list() == []


def test_bulk_import(pg_storage):
    items = [
        {
            "book": {
                "isbn13": "111",
                "title": "Book 1",
                "author": "Author 1",
                "publication_year": 2020,
            },
            "record": {
                "status": "Completed",
                "start_date": "2024-01-01",
                "end_date": "2024-01-10",
                "rating": 5,
            },
        },
        {
            "book": {
                "isbn13": "222",
                "title": "Book 2",
                "author": "Author 2",
                "publication_year": 2021,
            },
            "record": {"status": "In Progress", "start_date": "2024-02-01"},
        },
    ]

    count = pg_storage.bulk_import(items)
    assert count == 2

    history = pg_storage.get_reading_history()
    assert len(history) == 2

    # Test idempotency of bulk import
    count2 = pg_storage.bulk_import(items)
    assert count2 == 2
    assert len(pg_storage.get_all_books()) == 2
    assert len(pg_storage.get_readings()) == 2


def test_removing_a_book_leaves_the_queue_numbered_from_one(pg_storage):
    """The CSV export writes the queue position, so it has to start at one."""
    first = pg_storage.add_book(isbn13="9990000000004", title="First", authors=["Author"])
    second = pg_storage.add_book(isbn13="9990000000005", title="Second", authors=["Author"])
    pg_storage.add_to_reading_list(first["id"])
    pg_storage.add_to_reading_list(second["id"])

    pg_storage.remove_from_reading_list(first["id"])

    queue = pg_storage.get_reading_list()
    assert [item["book_id"] for item in queue] == [second["id"]]
    assert queue[0]["position"] == 1


def test_start_reading(pg_storage):
    book = pg_storage.add_book(isbn13="123", title="Book 1", authors=["Author 1"])
    pg_storage.add_to_reading_list(book["id"])

    assert len(pg_storage.get_reading_list()) == 1

    pg_storage.start_reading(book["id"])

    assert len(pg_storage.get_reading_list()) == 0
    records = pg_storage.get_readings()
    assert len(records) == 1
    assert records[0]["status"] == "In Progress"


def test_an_in_progress_reading_takes_the_book_off_the_list(pg_storage):
    """Writing the Reading and clearing the queue row are one act, one transaction."""
    book = pg_storage.add_book(isbn13="9780000000007", title="Book 7", authors=["Author 7"])
    pg_storage.add_to_reading_list(book["id"])

    pg_storage.add_reading(book_id=book["id"], status="In Progress", start_date="2026-11-01")

    assert pg_storage.get_reading_list() == []
    assert [reading["status"] for reading in pg_storage.get_readings(book_id=book["id"])] == ["In Progress"]


def test_starting_a_book_leaves_the_queue_numbered_from_one(pg_storage):
    """The CSV export writes the position it reads, so a gap would export a rank."""
    first = pg_storage.add_book(isbn13="9780000000021", title="First", authors=["Author"])
    second = pg_storage.add_book(isbn13="9780000000022", title="Second", authors=["Author"])
    pg_storage.add_to_reading_list(first["id"])
    pg_storage.add_to_reading_list(second["id"])

    pg_storage.add_reading(book_id=first["id"], status="In Progress", start_date="2026-11-01")

    queue = pg_storage.get_reading_list()
    assert [item["book_id"] for item in queue] == [second["id"]]
    assert queue[0]["position"] == 1


def test_editing_a_reading_to_in_progress_takes_the_book_off_the_list(pg_storage):
    """The rule is about the pair, not the path that wrote it."""
    book = pg_storage.add_book(isbn13="9780000000023", title="Book", authors=["Author"])
    pg_storage.add_to_reading_list(book["id"])
    reading = pg_storage.add_reading(
        book_id=book["id"], status="Abandoned", start_date="2026-01-01", end_date="2026-01-05"
    )

    pg_storage.update_reading(reading_id=reading["id"], status="In Progress", start_date="2026-11-01", end_date=None)

    assert pg_storage.get_reading_list() == []


def test_a_finished_reading_leaves_the_book_queued_for_a_later_read(pg_storage):
    """Completed and Abandoned can be historic, so they do not touch the queue."""
    book = pg_storage.add_book(isbn13="9780000000008", title="Book 8", authors=["Author 8"])
    pg_storage.add_to_reading_list(book["id"])

    pg_storage.add_reading(book_id=book["id"], status="Completed", start_date="2026-11-01", end_date="2026-11-02")

    assert [item["book_id"] for item in pg_storage.get_reading_list()] == [book["id"]]


def test_a_second_open_reading_is_refused(pg_storage):
    """Two open Readings share every day, so the adapter refuses the second."""
    book = pg_storage.add_book(isbn13="123", title="Book 1", authors=["Author 1"])

    first = pg_storage.add_reading(book_id=book["id"], status="In Progress", start_date="2024-01-01")

    with pytest.raises(ReadingOverlapsAnother):
        pg_storage.add_reading(book_id=book["id"], status="In Progress", start_date="2024-01-01")

    assert first["rating"] == 0
    assert len(pg_storage.get_readings(book_id=book["id"])) == 1


def test_the_database_allows_only_one_open_reading_per_book(pg_storage):
    """The adapter checks, and the index is there if two writers race past it."""
    book = pg_storage.add_book(isbn13="124", title="Book 1", authors=["Author 1"])
    pg_storage.add_reading(book["id"], "In Progress", "2024-01-01")

    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        with pytest.raises(psycopg.errors.UniqueViolation):
            conn.execute(
                "INSERT INTO readings (user_id, book_id, status, start_date) VALUES (1, %s, 'In Progress', '2024-01-02')",
                [book["id"]],
            )


def test_the_database_index_names_its_rule(pg_storage):
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        row = conn.execute(
            "SELECT indexname FROM pg_indexes WHERE tablename = 'readings' AND indexname = %s",
            ["uq_readings_one_open_per_book"],
        ).fetchone()

    assert row is not None


def test_start_reading_refuses_when_a_reading_is_open(pg_storage):
    book = pg_storage.add_book(isbn13="125", title="Book 1", authors=["Author 1"])
    pg_storage.add_reading(book["id"], "In Progress", "2024-01-01")

    with pytest.raises(ReadingOverlapsAnother):
        pg_storage.start_reading(book["id"])

    assert pg_storage.get_reading_list() == []
    assert len(pg_storage.get_readings(book_id=book["id"])) == 1


def test_an_in_progress_book_cannot_be_added_to_the_reading_list(pg_storage):
    book = pg_storage.add_book(isbn13="127", title="Book 1", authors=["Author 1"])
    pg_storage.add_reading(book["id"], "In Progress", "2024-01-01")

    with pytest.raises(BookHasOpenReading):
        pg_storage.add_to_reading_list(book["id"])

    assert pg_storage.get_reading_list() == []


def test_an_overlap_through_the_edit_path_is_refused(pg_storage):
    book = pg_storage.add_book(isbn13="126", title="Book 1", authors=["Author 1"])
    first = pg_storage.add_reading(book["id"], "Completed", "2024-01-01", "2024-01-10")
    second = pg_storage.add_reading(book["id"], "Completed", "2024-01-11", "2024-01-20")

    with pytest.raises(ReadingOverlapsAnother):
        pg_storage.update_reading(second["id"], "Completed", "2024-01-05", "2024-01-15")

    assert str(first["end_date"]) == "2024-01-10"
    assert len(pg_storage.get_readings(book_id=book["id"])) == 2


def test_one_book_credits_one_author_once(pg_storage):
    """A repeated name is one link and one name, the way the splitter now reads it."""
    book = pg_storage.add_book(
        isbn13="9781471171376",
        title="Wish You Were Here",
        authors=["Graham Swift", "Graham Swift"],
    )

    assert book["authors"] == ["Graham Swift"]
    with pg_storage.pool.connection() as conn:
        links = conn.execute("SELECT author_id, position FROM book_authors WHERE book_id = %s", [book["id"]]).fetchall()
        names = conn.execute("SELECT name FROM authors").fetchall()
    assert len(links) == 1
    assert links[0]["position"] == 1
    assert [row["name"] for row in names] == ["Graham Swift"]


def test_a_second_casing_reuses_the_same_author(pg_storage):
    """Case and stray whitespace are not spelling: one person, one page."""
    first = pg_storage.add_book(isbn13="9780000000013", title="One", authors=["Tristan Gooley"])
    second = pg_storage.add_book(isbn13="9780000000014", title="Two", authors=["Tristan  gooley"])

    with pg_storage.pool.connection() as conn:
        rows = conn.execute("SELECT id, name FROM authors").fetchall()
        links = conn.execute("SELECT DISTINCT author_id FROM book_authors").fetchall()

    assert [row["name"] for row in rows] == ["Tristan Gooley"]
    assert [row["author_id"] for row in links] == [rows[0]["id"]]
    # The spelling the row already had is what both Books read.
    assert pg_storage.get_book_by_id(first["id"])["authors"] == ["Tristan Gooley"]
    assert pg_storage.get_book_by_id(second["id"])["authors"] == ["Tristan Gooley"]


def test_a_reading_may_start_the_day_after_the_previous_one_ended(pg_storage):
    book = pg_storage.add_book(isbn13="127", title="Book 1", authors=["Author 1"])
    pg_storage.add_reading(book["id"], "Completed", "2024-01-01", "2024-01-10")

    second = pg_storage.add_reading(book["id"], "In Progress", "2024-01-11")

    assert str(second["start_date"]) == "2024-01-11"


def test_settings_round_trip(pg_storage):
    pg_storage.update_setting("theme", "dark")
    pg_storage.update_setting("language", "en-GB")

    settings = pg_storage.get_settings()
    assert settings["theme"] == "dark"
    assert settings["language"] == "en-GB"

    pg_storage.update_setting("theme", "light")
    assert pg_storage.get_settings()["theme"] == "light"


def test_recommendations_round_trip(pg_storage):
    recs = [
        {
            "title": "Rec 1",
            "author": "Author A",
            "isbn13": "111",
            "justification": "Because reasons",
        },
        {
            "title": "Rec 2",
            "author": "Author B",
            "isbn13": "222",
            "justification": "More reasons",
        },
    ]

    pg_storage.save_recommendations(recs)

    saved = pg_storage.get_recommendations()
    assert len(saved) == 2
    assert saved[0]["title"] in ["Rec 1", "Rec 2"]


def test_upsert_book_does_not_replace_a_real_category(pg_storage):
    """A Dewey code must not undo a category the Book already has (ADR-0002)."""
    pg_storage.add_book(
        isbn13="9780141036144",
        title="Brave New World",
        authors=["Aldous Huxley"],
        bisac_category="FICTION / General",
        bisac_main_category="FICTION",
        bisac_sub_category="General",
    )

    pg_storage.upsert_book(
        isbn13="9780141036144",
        title="Brave New World",
        authors=["Aldous Huxley"],
        bisac_category="823.914",
        bisac_main_category="823.914",
    )

    book = pg_storage.get_book_by_isbn("9780141036144")
    assert book["bisac_category"] == "FICTION / General"
    assert book["bisac_main_category"] == "FICTION"


def test_bulk_import_does_not_replace_a_real_category(pg_storage):
    """The enrichment backfill writes through bulk_import; it must not clobber.

    This is the Postgres half of `test_enhance_books_preserves_bisac`, which only
    ever ran against the in-memory adapter.
    """
    book = pg_storage.add_book(
        isbn13="9780141036144",
        title="Brave New World",
        authors=["Aldous Huxley"],
        bisac_category="HISTORY / Europe",
        bisac_main_category="HISTORY",
        bisac_sub_category="Europe",
    )

    pg_storage.bulk_import(
        [
            {
                "book": {
                    "isbn13": "9780141036144",
                    "title": "Brave New World",
                    "author": "Aldous Huxley",
                    "publication_year": 1932,
                    "bisac_category": "823.914",
                },
                "record": None,
            }
        ]
    )

    updated = pg_storage.get_book_by_id(book["id"])
    assert updated["bisac_category"] == "HISTORY / Europe"
    assert updated["bisac_main_category"] == "HISTORY"


def test_bulk_import_keeps_a_category_when_the_row_carries_none(pg_storage):
    """An import row with no category must not erase the stored one.

    The in-memory adapter already preserved it; Postgres wrote NULL over it.
    """
    book = pg_storage.add_book(
        isbn13="9780141036144",
        title="Brave New World",
        authors=["Aldous Huxley"],
        bisac_category="FICTION / General",
        bisac_main_category="FICTION",
        bisac_sub_category="General",
    )

    pg_storage.bulk_import(
        [
            {
                "book": {
                    "isbn13": "9780141036144",
                    "title": "Brave New World",
                    "author": "Aldous Huxley",
                    "publication_year": 1932,
                },
                "record": None,
            }
        ]
    )

    updated = pg_storage.get_book_by_id(book["id"])
    assert updated["bisac_category"] == "FICTION / General"
    assert updated["bisac_main_category"] == "FICTION"


def test_bulk_import_replaces_a_dewey_category(pg_storage):
    """The other half of the rule: a real category still replaces a Dewey one."""
    book = pg_storage.add_book(
        isbn13="9780141036144",
        title="Brave New World",
        authors=["Aldous Huxley"],
        bisac_category="823.914",
    )

    pg_storage.bulk_import(
        [
            {
                "book": {
                    "isbn13": "9780141036144",
                    "title": "Brave New World",
                    "author": "Aldous Huxley",
                    "publication_year": 1932,
                    "bisac_category": "FICTION / General",
                    "bisac_main_category": "FICTION",
                    "bisac_sub_category": "General",
                },
                "record": None,
            }
        ]
    )

    updated = pg_storage.get_book_by_id(book["id"])
    assert updated["bisac_category"] == "FICTION / General"
    assert updated["bisac_main_category"] == "FICTION"


def test_find_user_id_by_email_resolves_the_reader_and_refuses_strangers(pg_storage):
    """The MCP service resolves its reader this way, and must not create one.

    An address the database has never seen is a refusal rather than a new
    account: the server reads as one configured reader, so it cannot be talked
    into serving somebody else.
    """
    assert PostgresStorage.find_user_id_by_email("user1@example.com") == 1
    assert PostgresStorage.find_user_id_by_email("user2@example.com") == 2
    assert PostgresStorage.find_user_id_by_email("stranger@example.com") is None

    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        assert conn.execute("SELECT count(*) FROM users").fetchone()[0] == 2


def test_the_rename_migration_left_the_table_indexes_and_constraint_renamed(pg_storage):
    """0004 renames the table, its three indexes and its primary-key constraint.

    Asserted against the schema rather than the rows: a migration that ran but
    left the old index or constraint names behind would still pass every storage
    test, because Postgres does not care what an index is called.
    """
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        tables = {
            row[0] for row in conn.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'").fetchall()
        }
        indexes = {
            row[0]
            for row in conn.execute(
                "SELECT indexname FROM pg_indexes WHERE schemaname = 'public' AND tablename = 'readings'"
            ).fetchall()
        }
        constraints = {
            row[0]
            for row in conn.execute(
                "SELECT conname FROM pg_constraint WHERE conrelid = 'readings'::regclass"
            ).fetchall()
        }

    assert "readings" in tables
    assert "reading_records" not in tables
    assert {"idx_readings_user_id", "idx_readings_status", "idx_readings_book_id"} <= indexes
    assert "readings_pkey" in constraints


def test_a_books_authors_keep_the_order_they_were_entered_in(pg_storage):
    """A Book's authors are its links, in `position` order (ADR-0005).

    William Gibson is created first here, so ordering the links by `author_id` —
    what the reads did before 0006 — would name this Book the other way round.
    """
    pg_storage.add_book(isbn13="9780441013593", title="Neuromancer", authors=["William Gibson"])
    book = pg_storage.add_book(
        isbn13="9780575081567",
        title="The Difference Engine",
        authors=["Bruce Sterling", "William Gibson"],
    )
    pg_storage.add_to_reading_list(book["id"])

    expected = ["Bruce Sterling", "William Gibson"]
    display = "Bruce Sterling, William Gibson"

    for read in (
        pg_storage.get_book_by_id(book["id"]),
        pg_storage.get_book_by_isbn("9780575081567"),
        next(b for b in pg_storage.get_all_books() if b["id"] == book["id"]),
    ):
        assert read["authors"] == expected
        assert read["author"] == display

    assert pg_storage.get_reading_list()[0]["author"] == display

    pg_storage.start_reading(book["id"])
    history = pg_storage.get_reading_history()[0]
    assert history["book_authors"] == expected
    assert history["book_author"] == display


def test_a_book_read_twice_names_each_author_once(pg_storage):
    """A Book read more than once still lists its Author once (#394).

    The collection query joins a Book's Readings and Reading List entries to
    decide what belongs to the reader, and an aggregate over those joins sees
    each Author link once per Reading. Grouping collapsed the Book's row but not
    the repeated name, so a Book read twice was named "Richard Rhodes, Richard
    Rhodes" on every surface fed by `get_all_books()`.
    """
    book = pg_storage.add_book(isbn13="9780374158913", title="Energy", authors=["Richard Rhodes"])
    pg_storage.add_reading(book["id"], "Completed", "2024-01-01", "2024-01-10")
    pg_storage.add_reading(book["id"], "Completed", "2025-01-01", "2025-01-10")

    collection = pg_storage.get_all_books()
    assert [b["id"] for b in collection] == [book["id"]]
    assert collection[0]["authors"] == ["Richard Rhodes"]
    assert collection[0]["author"] == "Richard Rhodes"


def test_several_readings_keep_each_author_once_in_order(pg_storage):
    """Two Readings do not double a co-authored Book's Authors, or reorder them."""
    book = pg_storage.add_book(
        isbn13="9780575081567",
        title="The Difference Engine",
        authors=["Bruce Sterling", "William Gibson"],
    )
    pg_storage.add_to_reading_list(book["id"])
    pg_storage.add_reading(book["id"], "Completed", "2024-01-01", "2024-01-10")
    pg_storage.add_reading(book["id"], "Completed", "2025-02-01", "2025-02-10")

    from_collection = next(b for b in pg_storage.get_all_books() if b["id"] == book["id"])
    assert from_collection["authors"] == ["Bruce Sterling", "William Gibson"]
    assert from_collection["author"] == "Bruce Sterling, William Gibson"


def test_the_covers_run_names_each_author_once(pg_storage):
    """The missing-covers run shares the collection scope and its Author read.

    It returns one row per Book either way, so what a Book with two Readings
    has to prove here is the Authors it carries: the run must name each once.
    """
    book = pg_storage.add_book(isbn13="9780000000301", title="Uncovered", authors=["An Author"])
    pg_storage.add_reading(book["id"], "Completed", "2024-01-01", "2024-01-10")
    pg_storage.add_reading(book["id"], "Completed", "2025-01-01", "2025-01-10")

    missing = pg_storage.get_books_missing_covers()
    assert [b["id"] for b in missing] == [book["id"]]
    assert missing[0]["authors"] == ["An Author"]
    assert missing[0]["author"] == "An Author"


def test_both_adapters_present_a_books_authors_the_same_way(pg_storage):
    """The in-memory adapter and Postgres agree on a Book's authors (ADR-0005)."""
    from book_lamp.services.mock_storage import MockStorage

    authors = ["Bruce Sterling", "William Gibson"]
    book = pg_storage.add_book(isbn13="9780575081567", title="The Difference Engine", authors=authors)
    in_memory = MockStorage().add_book(isbn13="9780575081567", title="The Difference Engine", authors=authors)

    read = pg_storage.get_book_by_id(book["id"])
    assert read["authors"] == in_memory["authors"]
    assert read["author"] == in_memory["author"]


def test_a_books_authors_store_the_parts_their_names_state(pg_storage):
    """The display string stays whole; the parts ride beside it, empty where unclear."""
    book = pg_storage.add_book(
        isbn13="9780575081566",
        title="Structured Names",
        authors=["Jane Austen", "Homer", "Neil Gaiman & Terry Pratchett"],
    )

    read = pg_storage.get_book_by_id(book["id"])

    assert read["author"] == "Jane Austen, Homer, Neil Gaiman & Terry Pratchett"
    assert pg_storage.get_author_name_parts()[book["id"]] == [
        {"given_names": "Jane", "family_name": "Austen"},
        {"given_names": None, "family_name": None},
        {"given_names": None, "family_name": None},
    ]


def test_a_book_may_state_parts_that_its_authors_names_compose(pg_storage):
    """A person's reading of their name is stored, and a different person is not."""
    book = pg_storage.add_book(
        isbn13="9780575081565",
        title="Music",
        authors=["Ludwig van Beethoven"],
        author_parts=[{"given_names": "Ludwig", "family_name": "van Beethoven"}],
    )

    read = pg_storage.get_book_by_id(book["id"])
    assert read["authors"] == ["Ludwig van Beethoven"]
    assert pg_storage.get_author_name_parts()[book["id"]] == [{"given_names": "Ludwig", "family_name": "van Beethoven"}]

    with pytest.raises(ValueError, match="do not read"):
        pg_storage.add_book(
            isbn13="9780575081566",
            title="Not Music",
            authors=["Ludwig van Beethoven"],
            author_parts=[{"given_names": "Jane", "family_name": "Doe"}],
        )
    with pytest.raises(ValueError, match="written together"):
        pg_storage.add_book(
            isbn13="9780575081567",
            title="Half Music",
            authors=["Ludwig van Beethoven"],
            author_parts=[{"given_names": "Ludwig"}],
        )


def test_the_author_shelf_uses_a_stored_family_name(pg_storage):
    """A stored family name orders the shelf; an Author without one keeps the heuristic."""
    from book_lamp.utils.sorting import sort_by_author

    beethoven = pg_storage.add_book(
        isbn13="9780575081564",
        title="Beethoven",
        authors=["Ludwig van Beethoven"],
        author_parts=[{"given_names": "Ludwig", "family_name": "van Beethoven"}],
    )
    king = pg_storage.add_book(isbn13="9780575081563", title="King", authors=["Stephen King"])
    for book in (beethoven, king):
        pg_storage.add_to_reading_list(book["id"])

    ordered = sort_by_author(pg_storage.get_all_books(), author_parts=pg_storage.get_author_name_parts())
    assert [book["title"] for book in ordered] == ["King", "Beethoven"]


def test_0015_backfills_only_the_parts_a_name_states(own_database):
    """A defensible split is stored; a list, a role, one word or extra commas is not."""
    _upgrade_database(own_database, "0013")
    names = [
        "Jane Austen",
        "Austen, Jane",
        "Homer",
        "Neil Gaiman & Terry Pratchett",
        "Editors (ed.)",
        "A, B, C",
    ]
    with psycopg.connect(own_database) as conn:
        for name in names:
            conn.execute("INSERT INTO authors (name) VALUES (%s)", [name])

    _upgrade_database(own_database, "0015")

    with psycopg.connect(own_database) as conn:
        rows = {
            name: (given, family)
            for name, given, family in conn.execute(
                "SELECT name, given_names, family_name FROM authors WHERE name = ANY(%s) ORDER BY name",
                [names],
            )
        }

    assert rows == {
        "A, B, C": (None, None),
        "Austen, Jane": ("Jane", "Austen"),
        "Editors (ed.)": (None, None),
        "Homer": (None, None),
        "Jane Austen": ("Jane", "Austen"),
        "Neil Gaiman & Terry Pratchett": (None, None),
    }


def test_0015_downgrade_drops_the_parts_and_keeps_the_names(own_database):
    """The parts are the only thing added, so removing them restores the old shape."""
    _upgrade_database(own_database, "0015")
    with psycopg.connect(own_database) as conn:
        conn.execute("INSERT INTO authors (name) VALUES ('Jane Austen')")

    _downgrade_database(own_database, "0014")

    with psycopg.connect(own_database) as conn:
        columns = {
            row[0]
            for row in conn.execute("SELECT column_name FROM information_schema.columns WHERE table_name = 'authors'")
        }
        names = [row[0] for row in conn.execute("SELECT name FROM authors WHERE name = 'Jane Austen'")]
        stamped = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]

    assert "given_names" not in columns and "family_name" not in columns
    assert names == ["Jane Austen"]
    assert stamped == "0014"


def test_0008_left_a_required_position_and_no_author_column(pg_storage):
    """The schema 0008 writes, asserted rather than the rows it leaves.

    A migration that ran but left the column, the default or the check behind
    would still pass every storage test, because nothing reads the column any
    more — so the shape is read off the catalogue here.
    """
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        book_columns = {
            row[0]
            for row in conn.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_name = 'books'"
            ).fetchall()
        }
        position = conn.execute(
            "SELECT is_nullable, column_default FROM information_schema.columns "
            "WHERE table_name = 'book_authors' AND column_name = 'position'"
        ).fetchone()
        check = conn.execute(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conrelid = 'book_authors'::regclass AND conname = 'book_authors_position_check'"
        ).fetchone()

    assert "author" not in book_columns
    assert position is not None
    assert position[0] == "NO"
    assert position[1] is None  # nothing may write a link without an order
    assert check is not None
    assert "position" in check[0] and "> 0" in check[0]


@pytest.fixture
def own_database(setup_database, monkeypatch):
    """A database of this test's own, so a migration can be stopped part-way.

    `alembic/env.py` prefers `DATABASE_URL` to the config's URL, so the migrations
    are aimed at this database by aiming that variable at it. The shared pool is
    opened against the test database first: it keeps the conninfo it was built
    with, so nothing reconnects here.
    """
    from book_lamp.services.pg_storage import get_pool

    get_pool()

    server = setup_database.rsplit("/", 1)[0]
    name = f"book_lamp_migration_{uuid4().hex[:8]}"
    with psycopg.connect(f"{server}/postgres", autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{name}"')

    monkeypatch.setenv("DATABASE_URL", f"{server}/{name}")
    try:
        yield f"{server}/{name}"
    finally:
        with psycopg.connect(f"{server}/postgres", autocommit=True) as conn:
            conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def _upgrade_database(url, revision):
    """Run the migrations up to `revision` against the database at `url`."""
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", url)
    command.upgrade(config, revision)


def _downgrade_database(url, revision):
    """Run the migrations down to `revision` against the database at `url`."""
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", url)
    command.downgrade(config, revision)


def _write_book_as_the_release_before_0006_did(url, isbn13, title, author):
    """A Book as that release left it: the string, and links in split order.

    `book_authors` had no `position` then, so its `_update_book_authors` inserted
    one row per name `parse` returned, in that order.
    """
    with psycopg.connect(url) as conn:
        book_id = conn.execute(
            "INSERT INTO books (isbn13, title, author) VALUES (%s, %s, %s) RETURNING id",
            [isbn13, title, author],
        ).fetchone()[0]
        for name in parse(author):
            author_id = conn.execute(
                "INSERT INTO authors (name) VALUES (%s) ON CONFLICT (name) DO UPDATE "
                "SET name = EXCLUDED.name RETURNING id",
                [name],
            ).fetchone()[0]
            conn.execute("INSERT INTO book_authors (book_id, author_id) VALUES (%s, %s)", [book_id, author_id])
    return book_id


def _author_names_in_order(url, isbn13):
    """The names of the authors one Book links to, in `position` order."""
    with psycopg.connect(url) as conn:
        return conn.execute(
            """
            SELECT array_agg(a.name ORDER BY ba.position)
            FROM books b
            JOIN book_authors ba ON ba.book_id = b.id
            JOIN authors a ON a.id = ba.author_id
            WHERE b.isbn13 = %s
            """,
            [isbn13],
        ).fetchone()[0]


def _write_book(url, isbn13, title, authors, thumbnail_url=None):
    """A Book with its author links in the order given, as the schema holds it."""
    with psycopg.connect(url) as conn:
        book_id = conn.execute(
            "INSERT INTO books (isbn13, title, thumbnail_url) VALUES (%s, %s, %s) RETURNING id",
            [isbn13, title, thumbnail_url],
        ).fetchone()[0]
        for position, name in enumerate(authors, start=1):
            author_id = conn.execute(
                "INSERT INTO authors (name) VALUES (%s) ON CONFLICT (name) DO UPDATE "
                "SET name = EXCLUDED.name RETURNING id",
                [name],
            ).fetchone()[0]
            conn.execute(
                "INSERT INTO book_authors (book_id, author_id, position) VALUES (%s, %s, %s)",
                [book_id, author_id, position],
            )
    return book_id


def _wait_for_lock_wait(url):
    """Block until a backend in `url`'s database is waiting for a lock.

    The migration under test is the only writer there while these tests run, so
    an ungranted lock is the migration waiting on a row the test holds. Waiting
    for it to be seen, rather than sleeping, is what proves the lock is taken.
    """
    database = url.rsplit("/", 1)[-1]
    deadline = time.monotonic() + 30
    with psycopg.connect(url) as watcher:
        while time.monotonic() < deadline:
            waiting = watcher.execute(
                "SELECT count(*) FROM pg_locks l "
                "JOIN pg_stat_activity a ON a.pid = l.pid "
                "WHERE NOT l.granted AND a.datname = %s",
                [database],
            ).fetchone()[0]
            if waiting:
                return
            time.sleep(0.05)
    pytest.fail("the migration never waited on the Book's lock")


def test_0007_repairs_the_two_strings_the_splitter_mangled(own_database):
    """The repair reads the string, so what it writes joins back to it exactly."""
    _upgrade_database(own_database, "0005")
    _write_book_as_the_release_before_0006_did(
        own_database, "9781398505292", "A Book", "To Be To Be Confirmed Simon & Schuster"
    )
    _write_book_as_the_release_before_0006_did(
        own_database, "9781785781438", "Another Book", "Sutherland, John, John Crace"
    )
    # A Book whose string really is comma-separated authors, which the splitter
    # read correctly; the repair must leave it alone.
    _write_book_as_the_release_before_0006_did(
        own_database, "9780441013593", "Dune", "Frank Herbert, Kevin J. Anderson, Brian Herbert"
    )

    _upgrade_database(own_database, "head")

    assert _author_names_in_order(own_database, "9781398505292") == ["To Be To Be Confirmed Simon & Schuster"]
    assert _author_names_in_order(own_database, "9781785781438") == ["Sutherland, John", "John Crace"]
    assert _author_names_in_order(own_database, "9780441013593") == [
        "Frank Herbert",
        "Kevin J. Anderson",
        "Brian Herbert",
    ]

    with psycopg.connect(own_database) as conn:
        # The halves the bad split invented are referenced by nothing now, so
        # they go: they named no Book and no person (ADR-0005).
        leftovers = conn.execute(
            "SELECT name FROM authors WHERE name IN "
            "('To Be To Be Confirmed Simon', 'Schuster', 'Sutherland', 'John')"
        ).fetchall()
    assert leftovers == []


def test_0008_numbers_a_link_the_release_before_0006_wrote(own_database):
    """Such a link carries the default 0, and 0008 leaves no link unordered."""
    _upgrade_database(own_database, "0007")
    _write_book_as_the_release_before_0006_did(
        own_database, "9780441013593", "Dune", "Frank Herbert, Kevin J. Anderson, Brian Herbert"
    )
    with psycopg.connect(own_database) as conn:
        assert conn.execute("SELECT DISTINCT position FROM book_authors").fetchall() == [(0,)]

    _upgrade_database(own_database, "head")

    with psycopg.connect(own_database) as conn:
        numbered = conn.execute("""
            SELECT a.name, ba.position
            FROM book_authors ba
            JOIN authors a ON a.id = ba.author_id
            JOIN books b ON b.id = ba.book_id
            WHERE b.isbn13 = '9780441013593'
            ORDER BY ba.position
            """).fetchall()
    assert numbered == [("Frank Herbert", 1), ("Kevin J. Anderson", 2), ("Brian Herbert", 3)]


def test_0009_zeroes_a_rating_on_a_reading_that_never_completed(own_database):
    """Rows written before the rule still carry a score; the repair zeroes it.

    Completed keeps its rating, because that is the reading's verdict. The other
    statuses do not, so the min-rating filter and the rating order cannot select
    a Reading whose score the pages refuse to show.
    """
    _upgrade_database(own_database, "0008")
    with psycopg.connect(own_database) as conn:
        user_id = conn.execute("INSERT INTO users (email) VALUES ('reader@example.com') RETURNING id").fetchone()[0]
        book_id = conn.execute(
            "INSERT INTO books (isbn13, title) VALUES ('9780441013593', 'Dune') RETURNING id"
        ).fetchone()[0]
        for status, rating in (("Completed", 5), ("Abandoned", 3), ("In Progress", 4)):
            conn.execute(
                "INSERT INTO readings (user_id, book_id, status, rating) VALUES (%s, %s, %s, %s)",
                [user_id, book_id, status, rating],
            )

    _upgrade_database(own_database, "head")

    with psycopg.connect(own_database) as conn:
        ratings = dict(conn.execute("SELECT status, rating FROM readings").fetchall())

    assert ratings == {"Completed": 5, "Abandoned": 0, "In Progress": 0}


def test_0008_refuses_a_book_whose_links_cannot_reproduce_its_string(own_database):
    """A Book needing attention stops the drop instead of losing its author."""
    _upgrade_database(own_database, "0007")
    with psycopg.connect(own_database) as conn:
        book_id = conn.execute(
            "INSERT INTO books (isbn13, title, author) VALUES ('9780441013593', 'Dune', 'Frank Herbert') RETURNING id"
        ).fetchone()[0]
        author_id = conn.execute("INSERT INTO authors (name) VALUES ('Somebody Else') RETURNING id").fetchone()[0]
        conn.execute(
            "INSERT INTO book_authors (book_id, author_id, position) VALUES (%s, %s, 1)",
            [book_id, author_id],
        )

    with pytest.raises(RuntimeError, match="Refusing to drop books.author"):
        _upgrade_database(own_database, "head")

    # The refusal is the whole migration, not just the drop: the column is still
    # there and the revision is not stamped.
    with psycopg.connect(own_database) as conn:
        held = conn.execute("SELECT author FROM books WHERE isbn13 = '9780441013593'").fetchone()[0]
        stamped = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    assert held == "Frank Herbert"
    assert stamped == "0007"


@pytest.mark.parametrize(
    ("real_cover", "kept_cover"),
    [
        (None, "http://example.com/duplicate.jpg"),
        # Imports record a missing cover as an empty string, so it must not block
        # the only image from being copied.
        ("", "http://example.com/duplicate.jpg"),
        ("http://example.com/real.jpg", "http://example.com/real.jpg"),
    ],
)
def test_0010_deletes_the_empty_keyed_duplicate_of_the_real_book(own_database, real_cover, kept_cover):
    """#358's two records become one, and the cover one of them holds survives.

    The duplicate is the only record with an image, so deleting it must not take
    the image with it; when both hold one, the real Book's wins.
    """
    _upgrade_database(own_database, "0009")
    _write_book(own_database, "9780008644833", "The Spy in the Archive", ["Gordon Carera"], thumbnail_url=real_cover)
    _write_book(
        own_database,
        "",
        "The Spy in the Archive",
        ["Gordon Carera"],
        thumbnail_url="http://example.com/duplicate.jpg",
    )
    _write_book(own_database, "9780441013593", "Dune", ["Frank Herbert"])

    _upgrade_database(own_database, "head")

    with psycopg.connect(own_database) as conn:
        books = conn.execute("SELECT isbn13, title, thumbnail_url FROM books ORDER BY id").fetchall()
        links = conn.execute("SELECT count(*) FROM book_authors").fetchone()[0]
        stamped = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]

    assert books == [
        ("9780008644833", "The Spy in the Archive", kept_cover),
        ("9780441013593", "Dune", None),
    ]
    assert links == 2
    assert stamped == "0015"


def test_0011_adds_the_column_and_leaves_the_titles_to_the_backfill(own_database):
    """Deferred: a late save by the old instance must not be able to double."""
    _upgrade_database(own_database, "0010")
    titles = {
        "9780000000001": "A History of England in 100 Places: From Stonehenge to the Gherkin",
        "9780000000002": "The Spy in the Archive — A Novel",
        "9780000000003": "Re: Zero",
        "9780000000004": "10:04",
        "9780000000005": "Spider-Man",
        "9780000000006": "Dune Messiah",
    }
    with psycopg.connect(own_database) as conn:
        for isbn, title in titles.items():
            conn.execute("INSERT INTO books (isbn13, title) VALUES (%s, %s)", [isbn, title])

    _upgrade_database(own_database, "head")

    with psycopg.connect(own_database) as conn:
        rows = {
            isbn: (title, subtitle)
            for isbn, title, subtitle in conn.execute("SELECT isbn13, title, subtitle FROM books ORDER BY isbn13")
        }
        stamped = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]

    # Splitting here would race the instance still writing combined titles, so
    # every stored title stays as it is until the backfill script runs.
    assert rows == {isbn: (title, None) for isbn, title in titles.items()}
    assert stamped == "0015"


def test_0010_moves_a_duplicates_history_to_the_real_book(own_database):
    """The reader's history moves with the Book it belongs to.

    A Reading and a queue entry that only the duplicate holds move to the real
    Book, so deleting the duplicate cannot take them with it.
    """
    _upgrade_database(own_database, "0009")
    real_id = _write_book(own_database, "9780008644833", "The Spy in the Archive", ["Gordon Carera"])
    duplicate_id = _write_book(own_database, "", "The Spy in the Archive", ["Gordon Carera"])
    with psycopg.connect(own_database) as conn:
        user_id = conn.execute("INSERT INTO users (email) VALUES ('reader@example.com') RETURNING id").fetchone()[0]
        conn.execute(
            "INSERT INTO readings (user_id, book_id, status, rating) VALUES (%s, %s, 'Completed', 5)",
            [user_id, duplicate_id],
        )
        conn.execute(
            "INSERT INTO reading_list (user_id, book_id) VALUES (%s, %s)",
            [user_id, duplicate_id],
        )

    _upgrade_database(own_database, "head")

    with psycopg.connect(own_database) as conn:
        readings = conn.execute("SELECT book_id, status, rating FROM readings").fetchall()
        queued = conn.execute("SELECT book_id FROM reading_list").fetchall()
        duplicate = conn.execute("SELECT count(*) FROM books WHERE btrim(isbn13) = ''").fetchone()[0]
        stamped = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    assert readings == [(real_id, "Completed", 5)]
    assert queued == [(real_id,)]
    assert duplicate == 0
    assert stamped == "0015"


def test_0010_keeps_a_queue_entry_the_reader_already_has_for_the_real_book(own_database):
    """Queueing both records leaves one entry, at the position it already had.

    The move inserts what the duplicate's queue held, so a reader who already
    queued the real Book must keep that entry rather than gaining a second one
    ahead of, or behind, the rest of their list.
    """
    _upgrade_database(own_database, "0009")
    real_id = _write_book(own_database, "9780008644833", "The Spy in the Archive", ["Gordon Carera"])
    duplicate_id = _write_book(own_database, "", "The Spy in the Archive", ["Gordon Carera"])
    with psycopg.connect(own_database) as conn:
        user_id = conn.execute("INSERT INTO users (email) VALUES ('reader@example.com') RETURNING id").fetchone()[0]
        conn.execute("INSERT INTO reading_list (user_id, book_id, position) VALUES (%s, %s, 1)", [user_id, real_id])
        conn.execute(
            "INSERT INTO reading_list (user_id, book_id, position) VALUES (%s, %s, 2)", [user_id, duplicate_id]
        )

    _upgrade_database(own_database, "head")

    with psycopg.connect(own_database) as conn:
        queued = conn.execute("SELECT book_id, position FROM reading_list").fetchall()
        stamped = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    assert queued == [(real_id, 1)]
    assert stamped == "0015"


def test_0010_does_not_deadlock_a_reading_started_while_it_runs(own_database):
    """`start_reading()` takes the queue row and then the Book; so must this.

    The reader deletes its Reading List entry and stays open, exactly as
    `start_reading()` does before it inserts the Reading. A migration that took
    the Book lock first would then wait on that queue row while the reader's
    insert waits on the Book: a deadlock, which Postgres resolves by aborting
    one of the two. Moving the queue before the Book locks leaves the reader
    free to finish, and the Reading it saves moves with the rest.
    """
    _upgrade_database(own_database, "0009")
    real_id = _write_book(own_database, "9780008644833", "The Spy in the Archive", ["Gordon Carera"])
    duplicate_id = _write_book(own_database, "", "The Spy in the Archive", ["Gordon Carera"])
    with psycopg.connect(own_database) as conn:
        user_id = conn.execute("INSERT INTO users (email) VALUES ('reader@example.com') RETURNING id").fetchone()[0]
        conn.execute("INSERT INTO reading_list (user_id, book_id) VALUES (%s, %s)", [user_id, duplicate_id])

    reader = psycopg.connect(own_database)
    failure = []
    try:
        # The queue row is deleted but the request's transaction stays open.
        reader.execute("DELETE FROM reading_list WHERE user_id = %s AND book_id = %s", [user_id, duplicate_id])

        def migrate():
            try:
                _upgrade_database(own_database, "head")
            except Exception as exc:  # pragma: no cover - the repair must not fail
                failure.append(exc)

        worker = threading.Thread(target=migrate)
        worker.start()

        # Wait until the migration is blocked on the queue row this request
        # holds, then save the Reading as start_reading() would. Under the old
        # order that insert waited on the Book the migration had already locked.
        _wait_for_lock_wait(own_database)
        reader.execute(
            "INSERT INTO readings (user_id, book_id, status) VALUES (%s, %s, 'In Progress')",
            [user_id, duplicate_id],
        )
        reader.commit()
        worker.join(timeout=30)
        assert not worker.is_alive(), "the migration did not finish"
    finally:
        reader.close()

    assert not failure, f"the migration failed: {failure}"

    with psycopg.connect(own_database) as conn:
        readings = conn.execute("SELECT book_id, status FROM readings").fetchall()
        queued = conn.execute("SELECT book_id FROM reading_list").fetchall()
        duplicate = conn.execute("SELECT count(*) FROM books WHERE btrim(isbn13) = ''").fetchone()[0]
        stamped = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    assert readings == [(real_id, "In Progress")]
    assert queued == []
    assert duplicate == 0
    assert stamped == "0015"


def test_0010_folds_a_reading_logged_against_both_records(own_database):
    """The same read on both records is one entry, left on the real Book."""
    _upgrade_database(own_database, "0009")
    real_id = _write_book(own_database, "9780008644833", "The Spy in the Archive", ["Gordon Carera"])
    duplicate_id = _write_book(own_database, "", "The Spy in the Archive", ["Gordon Carera"])
    with psycopg.connect(own_database) as conn:
        user_id = conn.execute("INSERT INTO users (email) VALUES ('reader@example.com') RETURNING id").fetchone()[0]
        for book_id in (real_id, duplicate_id):
            conn.execute(
                "INSERT INTO readings (user_id, book_id, status, rating, start_date, end_date) "
                "VALUES (%s, %s, 'Completed', 4, DATE '2026-07-30', DATE '2026-08-12')",
                [user_id, book_id],
            )

    _upgrade_database(own_database, "head")

    with psycopg.connect(own_database) as conn:
        readings = conn.execute("SELECT book_id, status, rating FROM readings").fetchall()
        duplicate = conn.execute("SELECT count(*) FROM books WHERE btrim(isbn13) = ''").fetchone()[0]
        stamped = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    assert readings == [(real_id, "Completed", 4)]
    assert duplicate == 0
    assert stamped == "0015"


def test_0010_folds_a_reread_logged_against_both_records(own_database):
    """Every duplicate Reading folds into its own match on the survivor.

    Two identical Readings on each record are a re-read logged twice. Pairing
    them one for one folds both and the repair finishes; folding only the
    duplicate's first would leave one behind and refuse a history it can fully
    account for.
    """
    _upgrade_database(own_database, "0009")
    real_id = _write_book(own_database, "9780008644833", "The Spy in the Archive", ["Gordon Carera"])
    duplicate_id = _write_book(own_database, "", "The Spy in the Archive", ["Gordon Carera"])
    with psycopg.connect(own_database) as conn:
        user_id = conn.execute("INSERT INTO users (email) VALUES ('reader@example.com') RETURNING id").fetchone()[0]
        for book_id in (real_id, duplicate_id):
            for _ in range(2):
                conn.execute(
                    "INSERT INTO readings (user_id, book_id, status, rating, start_date, end_date) "
                    "VALUES (%s, %s, 'Completed', 4, DATE '2026-07-30', DATE '2026-08-12')",
                    [user_id, book_id],
                )

    _upgrade_database(own_database, "head")

    with psycopg.connect(own_database) as conn:
        readings = conn.execute("SELECT book_id, status FROM readings").fetchall()
        duplicate = conn.execute("SELECT count(*) FROM books WHERE btrim(isbn13) = ''").fetchone()[0]
        stamped = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    assert readings == [(real_id, "Completed"), (real_id, "Completed")]
    assert duplicate == 0
    assert stamped == "0015"


def test_0010_pairs_each_duplicate_reading_with_its_own_match(own_database):
    """A match is found per Reading, not only for the duplicate's first one.

    The same two Readings sit in the opposite order on each record, so the
    duplicate's later Reading matches the survivor's earlier one. Pairing per
    Reading folds both; matching only the duplicate's earliest would fold the
    one that happens to line up and refuse a history that pairs exactly.
    """
    _upgrade_database(own_database, "0009")
    real_id = _write_book(own_database, "9780008644833", "The Spy in the Archive", ["Gordon Carera"])
    duplicate_id = _write_book(own_database, "", "The Spy in the Archive", ["Gordon Carera"])
    with psycopg.connect(own_database) as conn:
        user_id = conn.execute("INSERT INTO users (email) VALUES ('reader@example.com') RETURNING id").fetchone()[0]
        # The same two Readings, logged in the opposite order on each record.
        for book_id, statuses in ((real_id, ("Abandoned", "Completed")), (duplicate_id, ("Completed", "Abandoned"))):
            for status in statuses:
                conn.execute(
                    "INSERT INTO readings (user_id, book_id, status, rating, start_date, end_date) "
                    "VALUES (%s, %s, %s, %s, DATE '2026-07-30', DATE '2026-08-12')",
                    [user_id, book_id, status, 4 if status == "Completed" else 0],
                )

    _upgrade_database(own_database, "head")

    with psycopg.connect(own_database) as conn:
        readings = conn.execute("SELECT book_id, status FROM readings ORDER BY id").fetchall()
        duplicate = conn.execute("SELECT count(*) FROM books WHERE btrim(isbn13) = ''").fetchone()[0]
        stamped = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    assert readings == [(real_id, "Abandoned"), (real_id, "Completed")]
    assert duplicate == 0
    assert stamped == "0015"


def test_0010_keeps_a_rating_edited_while_the_fold_runs(own_database):
    """update_reading() rewrites a Reading without taking its Book's lock.

    An edit can raise the duplicate's rating while the fold compares Readings.
    The fold must see what the edit committed, not the snapshot it started from,
    and refuse a Reading that no longer matches the survivor rather than folding
    the newly saved rating away.
    """
    _upgrade_database(own_database, "0009")
    real_id = _write_book(own_database, "9780008644833", "The Spy in the Archive", ["Gordon Carera"])
    duplicate_id = _write_book(own_database, "", "The Spy in the Archive", ["Gordon Carera"])
    with psycopg.connect(own_database) as conn:
        user_id = conn.execute("INSERT INTO users (email) VALUES ('reader@example.com') RETURNING id").fetchone()[0]
        reading_ids = {}
        for book_id in (real_id, duplicate_id):
            reading_ids[book_id] = conn.execute(
                "INSERT INTO readings (user_id, book_id, status, rating, start_date, end_date) "
                "VALUES (%s, %s, 'Completed', 4, DATE '2026-07-30', DATE '2026-08-12') RETURNING id",
                [user_id, book_id],
            ).fetchone()[0]

    editor = psycopg.connect(own_database)
    failure = []
    try:
        # Like the update endpoint: keyed by the Reading, so it needs no Book lock.
        editor.execute("UPDATE readings SET rating = 5 WHERE id = %s", [reading_ids[duplicate_id]])

        def migrate():
            try:
                _upgrade_database(own_database, "head")
            except Exception as exc:  # the refusal is the expected outcome
                failure.append(exc)

        worker = threading.Thread(target=migrate)
        worker.start()

        # Wait until the fold is blocked on this row, then let the edit commit
        # so the fold has to compare against the rating that was saved.
        _wait_for_lock_wait(own_database)
        editor.commit()
        worker.join(timeout=30)
        assert not worker.is_alive(), "the migration did not finish"
    finally:
        editor.close()

    assert failure, "the migration folded the rating the edit saved"
    assert "differ" in str(failure[0])

    with psycopg.connect(own_database) as conn:
        readings = conn.execute("SELECT book_id, rating FROM readings ORDER BY id").fetchall()
        stamped = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    assert readings == [(real_id, 4), (duplicate_id, 5)]
    assert stamped == "0009"


def test_0010_refuses_a_reading_that_differs_from_the_real_books(own_database):
    """Two different readings of one work are a person's merge, not a fold."""
    _upgrade_database(own_database, "0009")
    real_id = _write_book(own_database, "9780008644833", "The Spy in the Archive", ["Gordon Carera"])
    duplicate_id = _write_book(own_database, "", "The Spy in the Archive", ["Gordon Carera"])
    with psycopg.connect(own_database) as conn:
        user_id = conn.execute("INSERT INTO users (email) VALUES ('reader@example.com') RETURNING id").fetchone()[0]
        conn.execute(
            "INSERT INTO readings (user_id, book_id, status) VALUES (%s, %s, 'Completed')",
            [user_id, real_id],
        )
        conn.execute(
            "INSERT INTO readings (user_id, book_id, status) VALUES (%s, %s, 'Abandoned')",
            [user_id, duplicate_id],
        )

    with pytest.raises(RuntimeError, match="differ"):
        _upgrade_database(own_database, "head")

    # The refusal is the whole migration: neither the Book nor either Reading
    # has moved, and the revision is not stamped.
    with psycopg.connect(own_database) as conn:
        held = conn.execute("SELECT count(*) FROM books WHERE btrim(isbn13) = ''").fetchone()[0]
        readings = conn.execute("SELECT count(*) FROM readings").fetchone()[0]
        stamped = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    assert held == 1
    assert readings == 2
    assert stamped == "0009"


@pytest.mark.parametrize(
    ("title", "authors", "reason"),
    [
        ("A Different Book", ["Gordon Carera"], "its title differs"),
        ("The Spy in the Archive", ["Somebody Else"], "its authors differ"),
    ],
)
def test_0010_refuses_an_empty_keyed_book_that_is_not_the_duplicate(own_database, title, authors, reason):
    """An ISBN-less Book this repair does not recognise is a person's call."""
    _upgrade_database(own_database, "0009")
    _write_book(own_database, "9780008644833", "The Spy in the Archive", ["Gordon Carera"])
    _write_book(own_database, "", title, authors)

    with pytest.raises(RuntimeError, match=reason):
        _upgrade_database(own_database, "head")

    with psycopg.connect(own_database) as conn:
        held = conn.execute("SELECT title FROM books WHERE btrim(isbn13) = ''").fetchall()
        stamped = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    assert held == [(title,)]
    assert stamped == "0009"


def test_0010_refuses_when_the_real_book_is_missing(own_database):
    """With no ISBN-ed record there is nothing to confirm the duplicate against."""
    _upgrade_database(own_database, "0009")
    _write_book(own_database, "", "The Spy in the Archive", ["Gordon Carera"])

    with pytest.raises(RuntimeError, match="is not in the catalogue"):
        _upgrade_database(own_database, "head")

    with psycopg.connect(own_database) as conn:
        held = conn.execute("SELECT count(*) FROM books").fetchone()[0]
        stamped = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    assert held == 1
    assert stamped == "0009"


def test_0010_is_a_no_op_when_no_isbn_less_book_remains(own_database):
    """The repair may already have happened by hand; it must then do nothing."""
    _upgrade_database(own_database, "0009")
    _write_book(own_database, "9780008644833", "The Spy in the Archive", ["Gordon Carera"])

    _upgrade_database(own_database, "head")

    with psycopg.connect(own_database) as conn:
        books = conn.execute("SELECT isbn13, title FROM books").fetchall()
        stamped = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    assert books == [("9780008644833", "The Spy in the Archive")]
    assert stamped == "0015"


def test_0010_does_not_lose_a_reading_saved_while_it_runs(own_database):
    """A deployment serves requests while migrations run (DEPLOYMENT.md).

    The Reading is inserted but its transaction stays open while the migration
    starts, so a migration that moved history before the commit would see none
    and then cascade the Reading away with the duplicate. Because the candidate
    is locked first, the migration waits; once the Reading commits it moves to
    the surviving Book. The commit happens only once the migration is seen
    waiting on that lock; without the lock nothing waits and the Reading is
    deleted, so the assertions below fail.
    """
    _upgrade_database(own_database, "0009")
    real_id = _write_book(own_database, "9780008644833", "The Spy in the Archive", ["Gordon Carera"])
    duplicate_id = _write_book(own_database, "", "The Spy in the Archive", ["Gordon Carera"])

    reader = psycopg.connect(own_database)
    failure = []
    try:
        user_id = reader.execute("INSERT INTO users (email) VALUES ('reader@example.com') RETURNING id").fetchone()[0]
        reader.execute(
            "INSERT INTO readings (user_id, book_id, status) VALUES (%s, %s, 'In Progress')",
            [user_id, duplicate_id],
        )

        def migrate():
            try:
                _upgrade_database(own_database, "head")
            except Exception as exc:  # pragma: no cover - the repair must not fail
                failure.append(exc)

        worker = threading.Thread(target=migrate)
        worker.start()

        # The migration cannot get past the Book this transaction holds, so wait
        # for its ungranted lock before committing. The wait is observed rather
        # than timed, so the test proves the lock is taken before history moves.
        _wait_for_lock_wait(own_database)
        reader.commit()
        worker.join(timeout=30)
        assert not worker.is_alive(), "the migration did not finish"
    finally:
        reader.close()

    assert not failure, f"the migration failed: {failure}"

    with psycopg.connect(own_database) as conn:
        readings = conn.execute("SELECT book_id, status FROM readings").fetchall()
        duplicate = conn.execute("SELECT count(*) FROM books WHERE btrim(isbn13) = ''").fetchone()[0]
        stamped = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    assert readings == [(real_id, "In Progress")]
    assert duplicate == 0
    assert stamped == "0015"


def test_0010_refuses_when_an_edit_changes_the_real_books_isbn_mid_migration(own_database):
    """An edit can move the survivor after the duplicate was matched to it.

    Deployments still serve edits while migrations run, and an edit may change a
    Book's ISBN. If that commit lands between the survivor being matched and the
    cover being copied, an ISBN-keyed copy would find nothing to update while the
    duplicate, holding the only image, was still deleted. The survivor is locked
    for the whole copy, so the match and the write see the same row: here the
    ISBN moves and the repair refuses instead of losing the image.
    """
    _upgrade_database(own_database, "0009")
    real_id = _write_book(own_database, "9780008644833", "The Spy in the Archive", ["Gordon Carera"])
    _write_book(
        own_database,
        "",
        "The Spy in the Archive",
        ["Gordon Carera"],
        thumbnail_url="http://example.com/duplicate.jpg",
    )

    editor = psycopg.connect(own_database)
    failure = []
    try:
        # Like the update endpoint: keyed by id, so the row keeps its identity
        # while its ISBN changes. Uncommitted, so the migration must wait.
        editor.execute("UPDATE books SET isbn13 = '9780441013593' WHERE id = %s", [real_id])

        def migrate():
            try:
                _upgrade_database(own_database, "head")
            except Exception as exc:  # the refusal is the expected outcome
                failure.append(exc)

        worker = threading.Thread(target=migrate)
        worker.start()

        # Wait until the migration is blocked on the row this edit holds, then
        # let the edit commit so the migration sees the Book under its new ISBN.
        _wait_for_lock_wait(own_database)
        editor.commit()
        worker.join(timeout=30)
        assert not worker.is_alive(), "the migration did not finish"
    finally:
        editor.close()

    assert failure, "the migration copied nothing and deleted the duplicate anyway"
    assert "is not in the catalogue" in str(failure[0])

    with psycopg.connect(own_database) as conn:
        books = conn.execute("SELECT isbn13, thumbnail_url FROM books ORDER BY id").fetchall()
        stamped = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    assert books == [
        ("9780441013593", None),
        ("", "http://example.com/duplicate.jpg"),
    ]
    assert stamped == "0009"


def test_0010_refuses_when_a_duplicates_isbn_moves_while_the_queue_moves(own_database):
    """The queue moves before the Books are locked, so the candidates are re-read.

    An edit can give the duplicate an ISBN while the Reading List transfer runs.
    Its entry has by then already moved to the survivor, while the row itself is
    no longer one this repair deletes, so the migration refuses and the move
    rolls back instead of leaving the entry on a Book it has to keep.
    """
    _upgrade_database(own_database, "0009")
    real_id = _write_book(own_database, "9780008644833", "The Spy in the Archive", ["Gordon Carera"])
    duplicate_id = _write_book(own_database, "", "The Spy in the Archive", ["Gordon Carera"])
    with psycopg.connect(own_database) as conn:
        user_id = conn.execute("INSERT INTO users (email) VALUES ('reader@example.com') RETURNING id").fetchone()[0]
        conn.execute("INSERT INTO reading_list (user_id, book_id) VALUES (%s, %s)", [user_id, duplicate_id])

    # A request still holding this queue row stops the transfer part-way through,
    # which is the window an edit lands in.
    holder = psycopg.connect(own_database)
    failure = []
    try:
        holder.execute(
            "SELECT 1 FROM reading_list WHERE user_id = %s AND book_id = %s FOR UPDATE",
            [user_id, duplicate_id],
        )

        def migrate():
            try:
                _upgrade_database(own_database, "head")
            except Exception as exc:  # the refusal is the expected outcome
                failure.append(exc)

        worker = threading.Thread(target=migrate)
        worker.start()

        # The candidate was read before this edit commits and is re-read after
        # it, so the two disagree and the repair must not go on.
        _wait_for_lock_wait(own_database)
        with psycopg.connect(own_database) as editor:
            editor.execute("UPDATE books SET isbn13 = '9780441013593' WHERE id = %s", [duplicate_id])
        holder.commit()
        worker.join(timeout=30)
        assert not worker.is_alive(), "the migration did not finish"
    finally:
        holder.close()

    assert failure, "the migration moved the queue entry and repaired around the edit"
    assert "catalogue changed while the Reading List moved" in str(failure[0])

    with psycopg.connect(own_database) as conn:
        books = conn.execute("SELECT id, isbn13 FROM books ORDER BY id").fetchall()
        queued = conn.execute("SELECT book_id FROM reading_list").fetchall()
        stamped = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    assert books == [(real_id, "9780008644833"), (duplicate_id, "9780441013593")]
    assert queued == [(duplicate_id,)]
    assert stamped == "0009"


def test_0010_refuses_when_the_real_book_moves_to_another_row_mid_migration(own_database):
    """The queue moves to an id; if REAL_ISBN lands on another row, refuse.

    An edit can change the surviving Book's ISBN while the Reading List transfer
    runs, and another row can take that ISBN. The entries were moved to the id
    matched before that, which is no longer the row this repair keeps, so the
    migration refuses and the move rolls back.
    """
    _upgrade_database(own_database, "0009")
    real_id = _write_book(own_database, "9780008644833", "The Spy in the Archive", ["Gordon Carera"])
    duplicate_id = _write_book(own_database, "", "The Spy in the Archive", ["Gordon Carera"])
    other_id = _write_book(own_database, "9780141036144", "Brave New World", ["Aldous Huxley"])
    with psycopg.connect(own_database) as conn:
        user_id = conn.execute("INSERT INTO users (email) VALUES ('reader@example.com') RETURNING id").fetchone()[0]
        conn.execute("INSERT INTO reading_list (user_id, book_id) VALUES (%s, %s)", [user_id, duplicate_id])

    holder = psycopg.connect(own_database)
    failure = []
    try:
        holder.execute(
            "SELECT 1 FROM reading_list WHERE user_id = %s AND book_id = %s FOR UPDATE",
            [user_id, duplicate_id],
        )

        def migrate():
            try:
                _upgrade_database(own_database, "head")
            except Exception as exc:  # the refusal is the expected outcome
                failure.append(exc)

        worker = threading.Thread(target=migrate)
        worker.start()

        # Wait until the transfer is under way, then move the ISBN the repair
        # matched on to a different row while the queue entries sit on the old
        # one.
        _wait_for_lock_wait(own_database)
        with psycopg.connect(own_database) as editor:
            editor.execute("UPDATE books SET isbn13 = '9780441013593' WHERE id = %s", [real_id])
            editor.execute("UPDATE books SET isbn13 = '9780008644833' WHERE id = %s", [other_id])
        holder.commit()
        worker.join(timeout=30)
        assert not worker.is_alive(), "the migration did not finish"
    finally:
        holder.close()

    assert failure, "the migration moved the queue entry onto a Book it keeps"
    assert "catalogue changed while the Reading List moved" in str(failure[0])

    with psycopg.connect(own_database) as conn:
        books = conn.execute("SELECT id, isbn13 FROM books ORDER BY id").fetchall()
        queued = conn.execute("SELECT book_id FROM reading_list").fetchall()
        stamped = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    assert books == [
        (real_id, "9780441013593"),
        (duplicate_id, ""),
        (other_id, "9780008644833"),
    ]
    assert queued == [(duplicate_id,)]
    assert stamped == "0009"


def test_the_missing_covers_run_reads_and_writes_only_covers(pg_storage):
    """The missing-covers run's storage seam, against real Postgres.

    A cover is missing when both fields are NULL or blank; the read is scoped to
    the collection and the ids asked for; the write never touches another field.
    """
    covered = pg_storage.add_book(
        isbn13="9780000000101",
        title="Covered",
        authors=["A"],
        publisher="Kept House",
        thumbnail_url="https://example.com/old.jpg",
    )
    missing = pg_storage.add_book(isbn13="9780000000102", title="Missing", authors=["B"], publisher="Kept House")
    blank = pg_storage.add_book(isbn13="9780000000103", title="Blank", authors=["C"], thumbnail_url="   ")
    for book in (covered, missing, blank):
        pg_storage.add_to_reading_list(book["id"])

    missing_ids = {book["id"] for book in pg_storage.get_books_missing_covers()}
    assert missing_ids == {missing["id"], blank["id"]}

    scoped = pg_storage.get_books_missing_covers([missing["id"], covered["id"]])
    assert {book["id"] for book in scoped} == {missing["id"]}

    assert pg_storage.set_book_cover(
        missing["id"],
        "9780000000102",
        thumbnail_url="https://example.com/new-M.jpg",
        cover_url="https://example.com/new-L.jpg",
    )

    kept = pg_storage.get_book_by_id(covered["id"])
    assert kept["thumbnail_url"] == "https://example.com/old.jpg"
    assert kept["publisher"] == "Kept House"

    filled = pg_storage.get_book_by_id(missing["id"])
    assert filled["thumbnail_url"] == "https://example.com/new-M.jpg"
    assert filled["cover_url"] == "https://example.com/new-L.jpg"
    assert filled["title"] == "Missing"
    assert filled["publisher"] == "Kept House"

    # A cover on a host that serves placeholders is included in the read, and
    # may be replaced once the run has fingerprinted it as one.
    placeholder_url = "https://images.penguinrandomhouse.com/cover/9780000000105"
    placeholder_book = pg_storage.add_book(
        isbn13="9780000000105",
        title="Placeholder",
        authors=["D"],
        thumbnail_url=placeholder_url,
    )
    pg_storage.add_to_reading_list(placeholder_book["id"])
    widened = {
        book["id"] for book in pg_storage.get_books_missing_covers(placeholder_hosts=["images.penguinrandomhouse.com"])
    }
    assert placeholder_book["id"] in widened
    assert placeholder_book["id"] not in {book["id"] for book in pg_storage.get_books_missing_covers()}
    assert not pg_storage.set_book_cover(
        placeholder_book["id"], "9780000000105", thumbnail_url="https://example.com/real.jpg"
    )
    assert pg_storage.set_book_cover(
        placeholder_book["id"],
        "9780000000105",
        thumbnail_url="https://example.com/real.jpg",
        replace_urls=[placeholder_url],
    )

    # A real cover saved mid-run is never overwritten just because the other
    # field still holds a placeholder.
    stuck = pg_storage.add_book(
        isbn13="9780000000106",
        title="Stuck",
        authors=["E"],
        thumbnail_url=f"{placeholder_url}/thumb",
        cover_url=f"{placeholder_url}/cover",
    )
    pg_storage.add_to_reading_list(stuck["id"])
    assert pg_storage.set_book_cover(
        stuck["id"],
        "9780000000106",
        thumbnail_url="https://example.com/reader.jpg",
        cover_url="https://example.com/reader2.jpg",
        replace_urls=[f"{placeholder_url}/thumb", f"{placeholder_url}/cover"],
    )
    assert not pg_storage.set_book_cover(
        stuck["id"],
        "9780000000106",
        thumbnail_url="https://example.com/run.jpg",
        replace_urls=[f"{placeholder_url}/thumb"],
    )

    still_missing = {book["id"] for book in pg_storage.get_books_missing_covers()}
    assert still_missing == {blank["id"]}

    # A cover added while the run was looking is not replaced.
    assert not pg_storage.set_book_cover(
        missing["id"],
        "9780000000102",
        thumbnail_url="https://example.com/later.jpg",
    )
    assert pg_storage.get_book_by_id(missing["id"])["thumbnail_url"] == "https://example.com/new-M.jpg"

    # A cover the lookup found for an ISBN the row no longer has is not written:
    # the reader corrected the edition while the run was looking.
    assert not pg_storage.set_book_cover(
        blank["id"],
        "9780000000104",
        thumbnail_url="https://example.com/stale.jpg",
    )
    assert pg_storage.get_book_by_id(blank["id"])["thumbnail_url"] == "   "


def test_a_binding_is_cleared_only_when_the_edit_says_so(pg_storage):
    """A blank is a clear only when supplied; a lookup without one keeps it."""
    book = pg_storage.add_book(
        isbn13="9780000000110",
        title="A Book",
        authors=["An Author"],
        physical_format="Paperback",
    )

    # An edit that says nothing about the format leaves it standing.
    pg_storage.update_book(
        book_id=book["id"],
        isbn13=book["isbn13"],
        title=book["title"],
        authors=["An Author"],
    )
    assert pg_storage.get_book_by_id(book["id"])["physical_format"] == "Paperback"

    # A provider lookup with no binding does not erase the reader's choice.
    pg_storage.add_book(
        isbn13="9780000000110",
        title="A Book",
        authors=["An Author"],
    )
    assert pg_storage.get_book_by_id(book["id"])["physical_format"] == "Paperback"

    # The edit form's "Not recorded" is an explicit clear.
    pg_storage.update_book(
        book_id=book["id"],
        isbn13=book["isbn13"],
        title=book["title"],
        authors=["An Author"],
        physical_format=None,
        physical_format_provided=True,
    )
    assert pg_storage.get_book_by_id(book["id"])["physical_format"] is None

    pg_storage.update_book(
        book_id=book["id"],
        isbn13=book["isbn13"],
        title=book["title"],
        authors=["An Author"],
        physical_format="Ebook",
        physical_format_provided=True,
    )
    assert pg_storage.get_book_by_id(book["id"])["physical_format"] == "Ebook"


def test_a_provider_binding_fills_a_legacy_gap_and_never_replaces_a_choice(pg_storage):
    """A real stored binding stands; a stored media type is a gap."""
    book = pg_storage.add_book(
        isbn13="9780000000127",
        title="A Book",
        authors=["An Author"],
        physical_format="Perfect Paperback",
    )
    # A provider spelling is stored as the label the edit form offers.
    assert pg_storage.get_book_by_id(book["id"])["physical_format"] == "Paperback"

    # A later lookup carrying a binding does not replace the stored one.
    pg_storage.add_book(
        isbn13="9780000000127",
        title="A Book",
        authors=["An Author"],
        physical_format="Ebook",
    )
    assert pg_storage.get_book_by_id(book["id"])["physical_format"] == "Paperback"

    # An old row may hold Google's media type; a real binding may replace it.
    gap = pg_storage.add_book(isbn13="9780000000134", title="Another Book", authors=["An Author"])
    with pg_storage.pool.connection() as conn:
        conn.execute("UPDATE books SET physical_format = 'BOOK' WHERE id = %s", [gap["id"]])
    pg_storage.add_book(
        isbn13="9780000000134",
        title="Another Book",
        authors=["An Author"],
        physical_format="Hardback",
    )
    assert pg_storage.get_book_by_id(gap["id"])["physical_format"] == "Hardback"


def test_a_book_subject_list_survives_and_an_edit_can_replace_it(pg_storage):
    subjects = [
        {"category": "FICTION / Mystery", "main": "FICTION", "sub": "Mystery"},
        {"category": "MURDER", "main": "MURDER", "sub": None},
    ]
    book = pg_storage.add_book(
        isbn13="9780000002228",
        title="A Mystery",
        authors=["An Author"],
        subjects=subjects,
    )

    assert pg_storage.get_book_by_id(book["id"])["subjects"] == subjects

    # An edit that says nothing about subjects leaves the list standing.
    pg_storage.update_book(
        book_id=book["id"],
        isbn13=book["isbn13"],
        title=book["title"],
        authors=["An Author"],
    )
    assert pg_storage.get_book_by_id(book["id"])["subjects"] == subjects

    # A stored provider list replaces the list, and its first entry becomes the
    # legacy triple older surfaces read.
    pg_storage.update_book(
        book_id=book["id"],
        isbn13=book["isbn13"],
        title=book["title"],
        authors=["An Author"],
        subjects=[{"category": "HISTORY / Europe", "main": "HISTORY", "sub": "Europe"}],
    )
    updated = pg_storage.get_book_by_id(book["id"])
    assert updated["subjects"] == [{"category": "HISTORY / Europe", "main": "HISTORY", "sub": "Europe"}]
    assert updated["bisac_category"] == "HISTORY / Europe"
    assert updated["bisac_main_category"] == "HISTORY"


def test_0012_adds_the_subject_list_and_leaves_legacy_rows_to_the_read_fallback(own_database):
    """The new column starts empty; a legacy row's subject stays in its columns.

    `subjects_for_book` reads those columns when the list is empty, so the
    migration does not need to rewrite data and its behaviour cannot drift with
    the application's normalisation.
    """
    _upgrade_database(own_database, "0011")
    book_id = _write_book(own_database, "9780000002228", "A Mystery", ["An Author"])
    with psycopg.connect(own_database) as conn:
        conn.execute(
            "UPDATE books SET bisac_category = %s, bisac_main_category = %s WHERE id = %s",
            ["FICTION / Mystery", "FICTION", book_id],
        )

    _upgrade_database(own_database, "head")

    with psycopg.connect(own_database) as conn:
        (subjects,) = conn.execute("SELECT subjects FROM books WHERE id = %s", [book_id]).fetchone()
        stamped = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]

    assert subjects == []
    assert stamped == "0015"


def test_a_bulk_refresh_merges_subjects_and_names_the_stored_first(pg_storage):
    """A refresh adds subjects; the legacy triple still names the first entry.

    This is the production path for a provider refresh, and it must agree with
    the in-memory adapter's upsert.
    """
    book = pg_storage.add_book(
        isbn13="9780000002235",
        title="A History",
        authors=["An Author"],
        bisac_category="HISTORY / Europe",
        bisac_main_category="HISTORY",
        bisac_sub_category="Europe",
    )

    pg_storage.bulk_import(
        [
            {
                "book": {
                    "isbn13": book["isbn13"],
                    "title": "A History",
                    "author": "An Author",
                    "publication_year": None,
                    "subjects": [{"category": "SCIENCE", "main": "SCIENCE", "sub": None}],
                },
                "record": None,
            }
        ]
    )

    stored = pg_storage.get_book_by_id(book["id"])
    assert [subject["main"] for subject in stored["subjects"]] == ["HISTORY", "SCIENCE"]
    assert stored["bisac_category"] == "HISTORY / Europe"
    assert stored["bisac_main_category"] == "HISTORY"


def test_an_edit_that_changes_the_category_replaces_the_subject_list(pg_storage):
    """A reader's new category is what the page and filter show next."""
    book = pg_storage.add_book(
        isbn13="9780000002249",
        title="A Mystery",
        authors=["An Author"],
        subjects=[
            {"category": "FICTION / Mystery", "main": "FICTION", "sub": "Mystery"},
            {"category": "MURDER", "main": "MURDER", "sub": None},
        ],
    )

    updated = pg_storage.update_book(
        book_id=book["id"],
        isbn13=book["isbn13"],
        title=book["title"],
        authors=["An Author"],
        bisac_category="HISTORY / Europe",
    )

    assert updated["subjects"] == [{"category": "HISTORY / Europe", "main": "HISTORY", "sub": "Europe"}]
    assert updated["bisac_main_category"] == "HISTORY"


def test_concurrent_creates_keep_every_subject(pg_storage):
    """A create that loses the insert race still contributes its subjects."""
    barrier = threading.Barrier(2)

    def create(main: str) -> None:
        barrier.wait()
        pg_storage.add_book(
            isbn13="9780000002256",
            title="A Shared Book",
            authors=["An Author"],
            subjects=[{"category": main, "main": main, "sub": None}],
        )

    threads = [threading.Thread(target=create, args=(main,)) for main in ("FICTION", "MURDER")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
        assert not thread.is_alive()

    stored = pg_storage.get_book_by_isbn("9780000002256")
    assert {subject["main"] for subject in stored["subjects"]} == {"FICTION", "MURDER"}


def test_bulk_import_keeps_a_stored_binding(pg_storage):
    """An imported binding never replaces one the Book already names."""
    book = pg_storage.add_book(
        isbn13="9780000002263",
        title="A Bound Book",
        authors=["An Author"],
        physical_format="Hardback",
    )

    pg_storage.bulk_import(
        [
            {
                "book": {
                    "isbn13": book["isbn13"],
                    "title": "A Bound Book",
                    "author": "An Author",
                    "publication_year": None,
                    "physical_format": "Paperback",
                },
                "record": None,
            }
        ]
    )

    assert pg_storage.get_book_by_id(book["id"])["physical_format"] == "Hardback"


def test_concurrent_imports_keep_every_subject(pg_storage):
    """Two imports for one Book merge their subjects instead of overwriting."""
    pg_storage.add_book(isbn13="9780000002270", title="A Shared Book", authors=["An Author"])
    barrier = threading.Barrier(2)

    def import_subject(main: str) -> None:
        barrier.wait()
        pg_storage.bulk_import(
            [
                {
                    "book": {
                        "isbn13": "9780000002270",
                        "title": "A Shared Book",
                        "author": "An Author",
                        "publication_year": None,
                        "subjects": [{"category": main, "main": main, "sub": None}],
                    },
                    "record": None,
                }
            ]
        )

    threads = [threading.Thread(target=import_subject, args=(main,)) for main in ("FICTION", "MURDER")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
        assert not thread.is_alive()

    stored = pg_storage.get_book_by_isbn("9780000002270")
    assert {subject["main"] for subject in stored["subjects"]} == {"FICTION", "MURDER"}


def test_an_edit_that_keeps_the_category_leaves_the_list_alone(pg_storage, monkeypatch):
    """An edit that sends the stored category back must not rewrite the list.

    The edit form starts from the Book it shows, so it sends the category the
    Book already leads with. That edit takes its snapshot, an import adds a
    subject, and the edit commits: the imported subject has to survive it.
    """
    book = pg_storage.add_book(
        isbn13="9780000002263",
        title="A Mystery",
        authors=["An Author"],
        subjects=[{"category": "FICTION", "main": "FICTION", "sub": None}],
    )

    real_resolve = pg_storage_module.resolve_subjects
    imported = [
        {"category": "FICTION", "main": "FICTION", "sub": None},
        {"category": "MURDER", "main": "MURDER", "sub": None},
    ]

    def resolve_after_an_import_lands(*args, **kwargs):
        # Another writer commits a subject between this edit's read and its write.
        with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
            conn.execute("UPDATE books SET subjects = %s WHERE id = %s", [Jsonb(imported), book["id"]])
        return real_resolve(*args, **kwargs)

    monkeypatch.setattr(pg_storage_module, "resolve_subjects", resolve_after_an_import_lands)

    pg_storage.update_book(
        book_id=book["id"],
        isbn13=book["isbn13"],
        title="A Mystery, Revised",
        authors=["An Author"],
        bisac_category="FICTION",
    )

    stored = pg_storage.get_book_by_id(book["id"])
    assert [subject["main"] for subject in stored["subjects"]] == ["FICTION", "MURDER"]
    assert stored["title"] == "A Mystery, Revised"


def _write_linked_book(conn, isbn13, title, credits):
    """A Book at 0012, credited to the given (name, position) pairs."""
    book_id = conn.execute(
        "INSERT INTO books (isbn13, title) VALUES (%s, %s) RETURNING id", [isbn13, title]
    ).fetchone()[0]
    for name, position in credits:
        author_id = conn.execute("INSERT INTO authors (name) VALUES (%s) RETURNING id", [name]).fetchone()[0]
        conn.execute(
            "INSERT INTO book_authors (book_id, author_id, position) VALUES (%s, %s, %s)",
            [book_id, author_id, position],
        )


def _credits(url):
    """Every credit, as (isbn, position, name), in reading order."""
    with psycopg.connect(url) as conn:
        return conn.execute("""
            SELECT b.isbn13, ba.position, a.name
            FROM book_authors ba
            JOIN books b ON b.id = ba.book_id
            JOIN authors a ON a.id = ba.author_id
            ORDER BY b.isbn13, ba.position
            """).fetchall()


def test_0013_merges_one_name_written_two_ways(own_database):
    """Production held `Robert Hutchinson` beside `Robert HUTCHINSON`: one Author."""
    _upgrade_database(own_database, "0012")
    with psycopg.connect(own_database) as conn:
        _write_linked_book(
            conn,
            "9780000000301",
            "Two Casings",
            [("Robert Hutchinson", 1), ("Robert HUTCHINSON", 2)],
        )

    _upgrade_database(own_database, "head")

    # The oldest row keeps its spelling, and the Book keeps one credit at the
    # first position either row held.
    assert _credits(own_database) == [("9780000000301", 1, "Robert Hutchinson")]


def test_0013_keeps_the_books_order_after_a_merge(own_database):
    """Three casings of one name, and another Author after them."""
    _upgrade_database(own_database, "0012")
    with psycopg.connect(own_database) as conn:
        _write_linked_book(
            conn,
            "9780000000302",
            "Three Casings",
            [
                ("Jane Austen", 3),
                ("JANE AUSTEN", 1),
                ("jane austen", 2),
                ("Frank Herbert", 4),
            ],
        )

    _upgrade_database(own_database, "head")

    assert _credits(own_database) == [
        ("9780000000302", 1, "Jane Austen"),
        ("9780000000302", 2, "Frank Herbert"),
    ]


def test_0013_collapses_a_name_the_splitter_doubled(own_database):
    """`Graham Swift, Graham Swift` is the one name it repeats, however often."""
    _upgrade_database(own_database, "0012")
    with psycopg.connect(own_database) as conn:
        _write_linked_book(
            conn,
            "9780000000303",
            "Doubled",
            [
                ("Graham Swift, Graham Swift", 1),
                ("Graham Swift, Graham Swift, Graham Swift", 2),
            ],
        )

    _upgrade_database(own_database, "head")

    # Both halves resolve to the same name, so the Book is left with one credit
    # rather than none.
    assert _credits(own_database) == [("9780000000303", 1, "Graham Swift")]


def test_0013_leaves_two_people_in_one_name_alone(own_database):
    """A comma may join two people, and the string cannot say which it is."""
    _upgrade_database(own_database, "0012")
    with psycopg.connect(own_database) as conn:
        _write_linked_book(
            conn,
            "9780000000304",
            "Two People",
            [("David Edmonds, John Eidinow", 1)],
        )

    _upgrade_database(own_database, "head")

    assert _credits(own_database) == [("9780000000304", 1, "David Edmonds, John Eidinow")]


def test_0014_refuses_to_choose_between_two_open_readings(own_database):
    """The repair must not guess which attempt ended, so the migration stops."""
    _upgrade_database(own_database, "0012")
    book_id = _write_book(own_database, "9780000009999", "Two Attempts", ["An Author"])
    with psycopg.connect(own_database) as conn:
        user_id = conn.execute("INSERT INTO users (email) VALUES ('reader@example.com') RETURNING id").fetchone()[0]
        for start in ("2026-01-01", "2026-01-02"):
            conn.execute(
                "INSERT INTO readings (user_id, book_id, status, start_date) VALUES (%s, %s, 'In Progress', %s)",
                [user_id, book_id, start],
            )

    with pytest.raises(RuntimeError) as refusal:
        _upgrade_database(own_database, "head")

    assert f"book {book_id}" in str(refusal.value)
    with psycopg.connect(own_database) as conn:
        stamped = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        kept = conn.execute("SELECT count(*) FROM readings WHERE book_id = %s", [book_id]).fetchone()[0]
        indexed = conn.execute(
            "SELECT indexname FROM pg_indexes WHERE tablename = 'readings' AND indexname = 'uq_readings_one_open_per_book'"
        ).fetchone()

    assert stamped == "0012"
    assert kept == 2
    assert indexed is None

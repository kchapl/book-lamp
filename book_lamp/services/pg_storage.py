import datetime
import logging
import os
import time
from functools import wraps
from typing import Any, Callable, Dict, List, Optional, cast

import psycopg
from psycopg import OperationalError
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from book_lamp.services.stats_calculator import resolve_physical_format
from book_lamp.utils.authors import display, identity, name_parts, parse, parts_match
from book_lamp.utils.books import (
    Category,
    full_title,
    normalise_title_pair,
    normalize_isbn,
    resolve_subjects,
    subjects_for_book,
)
from book_lamp.utils.readings import (
    IN_PROGRESS_STATUS,
    ReadingOverlapsAnother,
    chronology_problem,
    iso_date_string,
    require_end_date,
    require_rating,
)

logger = logging.getLogger(__name__)

# Neon serverless has strict connection limits (typically 10)
NEON_DEFAULT_POOL_SIZE = 10
LOCAL_DEFAULT_POOL_SIZE = 20
NEON_CONNECTION_TIMEOUT = 10
MAX_RETRIES = 3
RETRY_BACKOFF_BASE = 1  # seconds

#: How the database folds an Author's name to decide identity. It matches
#: `book_lamp.utils.authors.identity`, so a row written here and a name held in
#: the application agree about who is who. A lookup folds both sides with this,
#: because Python's `lower()` and PostgreSQL's disagree on some input.
AUTHOR_IDENTITY_SQL = r"lower(btrim(regexp_replace(name, '\s+', ' ', 'g')))"

#: The same fold applied to a parameter. Both sides of the comparison are folded
#: by PostgreSQL, because Python's `str.lower()` and the database's `lower()` can
#: disagree (they read a final capital sigma differently), and a key folded on
#: one side only would miss the row it just inserted.
AUTHOR_IDENTITY_PARAM_SQL = r"lower(btrim(regexp_replace(%s, '\s+', ' ', 'g')))"

# Global connection pool initialized from environment
_pool: Optional[ConnectionPool] = None


def is_neon_url(db_url: str) -> bool:
    """Detect if the database URL is from Neon (serverless PostgreSQL)."""
    return "neon.tech" in db_url or "neon.database" in db_url


def get_pool_size(db_url: str) -> int:
    """Determine appropriate pool size based on database type."""
    if is_neon_url(db_url):
        return NEON_DEFAULT_POOL_SIZE
    return LOCAL_DEFAULT_POOL_SIZE


def get_pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        db_url = os.environ.get("DATABASE_URL")
        if not db_url:
            raise ValueError("DATABASE_URL environment variable is not set")

        pool_size = get_pool_size(db_url)

        # Use dict_row by default for all connections from this pool
        # Configure for Neon serverless limits with timeout
        _pool = ConnectionPool(
            conninfo=db_url,
            kwargs={"row_factory": dict_row},
            min_size=min(2, pool_size),
            max_size=pool_size,
            timeout=NEON_CONNECTION_TIMEOUT,
            max_idle=60,
        )
        logger.info(f"PostgreSQL connection pool initialized (size={pool_size})")
    return _pool


def with_retry(func: Callable[..., Any]) -> Callable[..., Any]:
    """Decorator for retrying database operations with exponential backoff.

    Handles Neon 'too many connections' errors and transient failures.
    """

    @wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        last_exception: Optional[Exception] = None
        for attempt in range(MAX_RETRIES):
            try:
                return func(*args, **kwargs)
            except OperationalError as e:
                last_exception = e
                error_msg = str(e).lower()
                # Check for retryable errors (SSL, connection closed, timeouts, pool issues)
                is_retryable = (
                    "too many connections" in error_msg
                    or "connection" in error_msg
                    and "timeout" in error_msg
                    or "pool" in error_msg
                    or "ssl" in error_msg
                    or "consuming input failed" in error_msg
                )
                if not is_retryable or attempt == MAX_RETRIES - 1:
                    raise
                wait_time = RETRY_BACKOFF_BASE * (2**attempt)
                logger.warning(
                    f"Database operation failed (attempt {attempt + 1}/{MAX_RETRIES}), "
                    f"retrying in {wait_time}s: {e}"
                )
                time.sleep(wait_time)
            except Exception:
                raise
        raise (last_exception if last_exception else OperationalError("Max retries exceeded"))

    return wrapper


# A Book is in a reader's collection when they have a Reading or a Reading List
# entry for it. Every read of the collection scopes rows this way, so the scope
# lives in one place rather than in each query that needs them.
#
# Authors are read in a subquery of their own rather than joined beside the
# scope: a Book's Authors do not depend on how many Readings or Reading List
# entries put it in the collection, and a join would repeat each link per row.
# The subquery names each Author once, in `position` order (ADR-0005).
_COLLECTION_SCOPE = """
    SELECT b.*, ARRAY(
        SELECT a.name
        FROM book_authors ba
        JOIN authors a ON a.id = ba.author_id
        WHERE ba.book_id = b.id
        ORDER BY ba.position
    ) AS author_names
    FROM books b
    WHERE (
        EXISTS (SELECT 1 FROM readings rr WHERE rr.book_id = b.id AND rr.user_id = %s)
        OR EXISTS (SELECT 1 FROM reading_list rl WHERE rl.book_id = b.id AND rl.user_id = %s)
    )
"""


class PostgresStorage:
    def __init__(self, user_id: int) -> None:
        self.user_id = user_id
        self.pool = get_pool()

    def prefetch(self) -> None:
        """No-op for Postgres - we query as needed."""
        pass

    def is_authorised(self) -> bool:
        """Postgres users are considered authorised if we have their user_id."""
        return True

    def health_check(self) -> bool:
        """Verify database connectivity.

        Returns True if the database is reachable, False otherwise.
        """
        try:
            with self.pool.connection() as conn:
                conn.execute("SELECT 1").fetchone()
            return True
        except Exception as e:
            logger.error(f"Health check failed: {e}")
            return False

    @staticmethod
    def _attach_authors(book: Dict[str, Any]) -> Dict[str, Any]:
        """Attach the Authors list and its display string to a row."""
        authors_list = [a for a in (book.get("author_names") or []) if a is not None]
        book["authors"] = authors_list
        book["author"] = display(authors_list)
        return book

    def _books_with_author_names(self, rows) -> list[dict[str, Any]]:
        """Attach the Authors list and its display string to each row."""
        books = []
        for row_raw in rows:
            book = cast(Dict[str, Any], row_raw)
            books.append(self._attach_authors(book))
        return books

    def get_author_name_parts(self, book_ids: Optional[List[int]] = None) -> dict[int, list[dict[str, Optional[str]]]]:
        """Each Book's Authors' stored given names and family names, in position order.

        Returned beside the Book payloads rather than in them: the payload keeps
        the display shape it has always had, while the author sort gets the parts
        it needs without parsing the names again. Passing `book_ids` narrows the
        read to the Books the caller is about to sort.
        """
        query = """
            SELECT ba.book_id, a.given_names, a.family_name
            FROM book_authors ba
            JOIN authors a ON a.id = ba.author_id
        """
        params: list[Any] = []
        if book_ids is not None:
            if not book_ids:
                return {}
            query += " WHERE ba.book_id = ANY(%s)"
            params.append(list(book_ids))
        query += " ORDER BY ba.book_id, ba.position"

        parts: dict[int, list[dict[str, Optional[str]]]] = {}
        with self.pool.connection() as conn:
            for row_raw in conn.execute(query, params).fetchall():
                row = cast(Dict[str, Any], row_raw)
                parts.setdefault(row["book_id"], []).append(
                    {"given_names": row["given_names"], "family_name": row["family_name"]}
                )
        return parts

    def _collection_books(
        self,
        conditions: Optional[list[str]] = None,
        params: Optional[list[Any]] = None,
        user_id: Optional[int] = None,
    ) -> list[dict[str, Any]]:
        """The reader's collection, with Authors, narrowed by extra conditions.

        `conditions` are ANDed onto the shared scope; `params` fills the
        placeholders those conditions contain, in order. `user_id` overrides the
        instance's reader, for the callers that read someone else's collection.
        """
        query = _COLLECTION_SCOPE
        for condition in conditions or []:
            query += f" AND {condition}"

        scope_user_id = user_id or self.user_id
        with self.pool.connection() as conn:
            rows = conn.execute(query, [scope_user_id, scope_user_id, *(params or [])]).fetchall()
        return self._books_with_author_names(rows)

    @with_retry
    def get_all_books(self, user_id: Optional[int] = None) -> list[dict[str, Any]]:
        """Return all books known to the system for a given user.

        In multi-user model, returns only books the user has interacted with via readings.
        If user_id is provided, uses that; otherwise uses the instance user_id.
        """
        return self._collection_books(user_id=user_id)

    @with_retry
    def get_books_missing_covers(
        self,
        book_ids: Optional[list[int]] = None,
        placeholder_hosts: Optional[list[str]] = None,
    ) -> list[dict[str, Any]]:
        """Return the user's Books that have no cover, optionally narrowed to ids.

        A cover counts as missing when both cover fields are NULL or blank — the
        same rule the missing-covers run applies before it writes one. A cover
        hosted where placeholders are served is included too: the storage cannot
        read bytes, so the run fingerprints it and decides.
        """
        missing = "COALESCE(NULLIF(TRIM(b.thumbnail_url), ''), NULLIF(TRIM(b.cover_url), '')) IS NULL"
        conditions: list[str] = []
        params: list[Any] = []
        if placeholder_hosts:
            on_placeholder_host = []
            for host in placeholder_hosts:
                on_placeholder_host.append("b.thumbnail_url ILIKE %s OR b.cover_url ILIKE %s")
                params.extend([f"%{host}%", f"%{host}%"])
            conditions.append(f"({missing} OR ({' OR '.join(on_placeholder_host)}))")
        else:
            conditions.append(missing)
        if book_ids:
            conditions.append("b.id = ANY(%s)")
            params.append(list(book_ids))
        return self._collection_books(conditions, params)

    @with_retry
    def set_book_cover(
        self,
        book_id: int,
        isbn13: str,
        thumbnail_url: Optional[str] = None,
        cover_url: Optional[str] = None,
        replace_urls: Optional[list[str]] = None,
    ) -> bool:
        """Write a Book's cover fields while it still has the ISBN it had.

        The lookup ran against the ISBN the row held when the run started, and
        the reader can correct that ISBN while it runs. Requiring it to still
        match makes such a write land on nothing, rather than attach the old
        edition's cover to a Book that is now a different edition.

        The row must still be missing a cover for the same reason: the reader
        can add one while the run is looking, and a Book that has a cover is
        never touched by this run. ``replace_urls`` names the stored covers the
        run fingerprinted as registered placeholders; those may be replaced,
        while anything else the reader holds may not.
        """
        replaceable = list(replace_urls or [])
        with self.pool.connection() as conn:
            row = conn.execute(
                """
                UPDATE books SET
                    thumbnail_url = COALESCE(%s, thumbnail_url),
                    cover_url = COALESCE(%s, cover_url)
                WHERE id = %s
                  AND isbn13 = %s
                  -- Each field being written must still be blank or a
                  -- placeholder itself: a placeholder in the other field does
                  -- not authorise overwriting a real cover saved mid-run.
                  AND (
                      %s::text IS NULL
                      OR NULLIF(TRIM(thumbnail_url), '') IS NULL
                      OR thumbnail_url = ANY(%s::text[])
                  )
                  AND (
                      %s::text IS NULL
                      OR NULLIF(TRIM(cover_url), '') IS NULL
                      OR cover_url = ANY(%s::text[])
                  )
                RETURNING id
                """,
                [
                    thumbnail_url,
                    cover_url,
                    book_id,
                    isbn13,
                    thumbnail_url,
                    replaceable,
                    cover_url,
                    replaceable,
                ],
            ).fetchone()
            return row is not None

    def get_readings(self, book_id: Optional[int] = None) -> list[dict[str, Any]]:
        """Return readings for the current user, optionally filtered by book_id."""
        query = "SELECT * FROM readings WHERE user_id = %s"
        params: list[Any] = [self.user_id]

        if book_id is not None:
            query += " AND book_id = %s"
            params.append(book_id)

        query += " ORDER BY created_at DESC"

        with self.pool.connection() as conn:
            rows = conn.execute(query, params).fetchall()
            records = []
            for row in rows:
                record = dict(row)
                # Convert date objects to ISO strings
                for date_field in ("start_date", "end_date", "created_at"):
                    if isinstance(record.get(date_field), datetime.date):
                        record[date_field] = record[date_field].isoformat()
                records.append(record)
            return records

    def get_book_by_id(self, book_id: int) -> Optional[dict[str, Any]]:
        query = """
            SELECT b.*, array_agg(a.name ORDER BY ba.position) as author_names
            FROM books b
            LEFT JOIN book_authors ba ON b.id = ba.book_id
            LEFT JOIN authors a ON ba.author_id = a.id
            WHERE b.id = %s
            GROUP BY b.id
        """
        with self.pool.connection() as conn:
            row_raw = conn.execute(query, [book_id]).fetchone()
            if not row_raw:
                return None
            row = cast(Dict[str, Any], row_raw)
            return self._attach_authors(dict(row))

    def get_book_by_isbn(self, isbn13: str) -> Optional[dict[str, Any]]:
        target_isbn = normalize_isbn(isbn13)
        query = """
            SELECT b.*, array_agg(a.name ORDER BY ba.position) as author_names
            FROM books b
            LEFT JOIN book_authors ba ON b.id = ba.book_id
            LEFT JOIN authors a ON ba.author_id = a.id
            WHERE b.isbn13 = %s
            GROUP BY b.id
        """
        with self.pool.connection() as conn:
            row_raw = conn.execute(query, [target_isbn]).fetchone()
            if not row_raw:
                return None
            row = cast(Dict[str, Any], row_raw)
            return self._attach_authors(dict(row))

    def get_reading_list(self) -> list[dict[str, Any]]:
        query = """
            SELECT rl.*, b.title, b.subtitle, b.thumbnail_url,
                   (SELECT string_agg(a.name, ', ' ORDER BY ba.position)
                    FROM book_authors ba
                    JOIN authors a ON a.id = ba.author_id
                    WHERE ba.book_id = b.id) AS author
            FROM reading_list rl
            JOIN books b ON rl.book_id = b.id
            WHERE rl.user_id = %s
            ORDER BY rl.position ASC
        """
        with self.pool.connection() as conn:
            rows = conn.execute(query, [self.user_id]).fetchall()
            return [dict(row) for row in rows]

    def get_reading_history(self) -> list[dict[str, Any]]:
        """Retrieve all readings joined with book metadata."""
        query = """
            SELECT rr.*, b.title as book_title, b.subtitle as book_subtitle,
                   b.thumbnail_url as book_thumbnail_url,
                   b.cover_url as book_cover_url,
                   b.publication_year as book_publication_year,
                   array_agg(a.name ORDER BY ba.position) FILTER (WHERE a.name IS NOT NULL) AS book_author_names
            FROM readings rr
            JOIN books b ON rr.book_id = b.id
            LEFT JOIN book_authors ba ON ba.book_id = b.id
            LEFT JOIN authors a ON ba.author_id = a.id
            WHERE rr.user_id = %s AND rr.status IN ('In Progress', 'Completed', 'Abandoned')
            GROUP BY rr.id, b.title, b.subtitle, b.thumbnail_url, b.cover_url, b.publication_year
            ORDER BY rr.start_date DESC, rr.created_at DESC
        """
        with self.pool.connection() as conn:
            rows = conn.execute(query, [self.user_id]).fetchall()
            history = []
            for row_raw in rows:
                row = cast(Dict[str, Any], row_raw)
                enriched = dict(row)
                # The Reading Log names a Book by its whole title, the way it
                # reads on the cover; the parts stay stored on the Book.
                enriched["book_title_main"] = row["book_title"]
                enriched["book_title"] = full_title(row["book_title"], row.get("book_subtitle"))
                enriched["book_authors"] = [name for name in (row["book_author_names"] or []) if name is not None]
                enriched["book_author"] = display(enriched["book_authors"])
                # Postgres hands back date objects; the Reading Log and its
                # filters expect the same ISO shape the in-memory adapter stores.
                for field in ("start_date", "end_date", "created_at"):
                    enriched[field] = iso_date_string(enriched.get(field))

                history.append(enriched)
            return history

    def search(self, query: str) -> list[dict[str, Any]]:
        """Search across all book data fields."""
        # We delegate to the pure search function for now, same as MockStorage
        all_books = self.get_all_books(self.user_id)
        # MockStorage search also needs readings to attach status
        all_records = self.get_readings()
        from book_lamp.services.search import search_books

        return search_books(all_books, all_records, query)

    def get_recommendations(self) -> list[dict[str, Any]]:
        query = "SELECT * FROM recommendations WHERE user_id = %s ORDER BY created_at DESC"
        with self.pool.connection() as conn:
            rows = conn.execute(query, [self.user_id]).fetchall()
            return [dict(row) for row in rows]

    def get_settings(self) -> dict[str, str]:
        query = "SELECT key, value FROM settings WHERE user_id = %s"
        with self.pool.connection() as conn:
            rows = conn.execute(query, [self.user_id]).fetchall()
            return {cast(Dict[str, Any], row)["key"]: cast(Dict[str, Any], row)["value"] for row in rows}

    # Write operations
    def add_book(
        self,
        isbn13: str,
        title: str,
        authors: List[str],
        publication_year: Optional[int] = None,
        thumbnail_url: Optional[str] = None,
        publisher: Optional[str] = None,
        description: Optional[str] = None,
        series: Optional[str] = None,
        bisac_category: Optional[str] = None,
        bisac_main_category: Optional[str] = None,
        bisac_sub_category: Optional[str] = None,
        language: Optional[str] = None,
        page_count: Optional[int] = None,
        physical_format: Optional[str] = None,
        edition: Optional[str] = None,
        cover_url: Optional[str] = None,
        subtitle: Optional[str] = None,
        subjects: Optional[List[Any]] = None,
        author_parts: Optional[List[Optional[Dict[str, str]]]] = None,
    ) -> dict[str, Any]:
        target_isbn = normalize_isbn(isbn13)
        with self.pool.connection() as conn:
            with conn.transaction():
                # Two creates for the same new ISBN would otherwise both read no
                # stored subjects, and the later conflict update would replace
                # the earlier list. One transaction-scoped lock per ISBN
                # serialises the read/merge/write, including the case where the
                # row does not exist yet.
                conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s)::bigint)", [target_isbn])
                # This statement is also the create path's conflict path, so a
                # stored category outranks an incoming Dewey code here too
                # (see ADR-0002).
                existing_raw = conn.execute(
                    "SELECT bisac_category, bisac_main_category, bisac_sub_category, "
                    "subjects, physical_format FROM books WHERE isbn13 = %s",
                    [target_isbn],
                ).fetchone()
                existing = cast(Dict[str, Any], existing_raw) if existing_raw else None
                # A lookup may fill a Book that names no binding, but a stored
                # binding — the reader's choice, however it was obtained — stays.
                resolved_format = resolve_physical_format(
                    physical_format,
                    existing.get("physical_format") if existing else None,
                )
                # A refresh adds the subjects it finds; it never drops a stored
                # one. The legacy triple is derived from the merged list, so it
                # and the page label cannot name different subjects.
                subject_list, resolved = resolve_subjects(
                    existing or {},
                    subjects,
                    Category.from_fields(bisac_category, bisac_main_category, bisac_sub_category),
                    merge=True,
                )

                # First try atomic upsert
                query = """
                    INSERT INTO books (
                        isbn13, title, subtitle, publication_year, thumbnail_url,
                        publisher, description, series, bisac_category,
                        bisac_main_category, bisac_sub_category, subjects, language,
                        page_count, physical_format, edition, cover_url
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (isbn13) DO UPDATE SET
                        title = EXCLUDED.title,
                        -- A provider that knows no subtitle must not erase one.
                        subtitle = COALESCE(EXCLUDED.subtitle, books.subtitle),
                        publication_year = EXCLUDED.publication_year,
                        thumbnail_url = EXCLUDED.thumbnail_url,
                        publisher = EXCLUDED.publisher,
                        description = EXCLUDED.description,
                        series = EXCLUDED.series,
                        bisac_category = EXCLUDED.bisac_category,
                        bisac_main_category = EXCLUDED.bisac_main_category,
                        bisac_sub_category = EXCLUDED.bisac_sub_category,
                        -- The list was unioned with the stored one above, so a
                        -- provider's subjects are added and none is dropped.
                        subjects = EXCLUDED.subjects,
                        language = EXCLUDED.language,
                        page_count = EXCLUDED.page_count,
                        -- The value was resolved against the stored one above:
                        -- a real stored binding stands, and a lookup fills
                        -- only a Book that names none.
                        physical_format = EXCLUDED.physical_format,
                        edition = EXCLUDED.edition,
                        cover_url = EXCLUDED.cover_url
                    RETURNING id
                """
                row_raw = cast(
                    Dict[str, Any],
                    conn.execute(
                        query,
                        [
                            target_isbn,
                            title,
                            subtitle,
                            publication_year,
                            thumbnail_url,
                            publisher,
                            description,
                            series,
                            resolved.category,
                            resolved.main,
                            resolved.sub,
                            Jsonb(subject_list),
                            language,
                            page_count,
                            resolved_format,
                            edition,
                            cover_url,
                        ],
                    ).fetchone(),
                )
                if not row_raw or not row_raw["id"]:
                    # If for some reason ON CONFLICT didn't work, fetch existing
                    existing = cast(
                        Dict[str, Any],
                        conn.execute("SELECT id FROM books WHERE isbn13 = %s", [target_isbn]).fetchone(),
                    )
                    if existing:
                        book_id = existing["id"]
                    else:
                        raise Exception("Failed to insert or find book")
                else:
                    book_id = row_raw["id"]

                # Handle authors
                self._update_book_authors(conn, book_id, authors, author_parts)

        return self.get_book_by_id(book_id)  # type: ignore

    def _update_book_authors(
        self,
        conn: psycopg.Connection[Any],
        book_id: int,
        author_names: List[str],
        author_parts: Optional[List[Optional[Dict[str, str]]]] = None,
    ) -> None:
        """Sync the authors table and the ordered book_authors links.

        A name repeated within one Book is one Author, and case or stray
        whitespace does not make a second: a provider that credits the same
        person twice must not give the reader a doubled name or a second page
        (see `authors.identity` and migration 0013).

        `author_parts` is parallel to `author_names` and carries a stated given
        names/family name pair where one was supplied; a pair travels with its
        name through the fold, so a repeated credit keeps the first spelling's
        parts.
        """
        # Clear existing links
        conn.execute("DELETE FROM book_authors WHERE book_id = %s", [book_id])

        # position is what every read orders by, so the order the names arrived
        # in survives the write (see migration 0006).
        seen: set[str] = set()
        position = 0
        for index, raw_name in enumerate(author_names):
            name = str(raw_name).strip()
            key = identity(name)
            if not key or key in seen:
                continue
            seen.add(key)
            position += 1

            part = author_parts[index] if author_parts and index < len(author_parts) else None
            given_names = str(part.get("given_names") or "").strip() if part else None
            family_name = str(part.get("family_name") or "").strip() if part else None
            author_id = self._find_or_create_author(
                conn,
                name,
                given_names or None,
                family_name or None,
            )
            conn.execute(
                """
                INSERT INTO book_authors (book_id, author_id, position) VALUES (%s, %s, %s)
                ON CONFLICT (book_id, author_id) DO UPDATE SET position = EXCLUDED.position
                """,
                [book_id, author_id, position],
            )

    @staticmethod
    def _author_name_parts(
        name: str, given_names: Optional[str], family_name: Optional[str]
    ) -> tuple[Optional[str], Optional[str]]:
        """The parts to store beside a name, refusing a pair that is not its reading.

        A caller may state the parts itself (a person's name is not always what
        the heuristic reads); with neither stated, the stored name is split only
        when the split is defensible. One part without the other is a
        disagreement, not a name, and so is a pair the written name cannot compose.
        """
        if (given_names is None) != (family_name is None):
            raise ValueError("given names and family name must be written together")

        if given_names is not None and family_name is not None:
            given, family = str(given_names).strip(), str(family_name).strip()
            if not given or not family or not parts_match(name, given, family):
                raise ValueError(f"the name parts do not read the Author's name {name!r}")
            return (given, family)

        split = name_parts(name)
        return split if split is not None else (None, None)

    def _find_or_create_author(
        self,
        conn: psycopg.Connection[Any],
        name: str,
        given_names: Optional[str] = None,
        family_name: Optional[str] = None,
    ) -> int:
        """The id of this Author, inserting the first spelling of the name.

        Lookup and insert both go through the folded name, so two casings or two
        spacings reach the one row that exists. The writer is what holds that rule
        for now: the unique index on the fold is to ship once every instance folds
        names (see `DEPLOYMENT.md`), and until it does, two creates of one new name
        in different casings at the same instant can still make two rows, which a
        repair merges as migration 0013 does.

        The structured parts are written from the name when they can be defended,
        and stored for an existing row that has none yet. An Author with parts the
        name does not compose is refused rather than stored as two disagreements.

        If the insert leaves no row to find, the write stops: an Author is an
        invariant, not something to drop.
        """
        given, family = self._author_name_parts(name, given_names, family_name)
        query = (
            f"SELECT id, given_names, family_name FROM authors "
            f"WHERE {AUTHOR_IDENTITY_SQL} = {AUTHOR_IDENTITY_PARAM_SQL} LIMIT 1"
        )
        row_raw = conn.execute(query, [name]).fetchone()
        if not row_raw:
            conn.execute(
                "INSERT INTO authors (name, given_names, family_name) VALUES (%s, %s, %s) " "ON CONFLICT DO NOTHING",
                [name, given, family],
            )
            row_raw = conn.execute(query, [name]).fetchone()
        if not row_raw:
            raise Exception(f"could not store the Author {name!r}")

        row = cast(Dict[str, Any], row_raw)
        stored = (row["given_names"], row["family_name"])
        # Stated parts win over a split guessed from the name: both read the same
        # words, and the person stating them is the one who knows. Parts derived
        # from the name only fill an empty row, so a later plain write cannot undo
        # a correction.
        if stored != (given, family) and (given_names is not None or stored[0] is None) and given is not None:
            conn.execute(
                "UPDATE authors SET given_names = %s, family_name = %s WHERE id = %s",
                [given, family, row["id"]],
            )
        return int(row["id"])

    def update_book(
        self,
        book_id: int,
        isbn13: str,
        title: str,
        authors: List[str],
        publication_year: Optional[int] = None,
        thumbnail_url: Optional[str] = None,
        publisher: Optional[str] = None,
        description: Optional[str] = None,
        series: Optional[str] = None,
        bisac_category: Optional[str] = None,
        bisac_main_category: Optional[str] = None,
        bisac_sub_category: Optional[str] = None,
        language: Optional[str] = None,
        page_count: Optional[int] = None,
        physical_format: Optional[str] = None,
        edition: Optional[str] = None,
        cover_url: Optional[str] = None,
        subtitle: Optional[str] = None,
        subjects: Optional[List[Any]] = None,
        physical_format_provided: bool = False,
        author_parts: Optional[List[Optional[Dict[str, str]]]] = None,
    ) -> dict[str, Any]:
        with self.pool.connection() as conn:
            with conn.transaction():
                # Every writer of a subject list takes this lock before it reads
                # (add_book, bulk_import), so an edit takes it too: read, resolve
                # and write are one step, and a subject an import adds meanwhile
                # is seen by whichever of the two writes second.
                conn.execute(
                    "SELECT pg_advisory_xact_lock(hashtext(%s)::bigint)",
                    [normalize_isbn(isbn13)],
                )
                # Mirror BISAC prioritization logic from MockStorage
                existing_raw = conn.execute(
                    "SELECT bisac_category, bisac_main_category, bisac_sub_category, subjects, thumbnail_url, publisher, description, series, language, page_count, physical_format, edition, cover_url FROM books WHERE id = %s",
                    [book_id],
                ).fetchone()
                if not existing_raw:
                    raise Exception(f"Book with ID {book_id} not found")
                existing = cast(Dict[str, Any], existing_raw)

                # The triple resolves through the one rule, shared with the
                # in-memory adapter and the import paths (see ADR-0002). An edit
                # that names a different category replaces the list, so the page
                # and filter cannot keep showing the old subject.
                subject_list, resolved = resolve_subjects(
                    existing,
                    subjects,
                    Category.from_fields(bisac_category, bisac_main_category, bisac_sub_category),
                    category_is_authoritative=True,
                )
                # Only the columns whose value actually changes are written. The
                # edit form sends the stored category back, so writing the
                # resolved list unconditionally would rewrite the snapshot this
                # edit read and erase a subject another writer added since.
                assignments: list[str] = []
                subject_params: list[Any] = []
                if Category(resolved.category, resolved.main, resolved.sub) != Category.from_mapping(existing):
                    assignments.append("bisac_category = %s, bisac_main_category = %s, bisac_sub_category = %s")
                    subject_params.extend([resolved.category, resolved.main, resolved.sub])
                if subject_list != subjects_for_book(existing):
                    assignments.append("subjects = %s")
                    subject_params.append(Jsonb(subject_list))
                subject_assignments = "".join(f"{assignment}, " for assignment in assignments)
                resolved_format = resolve_physical_format(
                    physical_format,
                    existing.get("physical_format"),
                    provided=physical_format_provided,
                )

                query = f"""
                    UPDATE books SET
                        isbn13 = %s, title = %s, subtitle = %s, publication_year = %s,
                        thumbnail_url = %s, publisher = %s, description = %s, series = %s,
                        {subject_assignments}
                        language = %s, page_count = %s, physical_format = %s, edition = %s, cover_url = %s
                    WHERE id = %s
                """
                conn.execute(
                    query,
                    [
                        normalize_isbn(isbn13),
                        title,
                        subtitle,
                        publication_year,
                        thumbnail_url or existing["thumbnail_url"],
                        publisher or existing["publisher"],
                        description or existing["description"],
                        series or existing["series"],
                        *subject_params,
                        language or existing["language"],
                        page_count or existing["page_count"],
                        resolved_format,
                        edition or existing["edition"],
                        cover_url or existing["cover_url"],
                        book_id,
                    ],
                )
                self._update_book_authors(conn, book_id, authors, author_parts)

        return self.get_book_by_id(book_id)  # type: ignore

    def upsert_book(
        self,
        isbn13: str,
        title: str,
        authors: List[str],
        publication_year: Optional[int] = None,
        thumbnail_url: Optional[str] = None,
        publisher: Optional[str] = None,
        description: Optional[str] = None,
        series: Optional[str] = None,
        bisac_category: Optional[str] = None,
        bisac_main_category: Optional[str] = None,
        bisac_sub_category: Optional[str] = None,
        language: Optional[str] = None,
        page_count: Optional[int] = None,
        physical_format: Optional[str] = None,
        edition: Optional[str] = None,
        cover_url: Optional[str] = None,
        subtitle: Optional[str] = None,
        subjects: Optional[List[Any]] = None,
    ) -> dict[str, Any]:
        # add_book now handles duplicates atomically with ON CONFLICT DO UPDATE
        return self.add_book(
            isbn13=isbn13,
            title=title,
            subtitle=subtitle,
            authors=authors,
            publication_year=publication_year,
            thumbnail_url=thumbnail_url,
            publisher=publisher,
            description=description,
            series=series,
            bisac_category=bisac_category,
            bisac_main_category=bisac_main_category,
            bisac_sub_category=bisac_sub_category,
            language=language,
            page_count=page_count,
            physical_format=physical_format,
            edition=edition,
            cover_url=cover_url,
            subjects=subjects,
        )

    def delete_book(self, book_id: int) -> bool:
        with self.pool.connection() as conn:
            res = conn.execute("DELETE FROM books WHERE id = %s", [book_id])
            return res.rowcount > 0

    def _read_chronology(self, conn: Any, book_id: int) -> List[Dict[str, Any]]:
        """Lock the Book and return its Readings, the one way every writer reads them."""
        conn.execute("SELECT id FROM books WHERE id = %s FOR NO KEY UPDATE", [book_id])
        return cast(
            List[Dict[str, Any]],
            conn.execute(
                "SELECT id, status, start_date, end_date FROM readings WHERE user_id = %s AND book_id = %s",
                [self.user_id, book_id],
            ).fetchall(),
        )

    def _require_chronology(
        self,
        conn: Any,
        book_id: int,
        status: str,
        start_date: str,
        end_date: Optional[str] = None,
        reading_id: Optional[int] = None,
        existing: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        """Lock the Book and refuse a Reading that breaks its chronology.

        Every writer reads the chronology under the same Book lock, so two
        writers cannot both find the same gap. A caller that already locked the
        Book and read its rows passes them as `existing`.
        """
        if existing is None:
            existing = self._read_chronology(conn, book_id)
        problem = chronology_problem(existing, status, start_date, end_date, reading_id=reading_id)
        if problem:
            raise ReadingOverlapsAnother(problem)

    def add_reading(
        self,
        book_id: int,
        status: str,
        start_date: str,
        end_date: Optional[str] = None,
        rating: int = 0,
    ) -> dict[str, Any]:
        require_end_date(status, end_date)
        require_rating(status, rating)
        # A Reading is one attempt at a Book, so the row is always inserted when
        # the Book's chronology allows it. The Book is locked while the
        # chronology is read, so two writers cannot both find the same gap.
        query = """
            INSERT INTO readings (user_id, book_id, status, start_date, end_date, rating)
            VALUES (%s, %s, %s, %s, %s, %s)
            RETURNING *
        """
        with self.pool.connection() as conn:
            with conn.transaction():
                self._require_chronology(conn, book_id, status, start_date, end_date)
                row_raw = conn.execute(query, [self.user_id, book_id, status, start_date, end_date, rating]).fetchone()
                if not row_raw:
                    raise Exception("Failed to add reading")
                # A Book the reader has started is not one they mean to read, so
                # the queue row goes in the same transaction as the Reading.
                if status == IN_PROGRESS_STATUS:
                    self._clear_reading_list_row(conn, book_id)
            row = cast(Dict[str, Any], row_raw)

        logger.info(f"READING_RECORD_ADDED: book_id={book_id}, status='{status}', id={row['id']}")
        return dict(row)

    def update_reading(
        self,
        reading_id: int,
        status: str,
        start_date: str,
        end_date: Optional[str] = None,
        rating: int = 0,
    ) -> dict[str, Any]:
        require_end_date(status, end_date)
        require_rating(status, rating)
        query = """
            UPDATE readings
            SET status = %s, start_date = %s, end_date = %s, rating = %s
            WHERE id = %s AND user_id = %s
            RETURNING *
        """
        with self.pool.connection() as conn:
            with conn.transaction():
                owner = cast(
                    Optional[Dict[str, Any]],
                    conn.execute(
                        "SELECT book_id FROM readings WHERE id = %s AND user_id = %s",
                        [reading_id, self.user_id],
                    ).fetchone(),
                )
                if not owner:
                    raise Exception(f"Reading record with ID {reading_id} not found")
                book_id = int(owner["book_id"])
                self._require_chronology(conn, book_id, status, start_date, end_date, reading_id=reading_id)
                row_raw = conn.execute(
                    query, [status, start_date, end_date, rating, reading_id, self.user_id]
                ).fetchone()
                if not row_raw:
                    raise Exception(f"Reading record with ID {reading_id} not found")
                row = cast(Dict[str, Any], row_raw)
                # An edit that leaves a Reading In Progress says the Book has been
                # started, so the queue row goes with it, as on every other path.
                if status == IN_PROGRESS_STATUS:
                    self._clear_reading_list_row(conn, int(row["book_id"]))

            logger.info(f"READING_UPDATED: id={reading_id}, status='{status}'")
            return dict(row)

    def delete_reading(self, reading_id: int) -> bool:
        with self.pool.connection() as conn:
            res = conn.execute(
                "DELETE FROM readings WHERE id = %s AND user_id = %s",
                [reading_id, self.user_id],
            )
            return res.rowcount > 0

    def _lock_reading_queue(self, conn: Any) -> None:
        """Hold this reader's queue for the rest of the transaction.

        Every path here drops its own row and then renumbers the ones below it,
        so two that arrive together would each wait on the other's uncommitted
        delete — a deadlock that rolls one of them back and loses the start. One
        lock per reader puts them in a queue instead of in a cycle. It is
        transaction-scoped, so commit or rollback releases it.
        """
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", [f"reading_list:{self.user_id}"])

    def _clear_reading_list_row(self, conn: Any, book_id: int) -> None:
        """Drop a Book from the queue, inside the caller's transaction.

        Shared by the ways a reader starts a Book, so the queue and the Reading
        cannot disagree about which Books are still waiting. The remaining rows
        are renumbered from one in the same transaction: the CSV export writes
        the position it reads, so a gap would export a rank nobody has.
        """
        self._lock_reading_queue(conn)
        conn.execute(
            "DELETE FROM reading_list WHERE user_id = %s AND book_id = %s",
            [self.user_id, book_id],
        )
        rows = conn.execute(
            "SELECT book_id FROM reading_list WHERE user_id = %s ORDER BY position ASC",
            [self.user_id],
        ).fetchall()
        for index, row_raw in enumerate(rows):
            row = cast(Dict[str, Any], row_raw)
            conn.execute(
                "UPDATE reading_list SET position = %s WHERE user_id = %s AND book_id = %s",
                [index + 1, self.user_id, row["book_id"]],
            )

    def add_to_reading_list(self, book_id: int) -> None:
        with self.pool.connection() as conn:
            self._lock_reading_queue(conn)
            # Check if already in list
            existing = conn.execute(
                "SELECT 1 FROM reading_list WHERE user_id = %s AND book_id = %s",
                [self.user_id, book_id],
            ).fetchone()
            if existing:
                return

            # Get max position
            row_raw = conn.execute(
                "SELECT COALESCE(MAX(position), 0) as max_pos FROM reading_list WHERE user_id = %s",
                [self.user_id],
            ).fetchone()
            row = cast(Dict[str, Any], row_raw)
            new_pos = (row["max_pos"] if row else 0) + 1

            conn.execute(
                "INSERT INTO reading_list (user_id, book_id, position) VALUES (%s, %s, %s)",
                [self.user_id, book_id, new_pos],
            )
            logger.info(f"Successfully added book {book_id} to reading list (Postgres)")

    def remove_from_reading_list(self, book_id: int) -> None:
        with self.pool.connection() as conn:
            with conn.transaction():
                self._clear_reading_list_row(conn, book_id)

            logger.info(f"Successfully removed book {book_id} from reading list (Postgres)")

    def update_reading_list_order(self, book_ids: list[int]) -> None:
        with self.pool.connection() as conn:
            with conn.transaction():
                self._lock_reading_queue(conn)
                for i, bid in enumerate(book_ids):
                    conn.execute(
                        "UPDATE reading_list SET position = %s WHERE user_id = %s AND book_id = %s",
                        [i + 1, self.user_id, bid],
                    )

    def bulk_import(
        self,
        items: list[dict[str, Any]],
        infer_subtitles: bool = False,
        write_names: bool = True,
    ) -> int:
        """Write imported rows, keeping a stored Book's title and subtitle apart.

        ``infer_subtitles`` reads a combined title with no subtitle as provider
        text (an imported file). The metadata backfill sends every stored Book
        back through here, and a reader may have kept ``Foo Bar: Baz`` whole by
        clearing its subtitle, so that split is only made when the caller says
        the rows are external.

        ``write_names`` is false for that backfill: its snapshot predates the
        provider calls, so a title split that lands meanwhile must not be
        overwritten by the stored title the snapshot carries.
        """
        import_count = 0
        # Books this import started: they leave the queue once the rows are in,
        # as they do through `add_reading`, so both backends agree.
        started: set[int] = set()
        with self.pool.connection() as conn:
            with conn.transaction():
                for item in items:
                    book_data = item["book"]
                    record_data = item["record"]
                    title, subtitle = normalise_title_pair(
                        book_data["title"],
                        book_data.get("subtitle"),
                        infer_subtitle=infer_subtitles,
                    )

                    # Reuse upsert_book logic but with the current transaction
                    isbn13 = normalize_isbn(book_data["isbn13"])
                    # Imports run on their own threads, so two for the same Book
                    # would otherwise merge onto the same snapshot and the later
                    # write would erase the other's subjects. This is the lock
                    # add_book takes, so a create and an import serialise too.
                    conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s)::bigint)", [isbn13])
                    row_raw = conn.execute(
                        "SELECT id, bisac_category, bisac_main_category, bisac_sub_category, "
                        "subjects, physical_format FROM books WHERE isbn13 = %s",
                        [isbn13],
                    ).fetchone()
                    if row_raw:
                        row = cast(Dict[str, Any], row_raw)
                        book_id = row["id"]

                        # A refresh adds the subjects it finds and keeps the
                        # stored ones; the legacy triple names the first of the
                        # merged list, as the in-memory adapter writes it.
                        subject_list, resolved = resolve_subjects(
                            row,
                            book_data.get("subjects"),
                            Category.from_mapping(book_data),
                            merge=True,
                        )
                        resolved_format = resolve_physical_format(
                            book_data.get("physical_format"),
                            row.get("physical_format"),
                        )

                        # Update book (simplified for bulk)
                        name_assignments = "title = %s, subtitle = COALESCE(%s, subtitle), " if write_names else ""
                        query = f"""
                            UPDATE books SET
                                {name_assignments}publication_year = %s,
                                publisher = %s, description = %s, series = %s,
                                bisac_category = %s, bisac_main_category = %s, bisac_sub_category = %s,
                                subjects = %s,
                                language = %s, page_count = %s, physical_format = %s, edition = %s,
                                thumbnail_url = COALESCE(%s, thumbnail_url),
                                cover_url = COALESCE(%s, cover_url)
                            WHERE id = %s
                        """
                        conn.execute(
                            query,
                            [
                                *([title, subtitle] if write_names else []),
                                book_data["publication_year"],
                                book_data.get("publisher"),
                                book_data.get("description"),
                                book_data.get("series"),
                                resolved.category,
                                resolved.main,
                                resolved.sub,
                                Jsonb(subject_list),
                                book_data.get("language"),
                                book_data.get("page_count"),
                                resolved_format,
                                book_data.get("edition"),
                                book_data.get("thumbnail_url"),
                                book_data.get("cover_url"),
                                book_id,
                            ],
                        )
                    else:
                        conflict_assignments = (
                            "title = EXCLUDED.title, " "subtitle = COALESCE(EXCLUDED.subtitle, books.subtitle), "
                            if write_names
                            else ""
                        )
                        subject_list, resolved = resolve_subjects(
                            {},
                            book_data.get("subjects"),
                            Category.from_mapping(book_data),
                        )
                        resolved_format = resolve_physical_format(book_data.get("physical_format"))
                        query = f"""
                            INSERT INTO books (
                                isbn13, title, subtitle, publication_year, thumbnail_url,
                                publisher, description, series, bisac_category,
                                bisac_main_category, bisac_sub_category, subjects, language,
                                page_count, physical_format, edition, cover_url
                            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                            ON CONFLICT (isbn13) DO UPDATE SET
                                {conflict_assignments}publication_year = EXCLUDED.publication_year,
                                thumbnail_url = EXCLUDED.thumbnail_url
                            RETURNING id
                        """
                        row_raw = conn.execute(
                            query,
                            [
                                isbn13,
                                title,
                                subtitle,
                                book_data["publication_year"],
                                book_data.get("thumbnail_url"),
                                book_data.get("publisher"),
                                book_data.get("description"),
                                book_data.get("series"),
                                resolved.category,
                                resolved.main,
                                resolved.sub,
                                Jsonb(subject_list),
                                book_data.get("language"),
                                book_data.get("page_count"),
                                resolved_format,
                                book_data.get("edition"),
                                book_data.get("cover_url"),
                            ],
                        ).fetchone()
                        if not row_raw:
                            continue
                        row = cast(Dict[str, Any], row_raw)
                        book_id = row["id"]

                    # An imported row is text from a file, so its names are read
                    # there; a row that already carries the list is taken as given.
                    imported_authors = book_data.get("authors") or parse(str(book_data.get("author") or ""))
                    self._update_book_authors(conn, book_id, imported_authors)

                    if record_data:
                        # Find existing record to avoid duplicates
                        r_status = record_data["status"]
                        r_start = record_data["start_date"]
                        r_end = record_data.get("end_date")
                        require_end_date(r_status, r_end)
                        require_rating(r_status, record_data.get("rating") or 0)

                        # The chronology is read under the Book's lock, as every
                        # other Reading writer does.
                        existing_record = self._read_chronology(conn, book_id)

                        is_duplicate = False
                        matched_reading_id = None

                        for r_raw in existing_record:
                            r = cast(Dict[str, Any], r_raw)
                            ek_status = r["status"]

                            ek_start = r["start_date"]
                            ek_end = r["end_date"]

                            is_same_attempt = False
                            if ek_start and r_start and ek_start.isoformat() == str(r_start):
                                is_same_attempt = True
                            elif (
                                r_status == "Completed"
                                and ek_status == "Completed"
                                and ek_end
                                and r_end
                                and ek_end.isoformat() == str(r_end)
                            ):
                                is_same_attempt = True
                            elif ek_status == "In Progress":
                                is_same_attempt = True

                            if is_same_attempt:
                                if (
                                    ek_status == r_status
                                    and (
                                        (not ek_start and not r_start)
                                        or (ek_start and r_start and ek_start.isoformat() == str(r_start))
                                    )
                                    and (
                                        (not ek_end and not r_end)
                                        or (ek_end and r_end and ek_end.isoformat() == str(r_end))
                                    )
                                ):
                                    is_duplicate = True
                                else:
                                    # r was already cast above
                                    matched_reading_id = r["id"]
                                break

                        if not is_duplicate:
                            self._require_chronology(
                                conn,
                                book_id,
                                r_status,
                                r_start,
                                r_end,
                                reading_id=matched_reading_id,
                                existing=cast(List[Dict[str, Any]], existing_record),
                            )
                            if matched_reading_id:
                                conn.execute(
                                    "UPDATE readings SET status = %s, start_date = %s, end_date = %s, rating = %s WHERE id = %s",
                                    [
                                        r_status,
                                        r_start,
                                        r_end,
                                        record_data.get("rating") or 0,
                                        matched_reading_id,
                                    ],
                                )
                            else:
                                conn.execute(
                                    "INSERT INTO readings (user_id, book_id, status, start_date, end_date, rating) VALUES (%s, %s, %s, %s, %s, %s)",
                                    [
                                        self.user_id,
                                        book_id,
                                        r_status,
                                        r_start,
                                        r_end,
                                        record_data.get("rating") or 0,
                                    ],
                                )

                        # Whatever the import did to the Reading — inserted it,
                        # updated it, or found it already there — an In Progress
                        # one means the Book is not waiting.
                        if r_status == IN_PROGRESS_STATUS:
                            started.add(book_id)

                    import_count += 1

                for started_book_id in started:
                    self._clear_reading_list_row(conn, started_book_id)
        return import_count

    def start_reading(self, book_id: int) -> None:
        with self.pool.connection() as conn:
            with conn.transaction():
                from datetime import date

                start_date = date.today().isoformat()
                # The queue is touched only once the start is known to be allowed.
                self._require_chronology(conn, book_id, IN_PROGRESS_STATUS, start_date)
                # 1. Remove from reading list
                self._clear_reading_list_row(conn, book_id)
                # 2. Add In Progress record
                conn.execute(
                    "INSERT INTO readings (user_id, book_id, status, start_date) VALUES (%s, %s, %s, %s)",
                    [self.user_id, book_id, IN_PROGRESS_STATUS, start_date],
                )

    def save_recommendations(self, recommendations: list[dict[str, Any]]) -> None:
        with self.pool.connection() as conn:
            with conn.transaction():
                conn.execute("DELETE FROM recommendations WHERE user_id = %s", [self.user_id])
                for rec in recommendations:
                    conn.execute(
                        "INSERT INTO recommendations (user_id, title, author, isbn13, justification) VALUES (%s, %s, %s, %s, %s)",
                        [
                            self.user_id,
                            rec.get("title", ""),
                            rec.get("author", ""),
                            rec.get("isbn13", ""),
                            rec.get("justification", ""),
                        ],
                    )

    def update_setting(self, key: str, value: str) -> None:
        query = """
            INSERT INTO settings (user_id, key, value)
            VALUES (%s, %s, %s)
            ON CONFLICT (user_id, key) DO UPDATE
            SET value = EXCLUDED.value
        """
        with self.pool.connection() as conn:
            conn.execute(query, [self.user_id, key, value])

    @classmethod
    def find_user_id_by_email(cls, email: str) -> Optional[int]:
        """Return the id of the user with this email, or None when unknown.

        Read-only, and deliberately so: the MCP service reads as one configured
        reader and refuses to serve anybody else, so an email it has never seen
        is a refusal rather than a new account.
        """
        query = "SELECT id FROM users WHERE email = %s"
        with get_pool().connection() as conn:
            row_raw = conn.execute(query, [email]).fetchone()
        if not row_raw:
            return None
        row = cast(Dict[str, Any], row_raw)
        return int(row["id"])

    @classmethod
    def upsert_user(cls, email: str, name: str) -> int:
        """Upsert a user by email and return their ID. Used by auth flow."""
        query = """
            INSERT INTO users (email, name)
            VALUES (%s, %s)
            ON CONFLICT (email) DO UPDATE
            SET name = EXCLUDED.name
            RETURNING id
        """
        with get_pool().connection() as conn:
            row_raw = conn.execute(query, [email, name]).fetchone()
            if not row_raw:
                raise Exception("Failed to upsert user")
            row = cast(Dict[str, Any], row_raw)
            return int(row["id"])

"""One Author per name, however it was typed (#412).

`authors.name` is UNIQUE, so the same person could be stored twice by a second
casing or a stray space: production held `Robert HUTCHINSON` beside `Robert
Hutchinson`, and `Tristan gooley` beside `Tristan Gooley`, each pair two rows and
two pages. Identity is now the name with its case and whitespace folded away,
enforced by a unique index on that fold, so no writer can make the second row
again (`book_lamp.utils.authors.identity` and `PostgresStorage`).

Two repairs come with the index, because the index cannot be created while the
duplicates are there:

- Rows that differ only by case or whitespace are merged into one Author. The
  oldest row keeps its spelling and its page; the others' links move to it, and
  a merged link keeps the *earliest* position either row held, so the order the
  reader credited is the order they still read.
- A name the splitter doubled — `Graham Swift, Graham Swift` — becomes the one
  name it repeats. That is not a guess (ADR-0005): the halves are identical, so
  the reading is not a judgement about who a person is. The half is taken from
  the match itself rather than by splitting on the first comma, because a half
  may contain its own comma (`Smith, John, Smith, John`).

The 13 other production rows that hold two people in one name (`David Edmonds,
John Eidinow`) are deliberately left alone. Whether a comma joins two people or
belongs to one name cannot be decided from the string, so the reader has to say,
and the PR that carries this lists what is waiting on them.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-01
"""

from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None

#: The fold, kept identical to `book_lamp.utils.authors.identity` and
#: `PostgresStorage.AUTHOR_IDENTITY_SQL`. The index below uses this exact text,
#: because PostgreSQL only matches an expression as a conflict target when it is
#: written the same way.
IDENTITY = r"lower(btrim(regexp_replace(name, '\s+', ' ', 'g')))"

#: A name that is the same name twice, joined by a comma, in whatever case each
#: half was typed. `(?i)` is part of the pattern so the filter and the extraction
#: below read the same rows: a case-sensitive `substring` over a case-insensitive
#: filter would return NULL for `Graham Swift, graham swift`.
DOUBLED = r"(?i)^(.+?)\s*,\s*\1$"


def _half(column: str = "name") -> str:
    """The one name a doubled name repeats, read from the match itself.

    Reading the capture rather than splitting on the first comma matters: the
    half may hold a comma of its own (`Smith, John, Smith, John`).
    """
    return f"btrim(substring({column} from '{DOUBLED}'))"


def _renumber() -> None:
    """Number a Book's links from one, in the order they were credited.

    A merge can leave two links on one author and a gap in the positions, and a
    read orders by `position`, so the row numbers are settled once the links are.
    """
    op.execute("""
        UPDATE book_authors ba
        SET position = ordered.position
        FROM (
            SELECT book_id, author_id,
                   row_number() OVER (PARTITION BY book_id ORDER BY position, author_id) AS position
            FROM book_authors
        ) AS ordered
        WHERE ba.book_id = ordered.book_id AND ba.author_id = ordered.author_id
        """)


def upgrade() -> None:
    # Rows are copied onto a survivor and then deleted, which is only safe while
    # nobody can link a Book to a losing row in between: deployments run this
    # migration under an instance that is still serving creates. EXCLUSIVE blocks
    # writers and leaves readers alone, and it is held to the end of the migration.
    op.execute("LOCK TABLE authors, book_authors IN EXCLUSIVE MODE")

    # 1. A name that repeats itself is that one name. The survivor row is created
    #    first so the links below have something to move onto, whichever of the
    #    two spellings already exists.
    op.execute(f"""
        INSERT INTO authors (name)
        SELECT {_half()} FROM authors WHERE name ~ '{DOUBLED}'
        ON CONFLICT (name) DO NOTHING
        """)
    op.execute(f"""
        INSERT INTO book_authors (book_id, author_id, position)
        SELECT book_id, keep_id, MIN(position)
        FROM (
            SELECT ba.book_id, single.id AS keep_id, ba.position
            FROM book_authors ba
            JOIN authors doubled ON doubled.id = ba.author_id
            JOIN authors single ON single.name = {_half("doubled.name")}
            WHERE doubled.name ~ '{DOUBLED}'
        ) AS moved
        GROUP BY book_id, keep_id
        ON CONFLICT (book_id, author_id) DO UPDATE
        SET position = LEAST(book_authors.position, EXCLUDED.position)
        """)
    op.execute(f"DELETE FROM book_authors WHERE author_id IN (SELECT id FROM authors WHERE name ~ '{DOUBLED}')")
    op.execute(f"DELETE FROM authors WHERE name ~ '{DOUBLED}'")
    _renumber()

    # 2. Merge the rows the new identity says are one Author. The oldest row
    #    survives and keeps its spelling, so a page's URL and its Ex Libris line
    #    do not change for anybody who was already spelling it that way.
    op.execute(f"""
        CREATE TEMP TABLE author_identity AS
        SELECT id,
               {IDENTITY} AS identity,
               first_value(id) OVER (PARTITION BY {IDENTITY} ORDER BY id) AS keep_id
        FROM authors
        """)
    op.execute("""
        INSERT INTO book_authors (book_id, author_id, position)
        SELECT book_id, keep_id, MIN(position)
        FROM (
            SELECT ba.book_id, merged.keep_id, ba.position
            FROM book_authors ba
            JOIN author_identity merged ON merged.id = ba.author_id
            WHERE merged.id <> merged.keep_id
        ) AS moved
        GROUP BY book_id, keep_id
        ON CONFLICT (book_id, author_id) DO UPDATE
        SET position = LEAST(book_authors.position, EXCLUDED.position)
        """)
    op.execute("""
        DELETE FROM book_authors
        WHERE author_id IN (SELECT id FROM author_identity WHERE id <> keep_id)
        """)
    op.execute("DELETE FROM authors WHERE id IN (SELECT id FROM author_identity WHERE id <> keep_id)")
    op.execute("DROP TABLE author_identity")
    _renumber()

    # 3. Now the rule can be enforced rather than trusted to every caller.
    op.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS authors_identity_key ON authors (({IDENTITY}))")


def downgrade() -> None:
    # The merges cannot be undone: which spelling each Book credited before is
    # not recorded anywhere, so only the rule is removed.
    op.execute("DROP INDEX IF EXISTS authors_identity_key")

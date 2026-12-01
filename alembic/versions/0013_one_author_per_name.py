"""One Author per name, however it was typed (#412).

`authors.name` is UNIQUE, so the same person could be stored twice by a second
casing or a stray space: production held `Robert HUTCHINSON` beside `Robert
Hutchinson`, and `Tristan gooley` beside `Tristan Gooley`, each pair two rows and
two pages. Identity is now the name with its case and whitespace folded away
(`book_lamp.utils.authors.identity`), and every writer goes through
`PostgresStorage`, which looks an Author up by that fold and stores the first
spelling it finds.

Two repairs come with the change, because identity cannot be enforced while the
duplicates are there:

- Rows that differ only by case or whitespace are merged into one Author. The
  oldest row keeps its spelling and its page; the others' credits move onto it,
  and a Book credited to two of them keeps the *earliest* of the positions, so
  the order the reader credited is the order they still read.
- A name the splitter doubled — `Graham Swift, Graham Swift` — becomes the one
  name it repeats, however many times it repeats. That is not a guess (ADR-0005):
  the halves are identical, so the reading is not a judgement about who a person
  is.

Credits are moved rather than copied and deleted, which matters because
deployments run migrations under an instance that is still serving creates: a
credit written during the repair is moved with the others, and one that somehow
is not makes the final delete fail on its foreign key rather than leave a Book
with no Authors. The two tables are also write-locked for the repair, so nothing
can link a Book while it is being read.

The unique index on the fold is deliberately left to the next release. A
release's migrations run before the instance written for them starts, and the
instance being replaced looks Authors up by their exact name: the index would
refuse its creates for the seconds the two overlap. Folding in one release and
enforcing in the next is the two-step deploy `DEPLOYMENT.md` describes, and until
the index lands the rule is held by the writer, which is where duplicates came
from.

The 13 other production rows that hold two people in one name (`David Edmonds,
John Eidinow`) are deliberately left alone. Whether a comma joins two people or
belongs to one name cannot be decided from the string, so the reader has to say,
and the PR that carries this lists what is waiting on them.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-01
"""

import re
from typing import Any

from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None

#: The fold, kept identical to `book_lamp.utils.authors.identity` and
#: `PostgresStorage.AUTHOR_IDENTITY_SQL`, so the repair groups names the way the
#: writer looks them up.
IDENTITY = r"lower(btrim(regexp_replace(name, '\s+', ' ', 'g')))"

#: A name that is itself repeated, joined by commas, in whatever case each half
#: was typed. The group is the name. The repetition is written as one or more
#: halves, because an odd number repeats too: `A, A, A` is still just `A`. Read
#: in Python rather than by PostgreSQL so the halves resolve the way the list
#: payload does.
DOUBLED = re.compile(r"^(.+?)(?:\s*,\s*\1)+$", re.IGNORECASE)


def _terminal_name(name: str) -> str:
    """The name a repeated name resolves to, however many times it repeats.

    `Graham Swift, Graham Swift, Graham Swift, Graham Swift` is copied to a half
    that is still doubled, so the half is resolved again until it stops repeating:
    one pass would leave a survivor that the deletion below also removes.
    """
    current = name.strip()
    match = DOUBLED.match(current)
    while match:
        current = match.group(1).strip()
        match = DOUBLED.match(current)
    return current


def _renumber() -> None:
    """Number a Book's links from one, in the order they were credited.

    A merge can leave a gap in the positions, and a read orders by `position`, so
    the row numbers are settled once the links have moved.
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


def _move_links(bind: Any, loser_id: int, survivor_id: int) -> None:
    """Give a losing Author's credits to the survivor, without losing any.

    A Book credited to both keeps one link, at the earliest of the two positions.
    The remaining links are moved, not copied and deleted, so a credit written
    while this runs is moved with them; the final delete of the losing Author
    then either succeeds or fails on its foreign key.
    """
    bind.exec_driver_sql(
        """
        UPDATE book_authors keep
        SET position = LEAST(keep.position, losing.position)
        FROM book_authors losing
        WHERE keep.book_id = losing.book_id
          AND keep.author_id = %s
          AND losing.author_id = %s
        """,
        (survivor_id, loser_id),
    )
    bind.exec_driver_sql(
        """
        DELETE FROM book_authors losing
        WHERE losing.author_id = %s
          AND EXISTS (
              SELECT 1 FROM book_authors keep
              WHERE keep.book_id = losing.book_id AND keep.author_id = %s
          )
        """,
        (loser_id, survivor_id),
    )
    bind.exec_driver_sql(
        "UPDATE book_authors SET author_id = %s WHERE author_id = %s",
        (survivor_id, loser_id),
    )


def upgrade() -> None:
    # Nothing may link a Book while the rows are read and the losers deleted.
    # EXCLUSIVE blocks writers and leaves readers alone, and it is held to the end
    # of the migration. The tables are named in the order a writer takes them
    # (its links first, then the Author they name), so a writer that started first
    # finishes before this waits, rather than each waiting on the other.
    op.execute("LOCK TABLE book_authors, authors IN EXCLUSIVE MODE")
    bind = op.get_bind()

    # 1. A name that repeats itself is that one name.
    doubled = {
        int(author_id): name
        for author_id, name in bind.exec_driver_sql("SELECT id, name FROM authors").fetchall()
        if DOUBLED.match(name.strip())
    }
    if doubled:
        terminal = {author_id: _terminal_name(name) for author_id, name in doubled.items()}
        for resolved in set(terminal.values()):
            bind.exec_driver_sql(
                "INSERT INTO authors (name) VALUES (%s) ON CONFLICT (name) DO NOTHING",
                (resolved,),
            )
        survivors = {
            name: int(author_id) for author_id, name in bind.exec_driver_sql("SELECT id, name FROM authors").fetchall()
        }
        for author_id, resolved in terminal.items():
            survivor_id = survivors[resolved]
            if survivor_id != author_id:
                _move_links(bind, author_id, survivor_id)
        bind.exec_driver_sql("DELETE FROM authors WHERE id = ANY(%s)", (list(doubled),))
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
    for loser_id, keep_id in bind.exec_driver_sql(
        "SELECT id, keep_id FROM author_identity WHERE id <> keep_id"
    ).fetchall():
        _move_links(bind, int(loser_id), int(keep_id))
    op.execute("DELETE FROM authors WHERE id IN (SELECT id FROM author_identity WHERE id <> keep_id)")
    op.execute("DROP TABLE author_identity")
    _renumber()


def downgrade() -> None:
    # The merges cannot be undone: which spelling each Book credited before is
    # not recorded anywhere. Nothing else is left to undo.
    pass

"""Allow at most one open Reading per Book.

A Book is read one attempt at a time (see `book_lamp/utils/readings.py`): the
Readings form one non-overlapping chronology, and an open Reading — status
`In Progress` — is always the last one. Every write path enforces that now; this
is the database backstop for the case two requests race, where both read the
same chronology before either writes.

The index covers only the open Reading, because that is the rule a unique index
can state about a row on its own: one `(user_id, book_id)` pair may not have two
rows that are still open. The rest of the chronology compares dates and cannot
be a row constraint without rejecting a legitimate history.

Rows written before the rule may already break it. Which of two open attempts
ended, and when, is not something the data says, so this migration does not
close, merge or delete one. It names the affected Books and stops, leaving the
reader to end or delete one on the Book's page; the index is created on the
deployment after they have.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-02
"""

from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None

INDEX_NAME = "uq_readings_one_open_per_book"


def upgrade() -> None:
    bind = op.get_bind()
    duplicates = bind.exec_driver_sql("""
        SELECT user_id, book_id, array_agg(id ORDER BY id) AS reading_ids
        FROM readings
        WHERE status = 'In Progress' AND end_date IS NULL
        GROUP BY user_id, book_id
        HAVING count(*) > 1
        ORDER BY user_id, book_id
        """).fetchall()

    if duplicates:
        affected = "; ".join(
            f"user {row[0]}, book {row[1]}: readings {', '.join(str(reading) for reading in row[2])}"
            for row in duplicates
        )
        raise RuntimeError(
            "Cannot add one-open-Reading-per-Book: these Books already hold more than one open "
            f"Reading, and the repair must not choose which one ended. End or delete one of each "
            f"pair on the Book's page, then run this migration again. {affected}"
        )

    op.execute(f"""
        CREATE UNIQUE INDEX IF NOT EXISTS {INDEX_NAME}
        ON readings (user_id, book_id)
        WHERE status = 'In Progress' AND end_date IS NULL
        """)


def downgrade() -> None:
    op.execute(f"DROP INDEX IF EXISTS {INDEX_NAME}")

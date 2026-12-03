"""Store an Author's given names and family name (#424).

An Author's display name stays the one string every payload sends, but ordering
by family name should not have to re-read it. The split is the one the heuristic
has always made: "Family, Given" names the family name outright, and otherwise
the last word is the family name. The backfill stores that reading only where it
is defensible (ADR-0005); a single word, a list joined by ``&``, a role in
parentheses or a name with more than one comma keeps empty parts, and the
existing heuristic keeps ordering it exactly as it did before.

The columns are nullable because an Author can be legitimately unstructured. A
write may state the parts itself, and then they must compose the name; the
storage layer is where that is refused, so this migration only fills what the
name itself says.

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-02
"""

from typing import Optional, Tuple

import sqlalchemy as sa

from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def _name_parts(name: str) -> Optional[Tuple[str, str]]:
    """The parts this name states, kept identical to `authors.name_parts`.

    Migrations run under an instance that may still be the previous release, so
    the rule is copied rather than imported: this must keep resolving the way it
    did when it shipped.
    """
    cleaned = " ".join(str(name or "").split())
    if not cleaned or "&" in cleaned or "(" in cleaned or ")" in cleaned:
        return None

    if cleaned.count(",") == 1:
        family_name, _, given_names = cleaned.partition(",")
        family_name, given_names = family_name.strip(), given_names.strip()
        if not family_name or not given_names:
            return None
        if family_name.casefold() == given_names.casefold():
            return None
        return (given_names, family_name)

    if "," in cleaned:
        return None

    parts = cleaned.rsplit(" ", 1)
    if len(parts) == 2 and parts[0] and parts[1]:
        return (parts[0], parts[1])
    return None


def upgrade() -> None:
    # TEXT, like `authors.name`: a stored name is unrestricted, so a part must
    # not become the first length limit a real credit trips over.
    op.add_column("authors", sa.Column("given_names", sa.Text(), nullable=True))
    op.add_column("authors", sa.Column("family_name", sa.Text(), nullable=True))

    bind = op.get_bind()
    updates = []
    for author_id, name in bind.exec_driver_sql("SELECT id, name FROM authors").fetchall():
        split = _name_parts(name)
        if split:
            updates.append((author_id, split[1], split[0]))
    for author_id, family_name, given_names in updates:
        bind.exec_driver_sql(
            "UPDATE authors SET given_names = %s, family_name = %s WHERE id = %s",
            (given_names, family_name, author_id),
        )


def downgrade() -> None:
    # The display name was never rewritten, so dropping the parts loses only
    # what can be derived again from it.
    op.drop_column("authors", "family_name")
    op.drop_column("authors", "given_names")

"""Authorship: the names a Book is credited to.

A Book's Authors are a list, in the order the source credited them. Text enters
that list in one place, :func:`parse`, and leaves it in one place,
:func:`display`; nothing ever parses a display string back. That is the point:
the comma that means "Last, First" in a name never has to be told apart from a
comma separating two names, because a list never arrives as a comma-joined
string.

Two rules keep the list authoritative:

- A source that gives a list (Open Library, Google Books, a CSV column) is taken
  as given. A source that gives one name — iTunes' artist, a person's typed
  text — contributes one Author per name it actually lists, and
  :func:`parse` is what reads that text.
- An Author is identified by name (see ``CONTEXT.md``): two spellings are two
  Authors, each with its own page. Case and stray whitespace are not spelling,
  so :func:`identity` folds them away and one person keeps one page.

:func:`slug` and :func:`matches` are how an Author gets a page, and
:func:`sort_key` is how a shelf of Books is ordered by family name.
"""

import re
from typing import Iterable, List, Mapping, Optional, Tuple


def parse(text: str) -> List[str]:
    """Read text that lists several Authors into the names it lists.

    Use this only for text that is a list of names: a payload field, a CSV
    column, or something a person typed. A provider's single value is one
    Author, so it never comes through here.

    Semicolons separate names unambiguously, as do " and " and " & ". A single
    comma is read as "Last, First" — the one genuinely ambiguous mark — and two
    or more commas are read as a list, which is how a bare "A, B, C" is handled.
    """
    if not text or not text.strip():
        return []

    # A semicolon is the unambiguous list separator, so it decides the split
    # outright: it is what "Last, First" entries are joined with.
    if ";" in text:
        return [name.strip() for name in text.split(";") if name.strip()]

    # " and " / " & " join names too, and cannot appear inside one. Commas are
    # left alone for the moment, because "Last, First" uses one.
    joined = text.replace(" and ", " || ").replace(" & ", " || ")

    names: List[str] = []
    for part in joined.split(" || "):
        part = part.strip()
        if not part:
            continue
        if part.count(",") > 1:
            # More than one comma cannot be a single "Last, First" name, so it
            # is a bare list separated by commas.
            names.extend(name.strip() for name in part.split(",") if name.strip())
        else:
            names.append(part)
    return names


def display(names: Iterable[str]) -> str:
    """The one-line form of a Book's Authors: what a reader sees.

    A projection, never an input: the result is not meant to be parsed back,
    which is why ", " is safe to use for a list of people.
    """
    cleaned = [str(name).strip() for name in names if str(name).strip()]
    return ", ".join(cleaned)


def identity(name: str) -> str:
    """The key that decides whether two names are the same Author.

    Case and stray whitespace are not spelling: ``Tristan gooley`` and
    ``Tristan  Gooley`` are one person, and a Book must not end up with two
    pages for them. Everything else is spelling, so ``Sara`` and ``Sarah`` stay
    two Authors.

    The Postgres adapter folds the same way when it looks an Author up, so a row
    it writes and a name held in the application agree about identity.
    """
    return " ".join(str(name).split()).lower()


def one_author_per_name(names: Iterable[str]) -> List[str]:
    """The names with blanks dropped and repeats of one Author folded away.

    The first spelling wins, so a Book keeps the name its source gave first and
    a provider that credits the same person twice cannot double the credit.
    """
    return [name for name, _, _ in fold_author_names(names)]


def slug(name: str) -> str:
    """The URL segment that names an Author.

    Frozen: every author link already handed out depends on this shape, so it
    keeps the spaces-to-hyphens and dropped dots it has always had.
    """
    if not name:
        return ""
    # Collapse whitespace first, so "Tristan  Gooley" reaches the same page as
    # "Tristan Gooley" (see :func:`identity`).
    return " ".join(name.split()).lower().replace(" ", "-").replace(".", "")


def matches(name: str, author_slug: str) -> bool:
    """Whether ``name`` is the Author the page at ``author_slug`` is about.

    Runs of hyphens collapse on both sides: `tristan--gooley` was handed out for
    a name stored with doubled spaces, and a name with a spaced hyphen
    (`Jean - Paul Sartre`) slugs to `jean---paul-sartre`. Either way the link has
    to reach the one page the name has.
    """
    if not author_slug:
        return False
    return re.sub(r"-+", "-", slug(name)) == re.sub(r"-+", "-", author_slug.strip().lower())


def name_parts(name: str) -> Optional[Tuple[str, str]]:
    """The given names and family name a stored name states, if it states them.

    Returns ``(given_names, family_name)`` for the two shapes a person's name is
    written in: "Family, Given" and "Given Family". A single word, a name with
    more than one comma, a role in parentheses or a list joined by ``&`` does not
    state a split this function can defend, so it returns ``None`` rather than
    guess (ADR-0005). A name whose comma halves repeat (the doubled Author of
    #412) is not a "Family, Given" name either.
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


#: Messages for author_parts that cannot be stored, shared with routes.
AUTHOR_PARTS_NOT_PARALLEL_MESSAGE = "author_parts must be a list parallel to authors"
AUTHOR_PARTS_NOT_OBJECT_MESSAGE = "each author_parts entry must be an object or null"
INCOMPLETE_AUTHOR_PARTS_MESSAGE = "given names and family name must be written together"
MISMATCHED_AUTHOR_PARTS_MESSAGE = "the name parts do not read the Author's name"


class IncompleteAuthorNameParts(ValueError):
    """Raised when only one of a pair of name parts is given."""


class MismatchedAuthorNameParts(ValueError):
    """Raised when a pair of name parts does not compose the Author's name."""


def author_parts_mismatch_message(name: str) -> str:
    """The message for name parts that do not compose this Author's name."""
    return f"{MISMATCHED_AUTHOR_PARTS_MESSAGE} {name!r}"


def stated_name_parts(
    name: str,
    given_names: Optional[str],
    family_name: Optional[str],
) -> Tuple[str, str]:
    """The pair a write states, refusing one that is not a reading of its name.

    This is the one place a stated pair is checked, so the API and both storage
    adapters answer the same way. One part without the other is a disagreement,
    not a name, and so is a pair the written name cannot compose.
    """
    if given_names is None and family_name is None:
        raise ValueError("no name parts were stated")
    if given_names is None or family_name is None:
        raise IncompleteAuthorNameParts(INCOMPLETE_AUTHOR_PARTS_MESSAGE)

    given, family = str(given_names).strip(), str(family_name).strip()
    if not given or not family or not parts_match(name, given, family):
        raise MismatchedAuthorNameParts(author_parts_mismatch_message(name))
    return (given, family)


def resolve_name_parts(
    name: str,
    given_names: Optional[str] = None,
    family_name: Optional[str] = None,
) -> Tuple[Optional[str], Optional[str]]:
    """The parts to store beside a name: the stated pair, or the name's own split.

    With neither part stated, the name's defensible split is used; a stated pair
    is checked by `stated_name_parts`, so every caller answers the same way.
    """
    if given_names is None and family_name is None:
        return name_parts(name) or (None, None)
    return stated_name_parts(name, given_names, family_name)


def fold_author_names(
    names: Iterable[str],
    author_parts: Optional[Iterable[Optional[Mapping[str, str]]]] = None,
) -> List[Tuple[str, Optional[str], Optional[str]]]:
    """One entry per Author, with its stated parts, in the order first credited.

    Folding names and their parts together keeps the shared identity rule in one
    place: a repeated credit is dropped with the parts that came with it, not
    left to a second copy of the loop that could drift.
    """
    parts_list = list(author_parts) if author_parts is not None else []
    kept: List[Tuple[str, Optional[str], Optional[str]]] = []
    seen: set[str] = set()
    for index, raw_name in enumerate(names):
        name = str(raw_name).strip()
        key = identity(name)
        if not key or key in seen:
            continue
        seen.add(key)
        part = parts_list[index] if index < len(parts_list) else None
        given = str(part.get("given_names") or "").strip() or None if part else None
        family = str(part.get("family_name") or "").strip() or None if part else None
        kept.append((name, given, family))
    return kept


def parts_match(name: str, given_names: str, family_name: str) -> bool:
    """Whether these parts are a reading of this name, in either shape.

    A different but plausible split of the same words is allowed ("Ludwig" and
    "van Beethoven" both read "Ludwig van Beethoven"); a pair naming different
    people is not.
    """
    cleaned_name = " ".join(str(name or "").split())
    composed = [
        " ".join(f"{given_names} {family_name}".split()),
        " ".join(f"{family_name}, {given_names}".split()),
    ]
    return any(composed_name.casefold() == cleaned_name.casefold() for composed_name in composed)


def sort_key(
    name: str,
    given_names: Optional[str] = None,
    family_name: Optional[str] = None,
) -> Tuple[str, str]:
    """Order one Author by family name, then given names, both lowercased.

    When the Author has stored parts they decide the order, so a family name the
    heuristic would misread (``van Beethoven``) sorts where a person would put
    it. An Author with no stored parts falls back to the rule the app has always
    used: "Family, Given" says which part is the family name outright, and
    otherwise the last word is taken as it.
    """
    if not name or not name.strip():
        return ("", "")

    if family_name and family_name.strip():
        return (family_name.strip().lower(), (given_names or "").strip().lower())

    name = name.strip()
    if "," in name:
        family, _, given = name.partition(",")
        return (family.strip().lower(), given.strip().lower())

    parts = name.rsplit(" ", 1)
    if len(parts) == 2:
        return (parts[1].lower(), parts[0].lower())
    return (name.lower(), "")

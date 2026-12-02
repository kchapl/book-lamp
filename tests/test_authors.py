"""The authorship module: names in, names out.

The list is the representation; text is read once at an edge (`parse`) and
written once for the page (`display`). These tests pin the two rules that make
that safe: a list is never re-parsed, and a single comma still means
"Last, First".
"""

from book_lamp.utils.authors import (
    display,
    identity,
    matches,
    name_parts,
    one_author_per_name,
    parse,
    parts_match,
    slug,
    sort_key,
)


def test_parse_reads_a_semicolon_list():
    """A semicolon is the unambiguous separator, so it decides the split."""
    assert parse("Neil Gaiman; Terry Pratchett") == ["Neil Gaiman", "Terry Pratchett"]


def test_parse_reads_and_and_ampersand_lists():
    """' and ' and ' & ' join names and cannot appear inside one."""
    assert parse("Neil Gaiman and Terry Pratchett") == ["Neil Gaiman", "Terry Pratchett"]
    assert parse("Neil Gaiman & Terry Pratchett") == ["Neil Gaiman", "Terry Pratchett"]


def test_parse_reads_a_single_comma_as_last_first():
    """One comma is a name's own, not a separator between two."""
    assert parse("Austen, Jane") == ["Austen, Jane"]


def test_parse_reads_two_commas_as_a_list():
    """Two commas cannot be one 'Last, First' name, so it is a bare list."""
    assert parse("Gaiman, Pratchett, Adams") == ["Gaiman", "Pratchett", "Adams"]


def test_parse_ignores_blank_parts():
    """Separators next to each other, or at the end, name nobody."""
    assert parse(" Gaiman ; ; Pratchett ; ") == ["Gaiman", "Pratchett"]
    assert parse("") == []
    assert parse("   ") == []


def test_display_joins_what_a_reader_reads():
    """The display string is a projection, so it uses ordinary prose commas."""
    assert display(["Neil Gaiman", "Terry Pratchett"]) == "Neil Gaiman, Terry Pratchett"
    assert display([" Jane Austen ", ""]) == "Jane Austen"
    assert display([]) == ""


def test_identity_folds_case_and_whitespace_but_not_spelling():
    """`Tristan gooley` and `Tristan  Gooley` are one Author; `Sara` is not `Sarah`."""
    assert identity("Tristan Gooley") == identity("tristan gooley") == identity("  Tristan   Gooley ")
    assert identity("Sara") != identity("Sarah")
    assert identity("Robert HUTCHINSON") == identity("Robert Hutchinson")


def test_one_author_per_name_keeps_the_first_spelling():
    """A name repeated within one Book is one credit, said the way it was first said."""
    assert one_author_per_name(["Graham Swift", "Graham Swift"]) == ["Graham Swift"]
    assert one_author_per_name(["Tristan gooley", "Tristan Gooley"]) == ["Tristan gooley"]
    assert one_author_per_name(["Neil Gaiman", "Terry Pratchett"]) == ["Neil Gaiman", "Terry Pratchett"]
    assert one_author_per_name(["", "  "]) == []


def test_slug_keeps_its_shape():
    """Author links that have been handed out depend on this exact transform."""
    assert slug("Jane Austen") == "jane-austen"
    assert slug("J.R.R. Tolkien") == "jrr-tolkien"
    # Frozen: a comma or a hyphen survives, because it is part of the name.
    assert slug("Austen, Jane") == "austen,-jane"
    assert slug("Saint-Exupéry") == "saint-exupéry"
    # Stray spacing reaches the same page rather than a second one.
    assert slug("Tristan  Gooley") == slug("Tristan Gooley") == "tristan-gooley"
    assert slug("") == ""


def test_matches_compares_the_page_slug():
    """A page's slug identifies its Author, whatever the URL's case."""
    assert matches("Jane Austen", "jane-austen")
    assert matches("Jane Austen", "JANE-AUSTEN")
    assert not matches("Jane Austen", "neil-gaiman")
    assert not matches("Jane Austen", "")
    # A name stored with doubled spaces was handed out as `tristan--gooley`;
    # those links still have to reach the one page the name has.
    assert matches("Tristan Gooley", "tristan--gooley")
    # A spaced hyphen slugs to a run of them, and that is the URL the page links.
    assert matches("Jean - Paul Sartre", "jean---paul-sartre")


def test_name_parts_reads_only_the_splits_a_name_states():
    """Both written orders state a split; a list, a role or one word does not."""
    assert name_parts("Jane Austen") == ("Jane", "Austen")
    assert name_parts("Austen, Jane") == ("Jane", "Austen")
    assert name_parts("J.R.R. Tolkien") == ("J.R.R.", "Tolkien")
    assert name_parts("Homer") is None
    assert name_parts("Neil Gaiman & Terry Pratchett") is None
    assert name_parts("Editors (ed.)") is None
    assert name_parts("A, B, C") is None
    assert name_parts("Graham Swift, Graham Swift") is None
    assert name_parts("") is None


def test_parts_match_a_split_of_the_same_words():
    """A different reading of the same name is allowed; a different person is not."""
    assert parts_match("Ludwig van Beethoven", "Ludwig", "van Beethoven")
    assert parts_match("Ludwig van Beethoven", "Ludwig van", "Beethoven")
    assert parts_match("Austen, Jane", "Jane", "Austen")
    assert not parts_match("Ludwig van Beethoven", "Jane", "Doe")


def test_sort_key_puts_the_family_name_first():
    """Sorting by family name works for both orders a name is written in."""
    assert sort_key("Austen, Jane") == ("austen", "jane")
    assert sort_key("Jane Austen") == ("austen", "jane")
    assert sort_key("Homer") == ("homer", "")
    assert sort_key("") == ("", "")


def test_sort_key_prefers_a_stored_family_name_over_its_heuristic():
    """A family name the heuristic would misread is read as stored."""
    assert sort_key("Ludwig van Beethoven") == ("beethoven", "ludwig van")
    assert sort_key("Ludwig van Beethoven", "Ludwig", "van Beethoven") == ("van beethoven", "ludwig")

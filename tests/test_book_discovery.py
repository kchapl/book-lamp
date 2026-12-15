"""Finding a Book the reader does not own yet, by title or author.

External providers are stubbed throughout: the suite never calls them.
"""

import json
import time

import pytest
import requests

import book_lamp.services.book_lookup as lookup_module


def _candidate(isbn: str, title: str = "Dune", **extra):
    return {"isbn13": isbn, "title": title, "author": "Frank Herbert", **extra}


def test_a_combined_title_and_a_separate_pair_do_not_double_the_subtitle():
    """One provider's title carries the subtitle; the other keeps it beside."""
    merged = lookup_module._merge_metadata(
        {"title": "Piranesi: A Novel"},
        {"title": "Piranesi", "subtitle": "A Novel"},
    )

    assert merged["title"] == "Piranesi"
    assert merged["subtitle"] == "A Novel"


def test_a_separate_pair_and_a_combined_title_do_not_double_the_subtitle():
    """The same merge with the providers arriving in the other order."""
    merged = lookup_module._merge_metadata(
        {"title": "Piranesi", "subtitle": "A Novel"},
        {"title": "Piranesi: A Novel"},
    )

    assert (merged["title"], merged["subtitle"]) == ("Piranesi", "A Novel")


def test_a_provider_that_repeats_its_subtitle_does_not_double_it():
    """A combined title beside that same subtitle is one name, not two."""
    merged = lookup_module._merge_metadata(
        {"isbn13": "9781635575637"},
        {"title": "Piranesi: A Novel", "subtitle": "A Novel"},
    )

    assert (merged["title"], merged["subtitle"]) == ("Piranesi", "A Novel")


def test_search_books_merges_providers_and_dedupes_on_isbn(monkeypatch):
    """One edition described by two providers is one candidate."""
    monkeypatch.setattr(
        lookup_module,
        "_open_library_title_search",
        lambda *args, **kwargs: [_candidate("111"), _candidate("222")],
    )
    monkeypatch.setattr(
        lookup_module,
        "_google_books_title_search",
        lambda *args, **kwargs: [_candidate("222"), _candidate("333")],
    )
    monkeypatch.setattr(
        lookup_module,
        "lookup_books_by_author",
        lambda *args, **kwargs: [_candidate("444", title="Dune Messiah")],
    )

    results = lookup_module.search_books("Dune")

    assert [book["isbn13"] for book in results] == ["111", "222", "333", "444"]


def test_search_books_raises_when_every_provider_fails(monkeypatch):
    """A failed search is not the same answer as no matches."""

    def unavailable(*args, **kwargs):
        raise RuntimeError("provider down")

    monkeypatch.setattr(lookup_module, "_open_library_title_search", unavailable)
    monkeypatch.setattr(lookup_module, "_google_books_title_search", unavailable)
    monkeypatch.setattr(lookup_module, "lookup_books_by_author", unavailable)

    with pytest.raises(lookup_module.BookSearchUnavailable):
        lookup_module.search_books("Dune")


class _Response:
    def __init__(self, payload: dict, status: int = 200) -> None:
        self._payload = payload
        self.status_code = status

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")

    def iter_content(self, chunk_size: int = 1):
        yield json.dumps(self._payload).encode()

    def close(self) -> None:
        pass

    def json(self) -> dict:
        return self._payload


class _Session:
    def __init__(self, *responses: _Response) -> None:
        self._responses = list(responses)

    def get(self, *args: object, **kwargs: object) -> _Response:
        return self._responses.pop(0)


def test_search_books_reports_an_outage_when_providers_return_http_errors(monkeypatch):
    """A 429 or 503 JSON body is a failed provider, not an empty result."""
    # Open Library's title search, then Google Books, then the author search.
    # The first two refuse at once (429); the author search answers 503 three
    # times, so its retries are spent before the search is declared unavailable.
    session = _Session(
        _Response({"error": "rate limited"}, status=429),
        _Response({"error": {"code": 429}}, status=429),
        _Response({"error": "rate limited"}, status=503),
        _Response({"error": "rate limited"}, status=503),
        _Response({"error": "rate limited"}, status=503),
    )
    monkeypatch.setattr(lookup_module, "_get_session", lambda: session)
    monkeypatch.setattr(lookup_module.time, "sleep", lambda seconds: None)

    with pytest.raises(lookup_module.BookSearchUnavailable):
        lookup_module.search_books("Dune")


def test_search_books_returns_nothing_when_a_provider_answers_empty(monkeypatch):
    """At least one provider was reachable, so an empty answer means no matches."""
    monkeypatch.setattr(lookup_module, "_open_library_title_search", lambda *args, **kwargs: [])
    monkeypatch.setattr(
        lookup_module,
        "_google_books_title_search",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("down")),
    )
    monkeypatch.setattr(
        lookup_module,
        "lookup_books_by_author",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("down")),
    )

    assert lookup_module.search_books("A Book That Does Not Exist") == []


def test_discover_route_returns_candidates(authenticated_client, monkeypatch):
    monkeypatch.setattr(
        lookup_module,
        "search_books",
        lambda query: [_candidate("111", "Dune", publication_year=1965)],
    )

    resp = authenticated_client.get("/api/books/discover?q=Dune")

    assert resp.status_code == 200
    payload = resp.get_json()
    assert payload["query"] == "Dune"
    assert [b["title"] for b in payload["books"]] == ["Dune"]
    assert payload["books"][0]["isbn13"] == "111"


def test_discover_route_omits_books_the_reader_already_has(authenticated_client, monkeypatch):
    from book_lamp.app import get_storage

    get_storage().add_book(isbn13="111", title="Dune", authors=["Frank Herbert"])
    monkeypatch.setattr(
        lookup_module,
        "search_books",
        lambda query: [_candidate("111"), _candidate("222", "Dune Messiah")],
    )

    payload = authenticated_client.get("/api/books/discover?q=Dune").get_json()

    assert [b["isbn13"] for b in payload["books"]] == ["222"]


def test_discover_route_says_when_nothing_matched(authenticated_client, monkeypatch):
    monkeypatch.setattr(lookup_module, "search_books", lambda query: [])

    resp = authenticated_client.get("/api/books/discover?q=nothing-matches")

    assert resp.status_code == 200
    assert resp.get_json()["books"] == []


def test_discover_route_reports_a_provider_failure(authenticated_client, monkeypatch):
    def unavailable(query):
        raise lookup_module.BookSearchUnavailable("down")

    monkeypatch.setattr(lookup_module, "search_books", unavailable)

    resp = authenticated_client.get("/api/books/discover?q=Dune")

    assert resp.status_code == 502
    assert "unavailable" in resp.get_json()["error"].lower()


def test_discover_route_requires_a_query(authenticated_client):
    resp = authenticated_client.get("/api/books/discover")

    assert resp.status_code == 400


def test_open_library_title_search_asks_one_free_text_search(monkeypatch):
    """One Open Library request, wide enough to hold every edition it describes.

    The free-text search already finds the edition that drops a leading article
    or carries a subtitle. Asking the exact title field as well spent a second
    request on editions the first answer had described, so the page is asked for
    wider instead.
    """
    answer = {
        "docs": [
            {
                "title": "A History of England in 100 Places",
                "author_name": ["John Julius Norwich"],
                "isbn": ["9781848546066"],
                "first_publish_year": 2011,
            },
            {
                "title": "A History of England in 100 Places: From Stonehenge to the Gherkin",
                "author_name": ["John Julius Norwich"],
                "isbn": ["9781848546073"],
                "first_publish_year": 2011,
            },
            {
                "title": "History of England in 100 Places",
                "author_name": ["Philip Wilkinson"],
                "isbn": ["9781848025097"],
                "first_publish_year": 2018,
                "publisher": ["Historic England Publishing"],
            },
            {
                "title": "The History of Tom Jones",
                "author_name": ["Henry Fielding"],
                "isbn": ["9780140430097"],
            },
        ]
    }

    calls = []

    class _SingleSearch:
        def get(self, url, params=None, **kwargs):
            params = params or {}
            calls.append((url, params))
            if url == lookup_module.OPEN_LIBRARY_SEARCH_API and "q" in params:
                return _Response(answer)
            return _Response({"docs": []})  # Google Books and the author search

    monkeypatch.setattr(lookup_module, "_get_session", lambda: _SingleSearch())

    results = lookup_module.search_books("A history of England in 100 places")

    isbns = [candidate["isbn13"] for candidate in results]
    assert "9781848546066" in isbns
    assert "9781848546073" in isbns
    assert "9781848025097" in isbns
    # A loose search returns near-misses; they are not answers to this question.
    assert "9780140430097" not in isbns
    # The exact title first, then the article-dropped and subtitled forms.
    assert isbns[0] == "9781848546066"

    # Open Library answers with one free-text request: no call scopes the title
    # field, and the page is wide enough to keep the editions ranked below it.
    assert all("title" not in params for _, params in calls)
    title_queries = [params for url, params in calls if url == lookup_module.OPEN_LIBRARY_SEARCH_API and "q" in params]
    assert len(title_queries) == 1
    assert title_queries[0]["limit"] == "20"


@pytest.mark.parametrize(
    "candidate_title, expected_rank",
    [
        ("A history of England in 100 places", 0),
        ("A HISTORY OF ENGLAND IN 100 PLACES", 0),
        ("History of England in 100 Places", 1),
        ("A History of England in 100 Places From Stonehenge To The Gherkin", 1),
        ("The History of Tom Jones", 4),
        ("The Picture of Dorian Gray", 4),
    ],
)
def test_title_match_rank_folds_articles_punctuation_and_subtitles(candidate_title, expected_rank):
    rank = lookup_module._title_match_rank(
        {"title": candidate_title, "authors": ["Philip Wilkinson"]},
        "A history of England in 100 places",
        "",
    )

    assert rank[0] == expected_rank


@pytest.mark.parametrize(
    "candidate_title, expected_rank",
    [
        ("Hail Mary", 0),
        ("Hail Mary: The Story of Apollo", 1),
        # The query is the part of the title the reader remembers, and it need
        # not be the part the title starts with.
        ("Project Hail Mary", 2),
        # The same words, reordered: still the title the reader means.
        ("Mary Hail", 3),
        ("Dune", 4),
    ],
)
def test_title_match_rank_places_a_query_inside_a_longer_title(candidate_title, expected_rank):
    rank = lookup_module._title_match_rank(
        {"title": candidate_title, "authors": ["Andy Weir"]},
        "Hail Mary",
        "",
    )

    assert rank[0] == expected_rank


def test_search_books_keeps_a_title_that_contains_the_query(monkeypatch):
    """Searching "Hail Mary" must not report nothing because of "Project"."""
    monkeypatch.setattr(
        lookup_module,
        "_open_library_title_search",
        lambda *args, **kwargs: [_candidate("9780593135204", title="Project Hail Mary")],
    )
    monkeypatch.setattr(lookup_module, "_google_books_title_search", lambda *args, **kwargs: [])
    monkeypatch.setattr(lookup_module, "lookup_books_by_author", lambda *args, **kwargs: [])

    results = lookup_module.search_books("Hail Mary")

    assert [candidate["title"] for candidate in results] == ["Project Hail Mary"]


@pytest.mark.parametrize("query", ["Earthsea", "Earthsea Wizard", "A Wizard of Earthsea"])
def test_search_books_keeps_a_partial_title_query(monkeypatch, query):
    """A reader who remembers part of a title, in any order, finds the Book.

    The discovery box is labelled title-or-author, and a reader who types a word
    from the middle of a title is asking a question the search must answer.
    """
    monkeypatch.setattr(
        lookup_module,
        "_open_library_title_search",
        lambda *args, **kwargs: [_candidate("9780547773742", title="A Wizard of Earthsea")],
    )
    monkeypatch.setattr(lookup_module, "_google_books_title_search", lambda *args, **kwargs: [])
    monkeypatch.setattr(lookup_module, "lookup_books_by_author", lambda *args, **kwargs: [])

    results = lookup_module.search_books(query)

    assert [candidate["isbn13"] for candidate in results] == ["9780547773742"]


@pytest.mark.parametrize("candidate_title", ["Ender's Game", "Ender’s Game"])
def test_search_books_folds_an_apostrophe_the_query_leaves_out(monkeypatch, candidate_title):
    """A reader who types "Enders Game" is asking for "Ender's Game".

    An apostrophe inside a word is punctuation, not a word break: folding one
    title to "ender s game" and the other to "enders game" would rank the answer
    as a near-miss and drop it before the route ever sees the ISBN.
    """
    monkeypatch.setattr(
        lookup_module,
        "_open_library_title_search",
        lambda *args, **kwargs: [_candidate("9780812550702", title=candidate_title)],
    )
    monkeypatch.setattr(lookup_module, "_google_books_title_search", lambda *args, **kwargs: [])
    monkeypatch.setattr(lookup_module, "lookup_books_by_author", lambda *args, **kwargs: [])

    results = lookup_module.search_books("Enders Game")

    assert [candidate["isbn13"] for candidate in results] == ["9780812550702"]


def test_search_books_keeps_the_providers_that_answer(monkeypatch):
    """One failing provider leaves the others to answer."""

    def down(*args, **kwargs):
        raise RuntimeError("provider down")

    monkeypatch.setattr(lookup_module, "_open_library_title_search", down)
    monkeypatch.setattr(lookup_module, "_google_books_title_search", lambda *args, **kwargs: [_candidate("111")])
    monkeypatch.setattr(lookup_module, "lookup_books_by_author", down)

    assert [candidate["isbn13"] for candidate in lookup_module.search_books("Dune")] == ["111"]


def test_search_books_keeps_an_author_answer_that_does_not_match_the_title(monkeypatch):
    """A query naming an author is answered by that author's Books."""
    monkeypatch.setattr(lookup_module, "_open_library_title_search", lambda *args, **kwargs: [])
    monkeypatch.setattr(lookup_module, "_google_books_title_search", lambda *args, **kwargs: [])
    monkeypatch.setattr(
        lookup_module,
        "lookup_books_by_author",
        lambda *args, **kwargs: [_candidate("555", title="The Left Hand of Darkness")],
    )

    results = lookup_module.search_books("Ursula K. Le Guin")

    assert [candidate["isbn13"] for candidate in results] == ["555"]


def test_a_failed_title_search_is_not_reported_as_no_matches(monkeypatch):
    """An empty author index is not evidence that a title does not exist.

    A book title asked of the author search matches no author, so it answers
    empty while the title searches are down. Reading that as "nothing matched"
    would tell the reader a Book no provider carries.
    """

    def down(*args, **kwargs):
        raise RuntimeError("provider down")

    monkeypatch.setattr(lookup_module, "_open_library_title_search", down)
    monkeypatch.setattr(lookup_module, "_google_books_title_search", down)
    monkeypatch.setattr(lookup_module, "lookup_books_by_author", lambda *args, **kwargs: [])

    with pytest.raises(lookup_module.BookSearchUnavailable):
        lookup_module.search_books("King John: Treachery, Tyranny and the Road to Magna Carta")


def test_an_author_answer_stands_when_the_title_searches_fail(monkeypatch):
    """When the title searches are down, an author's Books are still an answer."""

    def down(*args, **kwargs):
        raise RuntimeError("provider down")

    monkeypatch.setattr(lookup_module, "_open_library_title_search", down)
    monkeypatch.setattr(lookup_module, "_google_books_title_search", down)
    monkeypatch.setattr(
        lookup_module,
        "lookup_books_by_author",
        lambda *args, **kwargs: [_candidate("555", title="The Left Hand of Darkness")],
    )

    results = lookup_module.search_books("Ursula K. Le Guin")

    assert [candidate["isbn13"] for candidate in results] == ["555"]


def test_a_provider_that_is_briefly_down_is_asked_again(monkeypatch):
    """A 503 is a provider having a bad moment, not a refusal of the question."""
    session = _Session(
        _Response({"error": "unavailable"}, status=503),
        _Response({"docs": [{"title": "Dune", "isbn": ["9780441013593"]}]}),
    )
    monkeypatch.setattr(lookup_module, "_get_session", lambda: session)
    monkeypatch.setattr(lookup_module.time, "sleep", lambda seconds: None)

    results = lookup_module._open_library_title_search("Dune", None)

    assert [candidate["isbn13"] for candidate in results] == ["9780441013593"]


def test_a_provider_that_stays_down_is_not_asked_forever(monkeypatch):
    """The retries are bounded, and the pauses between them grow."""
    session = _Session(*[_Response({"error": "unavailable"}, status=503) for _ in range(3)])
    pauses: list = []
    monkeypatch.setattr(lookup_module, "_get_session", lambda: session)
    monkeypatch.setattr(lookup_module.time, "sleep", pauses.append)

    with pytest.raises(requests.HTTPError):
        lookup_module._open_library_title_search("Dune", None, strict=True)

    assert pauses == [0.5, 1.0]


def test_a_provider_that_outlasts_the_search_budget_is_not_asked_again(monkeypatch):
    """A retry has to fit inside the search deadline instead of extending it."""
    session = _Session(*[_Response({"error": "unavailable"}, status=503) for _ in range(3)])
    now = [1000.0]
    pauses: list = []
    monkeypatch.setattr(lookup_module.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(
        lookup_module.time,
        "sleep",
        lambda seconds: (pauses.append(seconds), now.__setitem__(0, now[0] + seconds)),
    )

    with pytest.raises(requests.HTTPError):
        lookup_module._get_with_retry(session, "https://example.test", deadline=1000.4)

    assert pauses == []
    assert len(session._responses) == 2


def test_a_trickling_answer_meets_the_search_deadline(monkeypatch):
    """A body that never pauses long enough to time out is still cut off.

    The read timeout only measures one wait, so a provider sending a byte just
    often enough would never trip it. The deadline is counted on every chunk.
    """
    now = [1000.0]
    monkeypatch.setattr(lookup_module.time, "monotonic", lambda: now[0])

    class _Trickle:
        status_code = 200

        def iter_content(self, chunk_size: int = 1):
            while True:
                now[0] += 0.5
                yield b" "

        def close(self) -> None:
            pass

    class _TricklingSession:
        def get(self, *args, **kwargs):
            return _Trickle()

    with pytest.raises(requests.Timeout):
        lookup_module._get_with_retry(_TricklingSession(), "https://example.test", deadline=1000.2)


def test_an_answer_inside_the_deadline_is_read_in_full(monkeypatch):
    """Every chunk read under the deadline is the JSON the caller gets."""
    monkeypatch.setattr(lookup_module.time, "monotonic", lambda: 1000.0)
    body = json.dumps({"docs": [{"title": "Dune"}]}).encode()

    class _Streamed:
        status_code = 200

        def iter_content(self, chunk_size: int = 1):
            yield body[:10]
            yield body[10:]

        def close(self) -> None:
            pass

    class _StreamedSession:
        def get(self, *args, **kwargs):
            return _Streamed()

    response = lookup_module._get_with_retry(_StreamedSession(), "https://example.test", deadline=1005.0)

    assert response.json() == {"docs": [{"title": "Dune"}]}


def test_an_attempt_gets_all_the_time_that_is_left(monkeypatch):
    """A provider that answers inside its budget is not cut off at half of it."""
    seen = {}

    class _Recording:
        def get(self, url, params=None, timeout=None, stream=False):
            seen["timeout"] = timeout
            seen["stream"] = stream
            return _Response({"items": []})

    monkeypatch.setattr(lookup_module.time, "monotonic", lambda: 1000.0)
    lookup_module._get_with_retry(_Recording(), "https://example.test", deadline=1005.0)

    # The connect and the read each get the time that is left, so one attempt
    # cannot spend the budget twice over.
    assert seen["timeout"] == (5.0, 5.0)
    assert seen["stream"] is True


def test_a_call_that_outlasts_the_deadline_is_abandoned():
    """The deadline bounds the whole call, not one socket wait."""

    class _Slow:
        def get(self, *args, **kwargs):
            time.sleep(0.5)
            return _Response({"items": []})

    started = time.monotonic()

    with pytest.raises(requests.Timeout):
        lookup_module._get_with_retry(_Slow(), "https://example.test", deadline=time.monotonic() + 0.05)

    assert time.monotonic() - started < 0.4


def test_an_answer_whose_headers_outlast_the_deadline_is_not_read(monkeypatch):
    """The deadline counts the connect and the headers, not only the body."""
    closed = []
    now = [1000.0]

    class _Late:
        status_code = 200

        def iter_content(self, chunk_size: int = 1):
            yield b"{}"

        def close(self) -> None:
            closed.append(True)

    class _LateSession:
        def get(self, *args, **kwargs):
            now[0] = 1000.6
            return _Late()

    monkeypatch.setattr(lookup_module.time, "monotonic", lambda: now[0])

    with pytest.raises(requests.Timeout):
        lookup_module._get_with_retry(_LateSession(), "https://example.test", deadline=1000.5)

    assert closed == [True]


def test_a_refused_answer_gives_its_connection_back(monkeypatch):
    """A streamed refusal is closed before its status is raised."""
    closed = []

    class _Refused:
        status_code = 429

        def close(self) -> None:
            closed.append(True)

    class _Refusing:
        def get(self, *args, **kwargs):
            return _Refused()

    monkeypatch.setattr(lookup_module.time, "monotonic", lambda: 1000.0)

    with pytest.raises(requests.HTTPError):
        lookup_module._get_with_retry(_Refusing(), "https://example.test", deadline=1005.0)

    assert closed == [True]


def test_the_budget_holds_a_full_request_for_each_provider_and_the_fallback():
    """The numbers the allocation is built from, so a change to one is seen."""
    assert lookup_module.SEARCH_BUDGET_SECONDS >= 2 * lookup_module.PROVIDER_TIMEOUT_SECONDS + 8.0


def test_a_slow_title_search_keeps_time_for_the_author_search(monkeypatch):
    """A provider gets its own timeout, and the last one still gets time."""
    now = [1000.0]
    windows: dict = {}
    monkeypatch.setattr(lookup_module.time, "monotonic", lambda: now[0])

    def provider(name: str, spend: float):
        def answer(*args, **kwargs):
            windows[name] = kwargs["deadline"] - now[0]
            now[0] += spend
            return []

        return answer

    own = lookup_module.PROVIDER_TIMEOUT_SECONDS
    monkeypatch.setattr(lookup_module, "_open_library_title_search", provider("open_library", own))
    monkeypatch.setattr(lookup_module, "_google_books_title_search", provider("google", own))
    monkeypatch.setattr(lookup_module, "lookup_books_by_author", provider("author", 0))

    lookup_module.search_books("Ursula K. Le Guin")

    # A provider that answers inside its own request timeout is not cut below it,
    # and the author fallback still has time for a bibliography.
    assert windows["open_library"] >= own - 0.01
    assert windows["google"] >= own - 0.01
    assert windows["author"] >= 8.0


def test_a_quick_title_search_leaves_the_rest_of_the_budget_to_the_author_search(monkeypatch):
    """The share is of the time still left, not a fixed slice of the total."""
    now = [1000.0]
    windows: dict = {}
    monkeypatch.setattr(lookup_module.time, "monotonic", lambda: now[0])

    def provider(name: str, spend: float):
        def answer(*args, **kwargs):
            windows[name] = kwargs["deadline"] - now[0]
            now[0] += spend
            return []

        return answer

    monkeypatch.setattr(lookup_module, "_open_library_title_search", provider("open_library", 1.0))
    monkeypatch.setattr(lookup_module, "_google_books_title_search", provider("google", 1.0))
    monkeypatch.setattr(lookup_module, "lookup_books_by_author", provider("author", 0))

    lookup_module.search_books("Ursula K. Le Guin")

    assert windows["author"] > lookup_module.SEARCH_BUDGET_SECONDS - 3


def test_a_rate_limit_is_not_retried(monkeypatch):
    """A quota refusal will refuse again within the same search."""
    session = _Session(_Response({"error": "rate limited"}, status=429))
    pauses: list = []
    monkeypatch.setattr(lookup_module, "_get_session", lambda: session)
    monkeypatch.setattr(lookup_module.time, "sleep", pauses.append)

    with pytest.raises(requests.HTTPError):
        lookup_module._open_library_title_search("Dune", None, strict=True)

    assert pauses == []


class _RecordingSession:
    """A provider that answers with nothing and keeps what it was asked."""

    def __init__(self) -> None:
        self.requests: list = []

    def get(self, url, params=None, **kwargs):
        self.requests.append(params or {})
        return _Response({"items": []})


def test_google_books_sends_the_configured_api_key(monkeypatch):
    """A configured key gives the search its own quota."""
    session = _RecordingSession()
    monkeypatch.setenv("GOOGLE_BOOKS_API_KEY", "test-key")
    monkeypatch.setattr(lookup_module, "_get_session", lambda: session)

    lookup_module._google_books_title_search("Dune", None)

    assert session.requests[-1]["key"] == "test-key"


def test_google_books_works_without_an_api_key(monkeypatch):
    """The key is optional: an unconfigured deployment still searches."""
    session = _RecordingSession()
    monkeypatch.delenv("GOOGLE_BOOKS_API_KEY", raising=False)
    monkeypatch.setattr(lookup_module, "_get_session", lambda: session)

    assert lookup_module._google_books_title_search("Dune", None) == []
    assert "key" not in session.requests[-1]


def test_an_http_error_carries_only_the_status(monkeypatch):
    """requests' own message repeats the keyed URL, so only the status is raised.

    The response below raises the way requests does, with the URL in the message.
    An error that says just "HTTP 429" proves the retry helper built it from the
    status instead of calling ``raise_for_status``.
    """

    class _KeyedResponse(_Response):
        url = "https://www.googleapis.com/books/v1/volumes?q=Dune&key=test-key"

        def raise_for_status(self) -> None:
            raise requests.HTTPError(f"429 Client Error for url: {self.url}")

    session = _Session(_KeyedResponse({"error": "rate limited"}, status=429))

    with pytest.raises(requests.HTTPError) as error:
        lookup_module._get_with_retry(session, "https://example.test")

    assert str(error.value) == "HTTP 429"


def test_a_google_books_failure_does_not_log_the_api_key(monkeypatch, caplog):
    """A connection error repeats the URL too, so the log gets it redacted."""

    class _FailingSession:
        def get(self, *args, **kwargs):
            raise requests.ConnectionError("https://www.googleapis.com/books/v1/volumes?q=Dune&key=test-key")

    monkeypatch.setenv("GOOGLE_BOOKS_API_KEY", "test-key")
    monkeypatch.setattr(lookup_module, "_get_session", lambda: _FailingSession())
    monkeypatch.setattr(lookup_module.time, "sleep", lambda seconds: None)

    with caplog.at_level("DEBUG", logger="book_lamp"):
        assert lookup_module._google_books_title_search("Dune", None) == []

    assert "test-key" not in caplog.text
    assert "[redacted]" in caplog.text

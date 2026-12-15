import html
import json
import logging
import os
import re
import threading
import time
from typing import Any, Callable, Collection, Dict, List, Optional, TypeVar, Union, cast

import requests

from book_lamp.services.cover_placeholders import CoverFingerprints
from book_lamp.utils.authors import display
from book_lamp.utils.books import (
    is_dewey_category,
    isbn10_to_isbn13,
    isbn13_to_isbn10,
    merge_subjects,
    normalise_provider_title,
    normalise_subjects,
    normalise_title_pair,
    normalize_isbn,
    parse_publication_year,
    subjects_for_book,
)

logger = logging.getLogger("book_lamp")

OPEN_LIBRARY_API = "https://openlibrary.org/api/books"
OPEN_LIBRARY_SEARCH_API = "https://openlibrary.org/search.json"
GOOGLE_BOOKS_API = "https://www.googleapis.com/books/v1/volumes"
ITUNES_API = "https://itunes.apple.com/search"

# How many editions a title-and-author search hands back. A reader who knows
# only the title and author is choosing between editions, not browsing a shelf.
TITLE_SEARCH_LIMIT = 5

# A provider answering 5xx is having a bad moment, not refusing the question:
# Open Library serves 503 while it reshuffles its index. Two more attempts, with
# a short pause between them, turn most of those into an answer.
RETRYABLE_STATUSES = frozenset({500, 502, 503, 504})
SEARCH_ATTEMPTS = 3
SEARCH_BACKOFF_SECONDS = 0.5
# A search runs inside one web request, and Gunicorn's default worker timeout
# is 30 seconds. Retries must fit inside that time rather than extend it. The
# budget holds a full request for each title provider and still leaves the
# author lookup, which is the fallback, enough time for a bibliography.
SEARCH_BUDGET_SECONDS = 28.0
# A retry is only worth starting when the request can still get a useful answer
# back before the deadline.
MIN_RETRY_WINDOW_SECONDS = 1.0
# How long one provider request may take on its own. A provider that answers
# inside this is answering, so it is given this much whenever the budget can
# still hold the lookups after it.
PROVIDER_TIMEOUT_SECONDS = 10.0
# A connect that takes longer than this is a provider that is not there, so a
# worker is never left holding a socket for the whole budget.
CONNECT_TIMEOUT_SECONDS = 5.0


class BookSearchUnavailable(Exception):
    """No provider could answer a search.

    "Nothing matched" and "the search could not run" are different answers to a
    reader, so the search raises this rather than returning an empty list.
    """


# Shared session for connection pooling and consistent headers.
_session: Optional[requests.Session] = None


def _get_session() -> requests.Session:
    """Get or create a shared requests session with a proper User-Agent.

    Open Library triples its rate limit (100 → 300 req/5 min) when a
    User-Agent header is provided. A session also reuses TCP connections
    for better performance when making many sequential requests.
    """
    global _session
    if _session is None:
        _session = requests.Session()
        _session.headers.update(
            {
                "User-Agent": "BookLamp/1.0 (personal reading tracker; https://github.com/book-lamp)",
            }
        )
    return _session


def _google_books_key() -> str:
    """The configured Google Books key, or an empty string when none is set."""
    return (os.environ.get("GOOGLE_BOOKS_API_KEY") or "").strip()


def _google_books_params(**params: str) -> Dict[str, str]:
    """Google Books' query parameters, carrying the API key when one is set.

    The key is optional. Without one, Google answers from the caller's shared
    anonymous quota, which a handful of readers can exhaust in a day; with one,
    the search has its own. A deployment that never configured a key must keep
    searching, so a missing key is no error.
    """
    key = _google_books_key()
    if key:
        params["key"] = key
    return params


def _redact_api_key(message: str) -> str:
    """Hide a configured Google Books key in text that is about to be logged.

    ``requests`` puts the full request URL in some of its exception messages,
    and Google Books' URL carries the key as a query parameter. Debug logs must
    not keep it.
    """
    key = _google_books_key()
    if key:
        return message.replace(key, "[redacted]")
    return message


class _Answer:
    """A provider's answer, with its body read inside the search budget.

    ``requests.Response`` keeps the body in private attributes, and setting
    those would tie this code to one requests version. The bytes read are kept
    here instead, and parsed when the caller asks for them.
    """

    def __init__(self, status_code: int, body: bytes) -> None:
        self.status_code = status_code
        self._body = body

    def json(self) -> Any:
        return json.loads(self._body)


def _provider_deadline(deadline: float, index: int, count: int, timeout: float) -> float:
    """The deadline for one provider: its own timeout, or a fair share of what is left.

    A provider that answers inside its own request timeout is answering, so it
    gets that much whenever the budget can still hold the lookups after it. What
    is left over is shared, so a slow provider cannot starve the ones that
    follow.
    """
    now = time.monotonic()
    left = max(0.0, deadline - now)
    reserve = MIN_RETRY_WINDOW_SECONDS * (count - index - 1)
    share = left / (count - index)
    return now + max(0.0, min(left - reserve, max(share, timeout)))


_AnswerT = TypeVar("_AnswerT")


def _before_deadline(call: Callable[[], _AnswerT], deadline: Optional[float]) -> _AnswerT:
    """Run one provider call, and stop waiting when the deadline passes.

    ``requests`` times the connect and each read separately, so its own timeout
    cannot bound a whole call: a provider can spend the budget on a connect and
    then spend it again on the body. The call runs in a worker thread and the
    caller waits only until the deadline, which is the elapsed time the worker
    allows. A worker still running is left to end on its own socket timeout, so
    it lives at most the time it was given, and the answer it then returns is
    closed rather than left holding its connection.
    """
    if deadline is None:
        return call()
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise requests.Timeout("book search budget exhausted")

    outcome: Dict[str, Any] = {}
    abandoned = threading.Event()

    def run() -> None:
        try:
            answer = call()
        except BaseException as error:  # handed back to the caller that waits
            outcome["error"] = error
            return
        if abandoned.is_set() and isinstance(answer, requests.Response):
            # The caller stopped waiting, so the answer is nobody's: give its
            # connection back rather than leave it to the garbage collector.
            answer.close()
            return
        outcome["answer"] = answer

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(remaining)
    if worker.is_alive():
        abandoned.set()
        # The worker may have finished between the check and the flag, so an
        # answer it already stored is closed here instead.
        worker.join(0)
        answer = outcome.get("answer")
        if isinstance(answer, requests.Response):
            answer.close()
        raise requests.Timeout("book search budget exhausted")
    if "error" in outcome:
        raise outcome["error"]
    return cast(_AnswerT, outcome["answer"])


def _read_answer_before_deadline(response: requests.Response, deadline: float) -> _Answer:
    """Read a streamed answer, and give up when the search deadline passes.

    ``timeout`` bounds how long one read may wait, not the whole body: a
    provider that sends a byte just often enough never times out, and the
    request then runs on past the time the worker waiting for it allows.
    Counting the deadline on every chunk is what keeps a slow answer inside
    the budget. The deadline is checked before the body too: a connection and
    its headers can spend the whole budget on their own, and reading the body
    after that would run past the time the worker allows.
    """
    if time.monotonic() > deadline:
        response.close()
        raise requests.Timeout("book search budget exhausted")
    chunks: List[bytes] = []
    for chunk in response.iter_content(chunk_size=8192):
        if time.monotonic() > deadline:
            response.close()
            raise requests.Timeout("book search budget exhausted")
        chunks.append(chunk)
    return _Answer(response.status_code, b"".join(chunks))


def _get_with_retry(
    session: requests.Session,
    url: str,
    *,
    params: Optional[Dict[str, str]] = None,
    timeout: float = 10,
    deadline: Optional[float] = None,
) -> Union[requests.Response, _Answer]:
    """GET a provider URL, retrying the failures that might pass next time.

    A 5xx or a connection that dropped is transient, so the request is tried
    again after a short, growing pause. A 4xx — a 429 quota refusal included —
    is the provider's answer, and asking again within the same search only
    spends the pause and reaches the same refusal, so it is raised at once.

    ``deadline`` is the ``time.monotonic()`` value by which the whole search
    must be answered. A request is only retried when the pause and another
    attempt still fit before it, and each attempt is cut down to the time left,
    so a hung provider cannot spend the budget of the providers after it.
    """
    error: Exception = requests.Timeout("book search budget exhausted")
    attempt = 0
    while True:
        remaining = None if deadline is None else deadline - time.monotonic()
        if remaining is not None and remaining <= 0:
            raise error
        # An attempt gets all the time that is left, so a provider that answers
        # inside its budget is not cut off. The deadline is enforced around the
        # whole call, connect and body alike, so a slow attempt cannot run past
        # it either.
        attempt_timeout = timeout if remaining is None else min(timeout, remaining)
        connect_timeout = attempt_timeout if remaining is None else min(CONNECT_TIMEOUT_SECONDS, attempt_timeout)
        streamed = deadline is not None
        try:
            response = _before_deadline(
                lambda: session.get(url, params=params, timeout=(connect_timeout, attempt_timeout), stream=streamed),
                deadline,
            )
        except requests.RequestException as e:
            error = e
        else:
            if response.status_code not in RETRYABLE_STATUSES:
                if response.status_code >= 400:
                    # requests' own error repeats the full URL, which carries a
                    # configured Google Books key; the status is enough.
                    if streamed:
                        # A streamed answer that is not read holds its
                        # connection until the garbage collector gets it.
                        response.close()
                    raise requests.HTTPError(f"HTTP {response.status_code}")
                if deadline is None:
                    return response
                try:
                    return _before_deadline(lambda: _read_answer_before_deadline(response, deadline), deadline)
                except requests.Timeout:
                    # The body was still arriving at the deadline, so the
                    # connection it holds is given back here.
                    response.close()
                    raise
            error = requests.HTTPError(f"HTTP {response.status_code}")
            response.close()

        attempt += 1
        if attempt >= SEARCH_ATTEMPTS:
            raise error
        pause = SEARCH_BACKOFF_SECONDS * (2 ** (attempt - 1))
        if deadline is not None and time.monotonic() + pause + MIN_RETRY_WINDOW_SECONDS > deadline:
            raise error
        time.sleep(pause)


def _clean_title_for_search(title: str) -> str:
    """Clean a book title for better search results.

    Removes subtitles, series info in brackets, and common fluff that can
    trip up API search algorithms.
    """
    if not title:
        return ""

    # 1. Strip HTML entities just in case
    clean = html.unescape(title)

    # 2. Remove anything in brackets or parentheses (often series/edition info)
    clean = re.sub(r"[\(\[\{].*?[\)\]\}]", "", clean)

    # 3. Take the main title before a colon or dash if it's substantial
    for separator in [":", " - "]:
        if separator in clean:
            parts = clean.split(separator)
            # If the part before the separator is long enough to be a title
            if len(parts[0].strip()) > 3:
                clean = parts[0]
                break

    # 4. Final trim and remove trailing punctuation
    return clean.strip().rstrip(".,;:-")


def _upgrade_google_books_image(url: Optional[str]) -> Optional[str]:
    """Upgrade Google Books thumbnail URL to higher resolution and HTTPS."""
    if not url:
        return None

    # Use HTTPS
    url = url.replace("http://", "https://")

    # Remove edge curl and set zoom to a higher value if present
    # zoom=1 is often tiny; zoom=0 or omitting it often gives a larger image
    url = url.replace("&edge=curl", "")
    if "zoom=1" in url:
        url = url.replace("zoom=1", "zoom=0")

    return url


# Open Library's ``subjects`` lists every tag its catalogue files an edition
# under, which includes access and availability markers and the NYT list a Book
# appeared on. None of them say what the Book is about, so none of them become
# subjects.
_OPEN_LIBRARY_TAG_NOISE = frozenset({"accessible book", "protected daisy", "in library", "lending library"})


def _is_open_library_tag_noise(name: str) -> bool:
    """Whether a ``subjects`` entry is a catalogue marker rather than a subject."""
    folded = name.casefold()
    return folded in _OPEN_LIBRARY_TAG_NOISE or folded.startswith("nyt:")


def _parse_open_library_data(data: Dict[str, Any]) -> Dict[str, Any]:
    """Helper to parse a single book's data from Open Library."""
    title = data.get("title")
    authors = data.get("authors") or []
    names: List[str] = []
    if authors and isinstance(authors, list):
        names = [html.unescape(a["name"]) for a in authors if a and a.get("name")]

    publish_date = data.get("publish_date")
    publisher_list = data.get("publishers") or []
    publisher_name = None
    if publisher_list and isinstance(publisher_list, list):
        first_pub = publisher_list[0] or {}
        publisher_name = first_pub.get("name")

    description = data.get("notes")
    raw_subjects = data.get("subjects") or []
    subject_names: List[str] = []
    if isinstance(raw_subjects, list):
        for subject in raw_subjects:
            name: Any = subject
            if isinstance(subject, dict):
                name = subject.get("name")
                # A name that is itself a mapping is still one name.
                if isinstance(name, dict):
                    name = name.get("name")
            if isinstance(name, str) and name.strip():
                cleaned = name.strip()
                if not _is_open_library_tag_noise(cleaned):
                    subject_names.append(cleaned)

    # The provider publishes a list and the list is what travels; the legacy
    # triple carries the first entry for surfaces that predate it.
    subjects = normalise_subjects(subject_names)
    bisac = subjects[0]["category"] if subjects else None
    main_cat = subjects[0]["main"] if subjects else None
    sub_cat = subjects[0]["sub"] if subjects else None

    # Edition info
    page_count = data.get("number_of_pages")
    physical_format = data.get("physical_format")
    edition_name = data.get("edition_name")

    languages = data.get("languages") or []
    language = None
    if languages and isinstance(languages, list):
        language = languages[0].get("name")

    thumbnail_url = None
    cover_url = None
    cover = data.get("cover") or {}
    if isinstance(cover, dict):
        thumbnail_url = cover.get("medium") or cover.get("small")
        cover_url = cover.get("large") or cover.get("medium")

    return {
        "title": normalise_provider_title(title),
        "subtitle": normalise_provider_title(data.get("subtitle")),
        # The provider gives a list, so the list is what travels; the display
        # string is derived from it for anything that still reads one.
        "authors": names,
        "author": display(names),
        "publish_date": publish_date,
        "thumbnail_url": thumbnail_url,
        "cover_url": cover_url,
        "publisher": (html.unescape(publisher_name) if publisher_name else publisher_name),
        "description": html.unescape(description) if description else description,
        "bisac_category": bisac,
        "bisac_main_category": main_cat,
        "bisac_sub_category": sub_cat,
        "subjects": subjects,
        "page_count": page_count,
        "language": language,
        "physical_format": physical_format,
        "edition": edition_name,
    }


def _lookup_open_library(isbn13: str) -> Optional[Dict[str, Optional[Any]]]:
    """Helper to lookup book details via Open Library."""
    session = _get_session()
    params: Dict[str, str] = {
        "bibkeys": f"ISBN:{isbn13}",
        "format": "json",
        "jscmd": "data",
    }
    try:
        response = session.get(OPEN_LIBRARY_API, params=params, timeout=10)
        response.raise_for_status()
        payload = response.json()
    except Exception as e:
        logger.debug(f"Open Library lookup failed for {isbn13}: {e}")
        return None

    key = f"ISBN:{isbn13}"
    if key not in payload:
        logger.debug(f"Open Library has no data for {isbn13}")
        return None

    result = _parse_open_library_data(payload[key])
    logger.debug(f"Open Library returned data for {isbn13}: has_cover={bool(result.get('thumbnail_url'))}")
    return result


def _lookup_open_library_physical_format(isbn13: str) -> Optional[str]:
    """The binding Open Library records for this ISBN's edition, if any.

    The ``jscmd=data`` response carries covers and subjects but not the
    edition's ``physical_format``; ``jscmd=details`` nests the edition document,
    which does. A missing edition is no answer rather than an error.
    """
    session = _get_session()
    params: Dict[str, str] = {
        "bibkeys": f"ISBN:{isbn13}",
        "format": "json",
        "jscmd": "details",
    }
    try:
        response = session.get(OPEN_LIBRARY_API, params=params, timeout=10)
        response.raise_for_status()
        payload = response.json()
    except Exception as e:
        logger.debug(f"Open Library edition lookup failed for {isbn13}: {e}")
        return None

    entry = payload.get(f"ISBN:{isbn13}") or {}
    details = entry.get("details") or {}
    value = details.get("physical_format")
    return str(value).strip() if isinstance(value, str) and value.strip() else None


def _lookup_open_library_cover_direct(isbn13: str) -> Optional[str]:
    """Helper to check Open Library covers API directly."""
    session = _get_session()
    url = f"https://covers.openlibrary.org/b/isbn/{isbn13}-M.jpg?default=false"
    try:
        response = session.head(url, timeout=5, allow_redirects=True)
        if response.status_code == 200 and "image" in response.headers.get("Content-Type", "").lower():
            return url
    except Exception:
        pass
    return None


def _lookup_open_library_search(title: str, author: Optional[str] = None) -> Optional[Dict[str, Optional[Any]]]:
    """Search Open Library by title and author to find a cover from a related edition."""
    session = _get_session()
    clean_title = _clean_title_for_search(title)

    # Try structured search first
    params: Dict[str, str] = {
        "title": clean_title,
        "limit": "10",
        "fields": "key,title,author_name,cover_i,first_publish_year,publisher",
    }
    if author:
        params["author"] = author

    try:
        response = session.get(OPEN_LIBRARY_SEARCH_API, params=params, timeout=10)
        data = response.json()
        docs = data.get("docs") or []

        # Fallback to general query if no structured results
        if not docs:
            q = f"{clean_title} {author}" if author else clean_title
            params = {
                "q": q,
                "limit": "10",
                "fields": "key,title,subtitle,author_name,cover_i,first_publish_year,publisher",
            }
            response = session.get(OPEN_LIBRARY_SEARCH_API, params=params, timeout=10)
            docs = response.json().get("docs") or []

        for doc in docs:
            cover_id = doc.get("cover_i")
            if cover_id:
                authors = doc.get("author_name") or []
                publishers = doc.get("publisher") or []
                return {
                    "title": normalise_provider_title(doc.get("title")),
                    "subtitle": normalise_provider_title(doc.get("subtitle")),
                    "authors": list(authors),
                    "author": display(authors) if authors else None,
                    "thumbnail_url": f"https://covers.openlibrary.org/b/id/{cover_id}-M.jpg",
                    "cover_url": f"https://covers.openlibrary.org/b/id/{cover_id}-L.jpg",
                    "publish_date": (str(doc.get("first_publish_year")) if doc.get("first_publish_year") else None),
                    "publisher": publishers[0] if publishers else None,
                }
    except Exception as e:
        logger.debug(f"Open Library search failed: {e}")
    return None


def lookup_books_batch(isbn13_list: List[str], force_refresh: bool = False) -> Dict[str, Optional[Dict[str, Any]]]:
    """Lookup metadata for multiple books via cache or Open Library in batches.

    Args:
        isbn13_list: List of ISBN-13 strings.
        force_refresh: If True, bypass the cache and fetch fresh data from the API.

    Returns:
        Dict mapping ISBN13 -> metadata dict (or None if not found).
    """
    session = _get_session()
    results: Dict[str, Optional[Dict[str, Any]]] = {}
    if not isbn13_list:
        return results

    # Deduplicate and normalize
    unique_isbns = list(set(normalize_isbn(isbn) for isbn in isbn13_list))
    remaining_isbns = unique_isbns
    logger.debug(f"Batch lookup for {len(unique_isbns)} unique ISBNs")

    # 2. Process remaining in chunks of 50
    chunk_size = 50
    for i in range(0, len(remaining_isbns), chunk_size):
        chunk = remaining_isbns[i : i + chunk_size]
        bibkeys = ",".join([f"ISBN:{isbn}" for isbn in chunk])

        params: Dict[str, str] = {
            "bibkeys": bibkeys,
            "format": "json",
            "jscmd": "data",
        }

        try:
            logger.debug(f"Making Open Library API request for {len(chunk)} ISBNs")
            response = session.get(OPEN_LIBRARY_API, params=params, timeout=20)
            if response.status_code != 200:
                logger.warning(f"Open Library API returned status {response.status_code}")
                continue

            payload = response.json()
            logger.debug(f"Open Library API returned {len(payload)} results")

            for isbn in chunk:
                key = f"ISBN:{isbn}"
                if key in payload:
                    data = _parse_open_library_data(payload[key])
                    results[isbn] = data

                else:
                    results[isbn] = None
                    logger.debug(f"  No data for ISBN {isbn}")

        except Exception as e:
            logger.warning(f"Batch lookup failed: {e}")
            for isbn in chunk:
                results[isbn] = None

    return results


def lookup_books_by_author(
    author_name: str,
    max_results: int = 50,
    strict: bool = False,
    deadline: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """Search Open Library for all books by a given author name.

    Returns deduplicated results with the latest edition per title, sorted
    by reverse publication year. Results are cached to avoid redundant API calls.

    Args:
        author_name: The author's full name (e.g. "Jane Austen").
        max_results: Maximum number of books to return (default 50).

    Returns:
        List of book dicts with keys: title, author, publication_year,
        thumbnail_url, isbn13, publisher, description.
    """
    session = _get_session()
    if deadline is None:
        # Called on its own by the author page, this still has to finish inside
        # one web request; a retry may not outlive the worker waiting for it.
        deadline = time.monotonic() + SEARCH_BUDGET_SECONDS

    params: Dict[str, str] = {
        "author": author_name,
        "limit": str(min(max_results, 100)),
        "fields": ("key,title,subtitle,author_name,cover_i,first_publish_year," "isbn,publisher,subject,language"),
    }

    books: List[Dict[str, Any]] = []
    try:
        response = _get_with_retry(session, OPEN_LIBRARY_SEARCH_API, params=params, timeout=15, deadline=deadline)
        docs = response.json().get("docs") or []

        # Deduplicate by normalised title, keeping the entry with the latest year.
        # Each doc may have many ISBNs; we prefer an ISBN-13 (13 digits).
        seen_titles: Dict[str, Dict[str, Any]] = {}

        for doc in docs:
            raw_title = normalise_provider_title(doc.get("title"))
            if not raw_title:
                continue
            raw_subtitle = normalise_provider_title(doc.get("subtitle"))

            # Dedupe on the title the reader would see, so two records that
            # differ only in case are one entry, and two subtitles of one main
            # title are two works.
            norm_title = f"{raw_title}\u0000{raw_subtitle or ''}".lower()

            year_val = doc.get("first_publish_year")
            try:
                year = int(year_val) if year_val else 0
            except (ValueError, TypeError):
                year = 0

            # Choose a preferred ISBN-13
            isbn13 = None
            for isbn_candidate in doc.get("isbn") or []:
                clean = isbn_candidate.replace("-", "").replace(" ", "")
                if len(clean) == 13 and clean.isdigit():
                    isbn13 = clean
                    break

            cover_id = doc.get("cover_i")
            thumbnail_url = f"https://covers.openlibrary.org/b/id/{cover_id}-M.jpg" if cover_id else None

            doc_authors = doc.get("author_name") or []
            author_str = ", ".join(doc_authors) if doc_authors else author_name

            publishers = doc.get("publisher") or []
            publisher = publishers[0] if publishers else None

            entry: Dict[str, Any] = {
                "title": raw_title,
                "subtitle": raw_subtitle,
                "author": author_str,
                # The display string joins names with a comma, which storage reads
                # back as one "Last, First" person; the list is what keeps them
                # apart when the result is added to the reader's books.
                "authors": doc_authors if doc_authors else [author_name],
                "publication_year": year if year else None,
                "thumbnail_url": thumbnail_url,
                "isbn13": isbn13,
                "publisher": publisher,
                "description": None,  # Not available from search endpoint
            }

            # Keep entry with the latest year for a given title
            existing = seen_titles.get(norm_title)
            if existing is None or year > (existing.get("publication_year") or 0):
                seen_titles[norm_title] = entry

        # Sort by year (ascending, with 0/None at the end) and then title
        def sort_key(b):
            year = b.get("publication_year")
            # For ascending sort, we want missing years (0) to go to the end.
            # We can use a large number for missing years if we want them at the end,
            # but usually they go to the beginning in a simple sort.
            # Let's stick to standard behavior: 0 comes first.
            return (year or 0, b.get("title", "").lower())

        books = sorted(seen_titles.values(), key=sort_key)

    except Exception as e:
        logger.debug(f"Author books lookup failed for '{author_name}': {e}")
        if strict:
            raise

    return books


def _isbn13_from_candidates(candidates: Optional[List[Any]]) -> Optional[str]:
    """The ISBN a provider's identifier list names, in ISBN-13 form.

    A provider often lists both the ISBN-10 and the ISBN-13 of the same edition,
    so the 13-digit form is taken first. A 10-digit-only result is upgraded
    rather than skipped: the ISBN is what a Book is keyed on, and one form of it
    is worth as much as the other.
    """
    cleaned = [normalize_isbn(str(candidate)) for candidate in candidates or [] if candidate]
    for isbn in cleaned:
        if len(isbn) == 13 and isbn.isdigit():
            return isbn
    for isbn in cleaned:
        if len(isbn) == 10:
            upgraded = isbn10_to_isbn13(isbn)
            if upgraded:
                return upgraded
    return None


# A leading article is the article a title can carry or drop without naming a
# different work: "A History of England" and "History of England" are one book.
_LEADING_ARTICLE = re.compile(r"^(?:a|an|the)\s+", re.IGNORECASE)


def _title_key(title: str) -> str:
    """Fold a title to the words two editions of one work agree on.

    Case, punctuation and HTML entities are noise in a comparison: a provider
    writes "History of England in 100 Places" where the reader typed "A history
    of England in 100 places", and both name the same work.
    """
    clean = html.unescape(str(title or "")).casefold()
    # An apostrophe inside a word is not a word break: "Ender's Game" and
    # "Enders Game" name the same two words, so folding the first to
    # "ender s game" would set apart the answer the reader asked for.
    clean = re.sub(r"(?<=\w)['’‘`](?=\w)", "", clean)
    clean = re.sub(r"[^\w]+", " ", clean)
    return re.sub(r"\s+", " ", clean).strip()


def _without_leading_article(key: str) -> str:
    return _LEADING_ARTICLE.sub("", key).strip()


def _same_title_family(left: str, right: str) -> bool:
    """Whether two folded titles are the same work's title, one embellished.

    An edition may append a subtitle without punctuation ("… in 100 Places From
    Stonehenge To The Gherkin"), and a reader may type the subtitle the edition
    leaves off. Either way the shorter title is a prefix of the longer, so one
    starting with the other and a word boundary is the same family.
    """
    if not left or not right:
        return False
    return left == right or left.startswith(right + " ") or right.startswith(left + " ")


def _contains_whole_phrase(longer: str, shorter: str) -> bool:
    """Whether `shorter` sits inside `longer` as whole words, not inside one.

    A reader who types "Hail Mary" is asking for "Project Hail Mary": the query
    is the part of the title they remember, and it need not be the part the
    title starts with.
    """
    if not shorter or not longer:
        return False
    return f" {shorter} " in f" {longer} "


# Words a title carries as glue rather than meaning. Requiring them in a match
# would drop an edition that writes "History of England, 100 Places" without the
# "in", and they discriminate nothing on their own.
_TITLE_GLUE = frozenset({"a", "an", "the", "of", "in", "on", "and", "to", "from", "for", "at", "by"})


def _meaningful_words(key: str) -> set:
    return {word for word in key.split() if word not in _TITLE_GLUE}


def _shares_every_meaningful_word(asked_key: str, candidate_key: str) -> bool:
    """Whether every word that carries meaning in the query is in the title.

    A reader who types "Earthsea Wizard" means *A Wizard of Earthsea*: the words
    are there in another order, and a title holding all of them is still an
    answer. A title holding only some — *The History of Tom Jones* for "A history
    of England in 100 places" — is not, which is what keeps a loose search from
    padding its answer with near-misses.
    """
    wanted = _meaningful_words(asked_key)
    if not wanted:
        return False
    return wanted <= _meaningful_words(candidate_key)


def _title_match_rank(candidate: Dict[str, Any], title: str, author: str) -> tuple:
    """Order the candidates so the reader's own words come first.

    Providers rank by their own relevance, which knows nothing about the
    subtitle the reader typed, the leading article one edition drops, or the
    author they named. Five title ranks are what a reader can tell apart:

    0. the title they typed, word for word;
    1. the same title once case, punctuation and a leading article are folded,
       or the same title with a subtitle on either side;
    2. the title they typed, embedded in a longer one — "Hail Mary" in
       "Project Hail Mary";
    3. every word that carries meaning in the query, in any order —
       "Earthsea Wizard" for *A Wizard of Earthsea*;
    4. something else.

    Everything within a rank keeps the provider's order, because two exact
    matches are still told apart by the provider.
    """
    asked = _title_key(title)
    candidate_key = _title_key(str(candidate.get("title") or ""))
    asked_folded = _without_leading_article(asked)
    candidate_folded = _without_leading_article(candidate_key)

    if not asked:
        title_rank = 4
    elif candidate_key == asked:
        title_rank = 0
    elif _same_title_family(asked_folded, candidate_folded):
        title_rank = 1
    elif _contains_whole_phrase(candidate_folded, asked_folded) or _contains_whole_phrase(
        asked_folded, candidate_folded
    ):
        title_rank = 2
    elif _shares_every_meaningful_word(asked_folded, candidate_folded):
        title_rank = 3
    else:
        title_rank = 4

    names = " ".join(str(name) for name in candidate.get("authors") or []).lower()
    author_rank = 0 if not author or author.lower() in names else 1
    return (title_rank, author_rank)


def _open_library_title_search(
    title: str,
    author: Optional[str],
    strict: bool = False,
    deadline: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """Search Open Library for editions of a title, by title and author.

    Unlike the cover lookups, this keeps the candidates separate: a reader who
    does not have an ISBN is choosing an edition, and each answer needs its own.

    The free-text search answers over the whole record, so it finds the edition
    that drops a leading article or carries a subtitle — the editions a search of
    the title field alone ranks below, or misses. That ranking also spends slots
    on author and subject matches, so the page is asked for wider than a title
    field would need: the edition the reader means still has to be in it.
    """
    session = _get_session()
    fields = "title,subtitle,author_name,isbn,cover_i,first_publish_year,publisher"
    query = f"{title} {author}" if author else title

    try:
        response = _get_with_retry(
            session,
            OPEN_LIBRARY_SEARCH_API,
            params={"q": query, "limit": "20", "fields": fields},
            timeout=10,
            deadline=deadline,
        )
        docs: List[Dict[str, Any]] = response.json().get("docs") or []
    except Exception as e:
        logger.debug(f"Open Library title search failed for '{query}': {e}")
        if strict:
            raise
        return []

    results: List[Dict[str, Any]] = []
    seen: set = set()
    for doc in docs:
        isbn13 = _isbn13_from_candidates(doc.get("isbn"))
        if not isbn13 or isbn13 in seen:
            # A Book is keyed on its ISBN: an edition without one cannot be
            # added, so it is not one of the answers to this question. One
            # edition described twice is also one answer.
            continue
        seen.add(isbn13)
        names = [html.unescape(name) for name in doc.get("author_name") or [] if name]
        publishers = doc.get("publisher") or []
        cover_id = doc.get("cover_i")
        results.append(
            {
                "title": normalise_provider_title(doc.get("title") or ""),
                "subtitle": normalise_provider_title(doc.get("subtitle")),
                "authors": names,
                "author": display(names),
                "isbn13": isbn13,
                "publication_year": doc.get("first_publish_year"),
                "publisher": publishers[0] if publishers else None,
                "thumbnail_url": (f"https://covers.openlibrary.org/b/id/{cover_id}-M.jpg" if cover_id else None),
                "cover_url": (f"https://covers.openlibrary.org/b/id/{cover_id}-L.jpg" if cover_id else None),
            }
        )
    return results


def _google_books_title_search(
    title: str,
    author: Optional[str],
    strict: bool = False,
    deadline: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """Search Google Books for editions of a title, by title and author.

    Google indexes editions Open Library does not, and its identifiers are
    explicit, so it fills the gaps the other search leaves.
    """
    session = _get_session()
    query = f'intitle:"{title}"'
    if author:
        query += f' inauthor:"{author}"'

    try:
        response = _get_with_retry(
            session,
            GOOGLE_BOOKS_API,
            params=_google_books_params(q=query, maxResults="10"),
            timeout=10,
            deadline=deadline,
        )
        items = response.json().get("items") or []
    except Exception as e:
        logger.debug(f"Google Books title search failed for '{title}': {_redact_api_key(str(e))}")
        if strict:
            raise
        return []

    results: List[Dict[str, Any]] = []
    for item in items:
        identifiers = (item.get("volumeInfo") or {}).get("industryIdentifiers") or []
        isbn13 = _isbn13_from_candidates(
            [identifier.get("identifier") for identifier in identifiers if isinstance(identifier, dict)]
        )
        if not isbn13:
            continue
        parsed = _parse_google_books_item(item)
        parsed["isbn13"] = isbn13
        parsed["publication_year"] = parse_publication_year(parsed.get("publish_date"))
        results.append(parsed)
    return results


def search_books_by_title_author(
    title: str,
    author: str = "",
    limit: int = TITLE_SEARCH_LIMIT,
) -> List[Dict[str, Any]]:
    """Find candidate Books for a title and an author, each with its ISBN.

    A Book is identified by its ISBN, but a reader may know only what is printed
    on the cover. This is the bridge between the two: the title and author are
    read as a search, and the editions that answer it come back with the ISBN
    that lets any of them be added.
    """
    cleaned_title = _clean_title_for_search(title)
    cleaned_author = (author or "").strip()
    if not cleaned_title:
        return []

    deadline = time.monotonic() + SEARCH_BUDGET_SECONDS
    candidates: List[Dict[str, Any]] = []
    seen: set = set()
    finds = (_open_library_title_search, _google_books_title_search)
    for index, find in enumerate(finds):
        provider_deadline = _provider_deadline(deadline, index, len(finds), PROVIDER_TIMEOUT_SECONDS)
        for candidate in find(cleaned_title, cleaned_author or None, deadline=provider_deadline):
            isbn = candidate.get("isbn13")
            if not isbn or isbn in seen:
                # Two providers describing one edition is one answer, not two.
                continue
            seen.add(isbn)
            candidates.append(candidate)

    candidates.sort(key=lambda candidate: _title_match_rank(candidate, cleaned_title, cleaned_author))
    return candidates[:limit]


def search_books(query: str, limit: int = TITLE_SEARCH_LIMIT) -> List[Dict[str, Any]]:
    """Find candidate Books from a free-text title or author query.

    A reader who knows only what is printed on a cover gets a list to choose
    from, each candidate carrying the ISBN that lets it be added. The query is
    asked of the title searches and of the author search, and the answers are
    merged on ISBN so one edition described twice is one candidate.

    Raises :class:`BookSearchUnavailable` when no provider could answer the
    question, so the caller can tell "nothing matched" apart from "the search
    could not run".
    """
    cleaned = (query or "").strip()
    if not cleaned:
        return []

    candidates: List[Dict[str, Any]] = []
    seen: set = set()
    title_answered = False
    # ISBNs the author search vouched for. A query that names an author is
    # answered by that author's books, which need not repeat the query in their
    # titles — "Ursula K. Le Guin" is the title of nothing she wrote.
    by_author: set = set()

    deadline = time.monotonic() + SEARCH_BUDGET_SECONDS
    providers = (
        (
            lambda provider_deadline: _open_library_title_search(
                cleaned, None, strict=True, deadline=provider_deadline
            ),
            True,
        ),
        (
            lambda provider_deadline: _google_books_title_search(
                cleaned, None, strict=True, deadline=provider_deadline
            ),
            True,
        ),
        (lambda provider_deadline: lookup_books_by_author(cleaned, strict=True, deadline=provider_deadline), False),
    )

    for index, (lookup, matches_by_title) in enumerate(providers):
        provider_deadline = _provider_deadline(deadline, index, len(providers), PROVIDER_TIMEOUT_SECONDS)
        try:
            results = lookup(provider_deadline)
        except Exception as e:
            logger.debug(f"Book search provider failed for '{cleaned}': {_redact_api_key(str(e))}")
            continue

        # A provider that answered with nothing is still an answer: "no
        # matches" is only claimed when the question was actually asked.
        if matches_by_title:
            title_answered = True
        for candidate in results:
            isbn = candidate.get("isbn13")
            if not isbn:
                continue
            if not matches_by_title:
                by_author.add(isbn)
            if isbn in seen:
                continue
            seen.add(isbn)
            candidates.append(candidate)

    # A title asked of the author search matches no author, so that index
    # answers empty while the title searches are down. Reading it as "nothing
    # matched" would tell the reader a Book no provider carries. Without a
    # candidate of its own, the author answer is not an answer to this question.
    if not title_answered and not candidates:
        raise BookSearchUnavailable(f"No book search provider could answer '{cleaned}'")

    # A loose title search returns near-misses — *The History of Tom Jones* for a
    # history of England — and those are not answers to this question. They stay
    # only when the author search vouched for them: padding the answer out to the
    # limit with them is what a reader reads as a broken search. A title that
    # contains the query ("Project Hail Mary" for "Hail Mary"), or every word of
    # it in another order ("Earthsea Wizard"), is an answer, and ranks below the
    # titles that start with it.
    relevant = [
        candidate
        for candidate in candidates
        if candidate["isbn13"] in by_author or _title_match_rank(candidate, cleaned, "")[0] <= 3
    ]
    relevant.sort(key=lambda candidate: _title_match_rank(candidate, cleaned, ""))
    return relevant[:limit]


def _lookup_google_books(isbn13: str) -> Optional[Dict[str, Optional[Any]]]:
    """Lookup book details via Google Books API (ISBN)."""
    session = _get_session()
    params = _google_books_params(q=f"isbn:{isbn13}")
    try:
        response = session.get(GOOGLE_BOOKS_API, params=params, timeout=10)
        data = response.json()
        if "items" in data and data["items"]:
            return _parse_google_books_item(data["items"][0])
    except Exception as e:
        logger.debug(f"Google Books lookup failed for {isbn13}: {_redact_api_key(str(e))}")
    return None


def _lookup_google_books_search(title: str, author: Optional[str] = None) -> Optional[Dict[str, Optional[Any]]]:
    """Search Google Books by title and author for covers."""
    session = _get_session()
    clean_title = _clean_title_for_search(title)
    q = f'intitle:"{clean_title}"'
    if author:
        q += f' inauthor:"{author}"'

    params = _google_books_params(q=q, maxResults="5")
    try:
        response = session.get(GOOGLE_BOOKS_API, params=params, timeout=10)
        data = response.json()
        if "items" in data and data["items"]:
            # Prioritize result with a cover
            for item in data["items"]:
                if item.get("volumeInfo", {}).get("imageLinks"):
                    return _parse_google_books_item(item)
            return _parse_google_books_item(data["items"][0])
    except Exception as e:
        logger.debug(f"Google Books search failed: {_redact_api_key(str(e))}")
    return None


def _parse_google_books_item(item: Dict[str, Any]) -> Dict[str, Optional[Any]]:
    """Helper to parse a Google Books API volume item."""
    info = item.get("volumeInfo", {})
    image_links = info.get("imageLinks", {})
    thumbnail = _upgrade_google_books_image(image_links.get("thumbnail") or image_links.get("smallThumbnail"))

    # Google publishes a list of categories. Each entry is one subject; joining
    # them with a comma made the second look like a subcategory of the first.
    raw_categories = info.get("categories") or []
    if not isinstance(raw_categories, list):
        raw_categories = [raw_categories]
    subjects = normalise_subjects([str(category) for category in raw_categories if category])
    bisac = subjects[0]["category"] if subjects else None
    main_cat = subjects[0]["main"] if subjects else None
    sub_cat = subjects[0]["sub"] if subjects else None

    return {
        "title": normalise_provider_title(info.get("title", "")),
        "subtitle": normalise_provider_title(info.get("subtitle")),
        "authors": [html.unescape(name) for name in info.get("authors", [])],
        "author": display(info.get("authors", [])) if info.get("authors") else None,
        "publish_date": info.get("publishedDate"),
        "thumbnail_url": thumbnail,
        "cover_url": thumbnail,
        "publisher": info.get("publisher"),
        "description": info.get("description"),
        "page_count": info.get("pageCount"),
        "language": info.get("language"),
        # printType is Google's media type (BOOK, MAGAZINE), not a binding, so it
        # is not a physical format. With no binding from the provider the field
        # stays empty rather than being filled with "BOOK".
        "physical_format": None,
        "bisac_category": bisac,
        "bisac_main_category": main_cat,
        "bisac_sub_category": sub_cat,
        "subjects": subjects,
    }


def _lookup_itunes_search(title: str, author: Optional[str] = None) -> Optional[Dict[str, Optional[Any]]]:
    """Fallback search via iTunes Store for high-res eBook covers."""
    session = _get_session()
    clean_title = _clean_title_for_search(title)
    term = f"{clean_title} {author}" if author else clean_title
    params: Dict[str, str] = {"term": term, "media": "ebook", "limit": "5"}
    try:
        response = session.get(ITUNES_API, params=params, timeout=10)
        data = response.json()
        if data.get("results"):
            item = data["results"][0]
            base_url = item.get("artworkUrl100")
            if base_url:
                thumbnail = base_url.replace("100x100bb", "200x200bb")
                cover = base_url.replace("100x100bb", "600x600bb")
                return {
                    "title": normalise_provider_title(item.get("trackName")),
                    "author": item.get("artistName"),
                    "thumbnail_url": thumbnail,
                    "cover_url": cover,
                    # This search stands in for another edition's cover, so it
                    # describes no binding of the Book being looked up.
                    "physical_format": None,
                }
    except Exception:
        pass
    return None


def _lookup_itunes(isbn13: str) -> Optional[Dict[str, Optional[Any]]]:
    """Helper to lookup book details via iTunes Search API."""
    session = _get_session()
    url = "https://itunes.apple.com/search"
    params: Dict[str, str] = {"term": isbn13, "media": "ebook", "limit": "1"}
    try:
        response = session.get(url, params=params, timeout=10)
        response.raise_for_status()
        data = response.json()

        if "results" not in data or not data["results"]:
            return None

        item = data["results"][0]

        title = item.get("trackName")
        author_name = item.get("artistName")
        publish_date = item.get("releaseDate")
        if publish_date:
            publish_date = publish_date.split("T")[0]  # Extract date part
        description = item.get("description")

        # iTunes gives different sized artwork, "artworkUrl100" is usually available
        base_url = item.get("artworkUrl100") or item.get("artworkUrl60")
        thumbnail_url = base_url
        cover_url = None

        # Get high-res artwork if possible by replacing dimension in URL
        if base_url:
            thumbnail_url = base_url.replace("100x100bb", "200x200bb")
            cover_url = base_url.replace("100x100bb", "600x600bb")

        return {
            "title": normalise_provider_title(title),
            "author": html.unescape(author_name) if author_name else author_name,
            "publish_date": publish_date,
            "thumbnail_url": thumbnail_url,
            "cover_url": cover_url,
            "publisher": None,
            "description": html.unescape(description) if description else description,
            "bisac_category": None,
            "bisac_main_category": None,
            "bisac_sub_category": None,
            "subjects": [],
            "page_count": None,
            "language": None,
            "physical_format": "Ebook",
            "edition": None,
        }
    except Exception:
        return None


def _lookup_amazon_cover(isbn13: str) -> Optional[str]:
    """Helper to lookup cover via Amazon image system.

    Amazon often has covers even if others don't, accessible via ISBN-10 or candidate.
    Returns: URL string or None.
    """
    session = _get_session()

    isbn10 = isbn13_to_isbn10(isbn13)
    if not isbn10:
        logger.debug(f"Could not convert {isbn13} to ISBN-10, skipping Amazon lookup")
        return None

    # URL pattern for Amazon images
    url = f"https://images-na.ssl-images-amazon.com/images/P/{isbn10}.01.LZZZZZZZ.jpg"

    try:
        logger.debug(f"Checking Amazon for {isbn13} (ISBN-10: {isbn10}): {url}")
        # Use HEAD to avoid downloading the full image.
        # Amazon returns 200 for missing covers (tiny 1x1 placeholder),
        # so we check Content-Length.
        response = session.head(url, timeout=5, allow_redirects=True)
        if response.status_code == 200:
            content_length = int(response.headers.get("Content-Length", 0))
            # A real cover should be at least a few hundred bytes.
            if content_length > 1000:
                logger.debug(f"Found Amazon cover for {isbn13}: {content_length} bytes")
                return url
            elif content_length == 0:
                # Server didn't provide Content-Length; fall back to GET with stream
                get_resp = session.get(url, timeout=5, stream=True)
                # Read just enough to check size
                chunk = get_resp.raw.read(2000)
                get_resp.close()
                if len(chunk) > 1000:
                    logger.debug(f"Found Amazon cover for {isbn13}: confirmed via partial download")
                    return url
            logger.debug(f"No valid cover on Amazon for {isbn13}: size={content_length}")
        else:
            logger.debug(f"No valid cover on Amazon for {isbn13}: status={response.status_code}")
    except Exception as e:
        logger.debug(f"Amazon lookup failed for {isbn13}: {e}")

    return None


def _lookup_penguin_cover(
    isbn13: str,
    fingerprints: Optional[CoverFingerprints] = None,
) -> Optional[str]:
    """Helper to lookup cover via Penguin Random House image system.

    Works for most Penguin, Vintage, and Random House editions.

    The service answers 200 with the same "Cover Coming Soon" card for every
    edition it has no art for, so the bytes settle whether there is a cover. A
    placeholder is no answer at all: this returns None and the chain keeps
    looking at the next provider.
    """
    url = f"https://images.penguinrandomhouse.com/cover/{isbn13}"
    fingerprints = fingerprints or CoverFingerprints(session_factory=_get_session)

    known = fingerprints.verdict(url)
    if known is not None:
        # This run has already fingerprinted this URL, as a stored cover or as
        # another Book's answer: the download is not repeated.
        return None if known else url

    session = _get_session()
    try:
        logger.debug(f"Checking Penguin Random House for {isbn13}: {url}")
        # Need to allow redirects as it might redirect to a specific size
        response = session.get(url, timeout=5, allow_redirects=True)
        content_type = response.headers.get("Content-Type", "").lower()
        if response.status_code != 200 or "image" not in content_type:
            return None
        if len(response.content) <= 1000:
            # Too small to be a cover; the same guard the other lookups use.
            return None
        if fingerprints.is_placeholder_bytes(url, response.content):
            logger.debug(f"Penguin Random House served a placeholder for {isbn13}")
            return None
        return url
    except Exception as e:
        logger.debug(f"Penguin lookup failed for {isbn13}: {e}")

    return None


def _split_title_pair(book: Dict[str, Any]) -> None:
    """Read a title/subtitle pair as the separate parts a Book stores, in place.

    A provider may put the subtitle inside the title ("Piranesi: A Novel") or
    beside it ("Piranesi" with "A Novel"). Reading both the same way before a
    merge is what stops the two halves of one name being taken from different
    providers and stored twice.
    """
    if not book.get("title") and not book.get("subtitle"):
        return
    # The shared rule reads both halves the same way, including a subtitle a
    # provider repeated inside its own title.
    title, subtitle = normalise_title_pair(book.get("title"), book.get("subtitle"))
    if book.get("title"):
        book["title"] = title
    if subtitle and not book.get("subtitle"):
        book["subtitle"] = subtitle


def _merge_metadata(target: Dict[str, Any], source: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Merge non-empty metadata fields from source into target.

    The title and its subtitle are one name, so each pair is read as separate
    parts before merging: a combined title from one provider plus a separate
    subtitle from another would otherwise be stored as "Piranesi: A Novel: A
    Novel" in every export and the Reading Log.
    """
    if not source:
        return target
    _split_title_pair(target)
    source = dict(source)
    _split_title_pair(source)
    for k, v in source.items():
        # Subjects are a set, not one value: a second provider's list adds to
        # the first's rather than losing to it.
        if k == "subjects":
            merged = merge_subjects(target.get(k), v)
            if merged:
                target[k] = merged
            continue
        if v and not (isinstance(v, str) and not v.strip()):
            if not target.get(k):
                target[k] = v
    return target


def lookup_book_by_isbn13(
    isbn13: str,
    title: Optional[str] = None,
    author: Optional[str] = None,
    force_refresh: bool = False,
    fingerprints: Optional[CoverFingerprints] = None,
) -> Optional[Dict[str, Optional[Any]]]:
    """Deep lookup for book details with progressive fallbacks."""
    clean_isbn = normalize_isbn(isbn13)
    # The external metadata APIs index by ISBN-13, so a 10-digit ISBN (a valid
    # input for the Add Book form) must be upgraded first. Without this the
    # lookup returns partial or empty data for ISBN-10s.
    if len(clean_isbn) == 10:
        converted = isbn10_to_isbn13(clean_isbn)
        if converted:
            clean_isbn = converted
    best: Dict[str, Any] = {"isbn13": clean_isbn}

    if title:
        best["title"] = title
    if author:
        best["author"] = author

    # 1. ISBN-based API Lookups
    logger.debug("  Trying ISBN-based lookups...")
    best = _merge_metadata(best, _lookup_open_library(clean_isbn))
    best = _merge_metadata(best, _lookup_google_books(clean_isbn))

    if best.get("thumbnail_url"):
        return best

    # 2. Direct Cover Lookups
    logger.debug("  Trying direct cover lookups...")
    ol_direct = _lookup_open_library_cover_direct(clean_isbn)
    if ol_direct:
        best["thumbnail_url"] = ol_direct
        best["cover_url"] = ol_direct.replace("-M.jpg", "-L.jpg")
        return best

    prh_cover = _lookup_penguin_cover(clean_isbn, fingerprints)
    if prh_cover:
        best["thumbnail_url"] = prh_cover
        best["cover_url"] = prh_cover
        return best

    amazon_cover = _lookup_amazon_cover(clean_isbn)
    if amazon_cover:
        best["thumbnail_url"] = amazon_cover
        best["cover_url"] = amazon_cover
        return best

    # 3. Search Fallbacks (Crucial for missing covers on specific editions)
    search_title = best.get("title")
    search_author = best.get("author")

    if search_title and search_title != "Unknown":
        logger.debug(f"  Initiating search fallback for '{search_title}'")
        # Open Library search often finds related editions with covers
        ol_search = _lookup_open_library_search(search_title, search_author)
        best = _merge_metadata(best, ol_search)
        if best.get("thumbnail_url"):
            return best

        # Google Books search
        gb_search = _lookup_google_books_search(search_title, search_author)
        best = _merge_metadata(best, gb_search)
        if best.get("thumbnail_url"):
            return best

        # iTunes search
        it_search = _lookup_itunes_search(search_title, search_author)
        best = _merge_metadata(best, it_search)
        if best.get("thumbnail_url"):
            return best

    if len(best) > 1:  # More than just the ISBN
        return best

    logger.info(f"ISBN_LOOKUP_FAILED: No data found for ISBN {clean_isbn}")
    return None


def _empty_result() -> Dict[str, Optional[Any]]:
    """Create an empty metadata template."""
    return {
        "title": None,
        "subtitle": None,
        "author": None,
        "publish_date": None,
        "thumbnail_url": None,
        "cover_url": None,
        "publisher": None,
        "description": None,
        "bisac_category": None,
        "bisac_main_category": None,
        "bisac_sub_category": None,
        "subjects": [],
        "page_count": None,
        "language": None,
        "physical_format": None,
        "edition": None,
    }


def enhance_books_batch(
    books: List[Dict[str, Any]],
    max_workers: int = 5,
    force_refresh: bool = False,
    skip_fields: Collection[str] = (),
) -> int:
    """Enhance a list of books with missing metadata/covers in parallel.

    Updates the books list in-place. ``skip_fields`` names fields the provider
    must not write, such as a Book's stored name. Returns the number of books
    successfully updated without counting skipped fields.
    """
    from concurrent.futures import ThreadPoolExecutor, as_completed

    def is_empty(value):
        return value is None or (isinstance(value, str) and not value.strip())

    def needs_update(field, current_val):
        # If forcing refresh, we consider almost everything updateable
        if force_refresh:
            # For BISAC transition, we especially want to update if it's currently Dewey
            # OR if we just want the latest from API
            return True

        # Special case for BISAC transition: a stored Dewey code is worth
        # fetching over, so the lookup can replace it with a real category.
        if field == "bisac_category" and not is_empty(current_val):
            if is_dewey_category(current_val):
                return True
        return is_empty(current_val)

    candidates = []
    for b in books:
        if not b.get("isbn13"):
            logger.debug(f"Skipping book (no ISBN): {b.get('title', 'Unknown')}")
            continue

        # Consider a book a candidate if it has an ISBN and is missing cover/thumbnail
        # OR if it's missing any other key metadata
        # OR if we're forcing a refresh
        has_cover = b.get("cover_url") or b.get("thumbnail_url")

        missing_fields = [
            f
            for f in [
                "thumbnail_url",
                "title",
                "author",
                "publication_year",
                "publisher",
                "description",
                "bisac_category",
                "cover_url",
            ]
            if needs_update(f, b.get(f))
        ]

        if force_refresh or missing_fields or not has_cover:
            candidates.append(b)
            if force_refresh:
                logger.debug(f"Candidate book (force refresh): {b.get('title', 'Unknown')}")
            elif not has_cover:
                logger.debug(f"Candidate book (no cover): {b.get('title', 'Unknown')}")
            else:
                logger.debug(f"Candidate book (missing: {missing_fields}): {b.get('title', 'Unknown')}")
        else:
            logger.debug(f"Skipping book (complete): {b.get('title', 'Unknown')}")

    if not candidates:
        logger.info(f"No candidates found for enhancement out of {len(books)} books")
        return 0

    logger.info(f"Found {len(candidates)} candidate(s) for enhancement")

    # 1. Batch lookup via Open Library
    all_isbns = [b["isbn13"] for b in candidates]
    logger.info(
        f"Performing batch lookup for ISBNs: {all_isbns[:5]}..."
        if len(all_isbns) > 5
        else f"Performing batch lookup for ISBNs: {all_isbns}"
    )
    batch_results = lookup_books_batch(all_isbns, force_refresh=force_refresh)

    found_count = sum(1 for v in batch_results.values() if v is not None)
    logger.info(f"Batch lookup returned data for {found_count}/{len(all_isbns)} books")

    updated_count = 0

    def process_book(book_item):
        from book_lamp.utils.books import normalize_isbn as _normalize_isbn

        isbn = _normalize_isbn(book_item.get("isbn13", ""))
        title = book_item.get("title", "Unknown")
        try:
            # Try batch result first (normalized ISBN lookup)
            info = batch_results.get(isbn)
            source = "batch"

            # Fallback to deep lookup if batch missed or returned no cover
            if not info or not info.get("thumbnail_url"):
                logger.debug(
                    f"Batch lookup {'miss' if not info else 'has no cover'} for {title} "
                    f"(ISBN: {isbn}), trying deep lookup..."
                )
                deep_info = lookup_book_by_isbn13(
                    isbn,
                    title=book_item.get("title"),
                    author=book_item.get("author"),
                    force_refresh=force_refresh,
                )
                if deep_info:
                    # Merge: deep lookup enriches batch data
                    if info:
                        info = _merge_metadata(info, deep_info)
                    else:
                        info = deep_info
                    source = "deep"

            if not info:
                logger.warning(f"No lookup result for {title} (ISBN: {isbn})")
                return False

            # The batch parser leaves a provider's combined title whole, and the
            # pair is what gets stored: read it as parts first, the way the deep
            # merge does, so a combined title is not written beside a subtitle.
            _split_title_pair(info)

            logger.debug(f"Found data from {source} for {title}: {info}")

            has_updates = False
            # The provider's legacy category fields are written by the loop
            # below, and a legacy row reads its one subject from them: capture
            # the stored list first so the subject merge compares against what
            # the Book held, not against a value this loop has just replaced.
            stored_subjects = subjects_for_book(book_item)
            # Map fields safely
            field_map = {
                "thumbnail_url": "thumbnail_url",
                "cover_url": "cover_url",
                "title": "title",
                "subtitle": "subtitle",
                "authors": "authors",
                "publisher": "publisher",
                "description": "description",
                "bisac_category": "bisac_category",
                "bisac_main_category": "bisac_main_category",
                "bisac_sub_category": "bisac_sub_category",
                "subjects": "subjects",
                "language": "language",
                "page_count": "page_count",
                "physical_format": "physical_format",
                "edition": "edition",
            }

            for target, source_field in field_map.items():
                if target in skip_fields:
                    continue
                if target == "subjects":
                    # A refresh adds what it finds to the stored set. A provider
                    # that names no subjects leaves the Book alone, so a
                    # legacy-only row is not reported as updated for a value
                    # the provider never supplied.
                    found = normalise_subjects(info.get(source_field))
                    if not found:
                        continue
                    merged = merge_subjects(stored_subjects, found)
                    if merged != stored_subjects:
                        book_item["subjects"] = merged
                        has_updates = True
                    continue
                if needs_update(target, book_item.get(target)) and info.get(source_field):
                    val = info[source_field]
                    # Specific handling for strings/lengths
                    if isinstance(val, str):
                        if target == "title" and len(val) > 300:
                            val = val[:300]
                    if target == "authors":
                        val = [str(name)[:200] for name in val]
                    book_item[target] = val
                    has_updates = True
                    logger.debug(f"Updated {target} for {title}: {val}")

            # Special handling for publication_year
            if is_empty(book_item.get("publication_year")) and info.get("publish_date"):
                from book_lamp.utils.books import parse_publication_year

                year = parse_publication_year(info["publish_date"])
                if year:
                    book_item["publication_year"] = year
                    has_updates = True
                    logger.debug(f"Updated publication_year for {title}: {year}")

            if not has_updates:
                logger.debug(f"No updates made for {title} - all fields already present in result")

            return has_updates
        except Exception:
            logger.exception(f"Error processing book {title}")
            return False

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(process_book, b): b for b in candidates}
        for future in as_completed(futures):
            if future.result():
                updated_count += 1

    logger.info(f"Successfully updated {updated_count} books")
    return updated_count


def _usable_cover_url(value: Any) -> Optional[str]:
    """A provider's cover URL, or None when it is blank."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value or None


def look_up_missing_covers(
    books: List[Dict[str, Any]],
    max_workers: int = 5,
    on_progress: Optional[Callable[[int, int], None]] = None,
    fingerprints: Optional[CoverFingerprints] = None,
) -> Dict[int, Dict[str, str]]:
    """Find covers for Books that have none.

    Returns ``{book id: cover fields}`` for the Books a provider could cover.
    Only cover fields are ever returned: this is the seam the missing-covers run
    writes through, so it cannot touch a title, an author or any other metadata.
    A Book whose lookup fails, or that no provider can cover, is absent from the
    result rather than raising — one provider's bad day must not fail the run.

    ``on_progress`` is called with (books checked, books total) as each lookup
    settles, which is how the job reports progress.
    """
    from concurrent.futures import ThreadPoolExecutor, as_completed

    found: Dict[int, Dict[str, str]] = {}
    # One instance per run: a stored cover and a provider answer pointing at
    # the same URL cost one download, and nothing is remembered afterwards. The
    # run passes its own, so the stored covers it fingerprinted are the same
    # verdicts these lookups use.
    fingerprints = fingerprints or CoverFingerprints(session_factory=_get_session)

    def cover_for(book: Dict[str, Any]) -> Optional[Dict[str, str]]:
        from book_lamp.utils.books import normalize_isbn

        isbn = normalize_isbn(str(book.get("isbn13") or ""))
        if not isbn:
            return None
        info = lookup_book_by_isbn13(
            isbn,
            title=book.get("title"),
            author=book.get("author"),
            fingerprints=fingerprints,
        )
        if not info:
            return None
        cover: Dict[str, str] = {}
        for field in ("thumbnail_url", "cover_url"):
            url = _usable_cover_url(info.get(field))
            # A provider that answers with a placeholder anyway has found no
            # cover: the Book stays missing and a later run tries it again.
            if url and not fingerprints.is_placeholder(url):
                cover[field] = url
        return cover or None

    total = len(books)
    done = 0
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(cover_for, book): book for book in books}
        for future in as_completed(futures):
            book = futures[future]
            try:
                cover = future.result()
            except Exception:
                logger.exception(f"Cover lookup failed for {book.get('title', 'Unknown')}")
                cover = None
            if cover:
                found[book["id"]] = cover
            done += 1
            if on_progress:
                on_progress(done, total)

    logger.info(f"Found covers for {len(found)} of {total} book(s) that had none")
    return found

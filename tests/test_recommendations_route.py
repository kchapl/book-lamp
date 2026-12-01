"""Tests for the /api/recommendations Flask route.

The route answers with the list and a `state` saying why it is empty, and each
recommendation carries the `book_id` the page needs to link to a Book it holds
or to none.
"""

from contextlib import contextmanager
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest

from book_lamp.app import app


@pytest.fixture()
def client():
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


@pytest.fixture(autouse=True)
def test_mode(monkeypatch):
    monkeypatch.setenv("TEST_MODE", "1")


def _authorise(app):
    """Flip MockStorage into the authorised state."""
    from book_lamp.app import _mock_storage_singleton

    _mock_storage_singleton.set_authorised(True)
    return _mock_storage_singleton


@contextmanager
def _configured_llm():
    """A client that reports itself configured, whatever it is asked."""
    with patch("book_lamp.app.get_llm_client") as get_llm:
        llm = MagicMock()
        llm.client = MagicMock()
        get_llm.return_value = llm
        yield llm


def test_recommendations_says_the_feature_is_off_without_an_api_key(client, monkeypatch):
    """A missing key is a switched-off feature, not a page that never loaded."""
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    _authorise(app)

    resp = client.get("/api/recommendations")

    assert resp.status_code == 200
    data = resp.get_json()
    assert data["recommendations"] == []
    assert data["state"] == "not_configured"


def test_recommendations_returns_cached_recs(client, monkeypatch):
    """Cached (fresh) recommendations should be returned without calling the LLM."""
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    storage = _authorise(app)

    now = datetime.now(timezone.utc).isoformat()
    storage.recommendations = [
        {
            "id": 1,
            "title": "Foundation",
            "author": "Isaac Asimov",
            "isbn13": "9780553293357",
            "justification": "Classic sci-fi.",
            "created_at": now,
        }
    ]

    with _configured_llm() as llm:
        resp = client.get("/api/recommendations")

    assert resp.status_code == 200
    data = resp.get_json()
    assert len(data["recommendations"]) == 1
    assert data["recommendations"][0]["title"] == "Foundation"
    assert data["state"] == "ok"
    # LLM should not have been called since the cache was fresh
    llm.generate_recommendations.assert_not_called()


def test_a_recommendation_links_only_to_a_book_in_the_collection(client, monkeypatch):
    """`/books/266` was a recommendation, not a Book; the ISBN decides the link."""
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    storage = _authorise(app)
    owned = storage.add_book(isbn13="9780553293357", title="Foundation", authors=["Isaac Asimov"])

    now = datetime.now(timezone.utc).isoformat()
    storage.recommendations = [
        {
            "id": 266,
            "title": "Foundation",
            "author": "Isaac Asimov",
            "isbn13": "9780553293357",
            "justification": "You rated the sequels highly.",
            "created_at": now,
        },
        {
            "id": 267,
            "title": "A Book They Do Not Have",
            "author": "Someone",
            "isbn13": "9780306406157",
            "justification": "It shares a mood with what you liked.",
            "created_at": now,
        },
    ]

    with _configured_llm():
        data = client.get("/api/recommendations").get_json()

    held, unheld = data["recommendations"]
    assert held["book_id"] == owned["id"]
    assert unheld["book_id"] is None
    assert unheld["justification"] == "It shares a mood with what you liked."


def test_recommendations_say_they_need_liked_books(client, monkeypatch):
    """Nothing rated 4 or more is a reason, not an empty section."""
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    storage = _authorise(app)
    storage.recommendations = []

    with _configured_llm() as llm:
        llm.generate_recommendations.return_value = []
        data = client.get("/api/recommendations").get_json()

    assert data["recommendations"] == []
    assert data["state"] == "no_liked_books"


def test_a_generation_that_produced_nothing_is_a_failure(client, monkeypatch):
    """With liked Books and no answer, the page has to say the attempt failed."""
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    storage = _authorise(app)
    storage.recommendations = []
    book = storage.add_book(isbn13="9780441013593", title="Dune", authors=["Frank Herbert"])
    storage.add_reading(book["id"], "Completed", "2026-09-01", "2026-10-11", rating=5)

    with _configured_llm() as llm:
        llm.generate_recommendations.return_value = []
        data = client.get("/api/recommendations").get_json()

    assert data["recommendations"] == []
    assert data["state"] == "failed"


def test_a_hanging_provider_is_bounded_by_the_client_timeout(monkeypatch):
    """The SDK default (600s, with retries) outlives the worker that is waiting."""
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    from book_lamp.services import llm_client

    with patch("book_lamp.services.llm_client.OpenAI") as openai:
        llm_client.LLMClient()

    _, kwargs = openai.call_args
    # Fails if the client is built without these and inherits the SDK's own 600
    # seconds with retries, which is longer than the worker that waits for it.
    assert kwargs["timeout"] is not None
    assert kwargs["timeout"] <= 20
    assert kwargs["max_retries"] == 0


def test_a_failed_call_is_not_logged_as_a_timeout(monkeypatch, caplog):
    """Only a timeout is logged with the timeout's name; other errors are not."""
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    from book_lamp.services import llm_client

    with patch("book_lamp.services.llm_client.OpenAI") as openai:
        client = llm_client.LLMClient()
    openai.return_value.chat.completions.create.side_effect = RuntimeError("boom")
    client.client = openai.return_value

    with caplog.at_level("ERROR"):
        assert client.generate_recommendations([{"title": "Dune", "author": "Herbert"}], []) == []

    assert "boom" in caplog.text
    assert "timed out" not in caplog.text

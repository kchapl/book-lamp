"""Tests for the /api/recommendations Flask route.

The route answers with the list and a `state` saying why it is empty. A Book the
reader already has is never one of the recommendations.
"""

from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest
from dspy.utils import DummyLM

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
        llm.lm = MagicMock()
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


def test_a_book_the_reader_already_has_is_not_recommended(client, monkeypatch):
    """A suggestion the reader has already logged must not come back from the cache."""
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    storage = _authorise(app)
    storage.add_book(isbn13="9780553293357", title="Foundation", authors=["Isaac Asimov"])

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

    assert [recommendation["title"] for recommendation in data["recommendations"]] == ["A Book They Do Not Have"]
    assert data["recommendations"][0]["justification"] == "It shares a mood with what you liked."


def test_recommendations_say_they_need_liked_books(client, monkeypatch):
    """Nothing rated five stars is a reason, not an empty section."""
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
    """The provider default (600s, with retries) outlives the worker waiting."""
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_MODEL", "gpt-4o-mini")
    from book_lamp.services import llm_client

    with patch("book_lamp.services.llm_client.dspy.LM") as lm:
        llm_client.LLMClient()

    _, kwargs = lm.call_args
    # Fails if the LM is built without these and inherits a provider default
    # that is longer than the worker that waits for it.
    assert kwargs["timeout"] is not None
    assert kwargs["timeout"] <= 20
    assert kwargs["num_retries"] == 0
    assert kwargs["model_type"] == "chat"
    assert kwargs["model"] == "openai/gpt-4o-mini"


def test_llm_client_disables_dspys_disk_cache(monkeypatch):
    """DSPy's default pickle disk cache must be off before recommendations run."""
    import dspy

    monkeypatch.setenv("LLM_API_KEY", "test-key")
    from book_lamp.services import llm_client

    with patch("book_lamp.services.llm_client.dspy.LM"):
        llm_client.LLMClient()

    assert dspy.cache.enable_disk_cache is False
    assert dspy.cache.disk_cache == {}


def _fake_program(return_value=None, error: Exception | None = None):
    """A stand-in for the DSPy program, so no test calls a provider."""

    class FakeProgram:
        def __init__(self) -> None:
            self.inputs = None

        def __call__(self, **kwargs):
            self.inputs = kwargs
            if error:
                raise error
            return type("Prediction", (), {"recommendations": return_value})()

    return FakeProgram()


def _recommendation(**overrides):
    values = {
        "title": "Foundation",
        "author": "Isaac Asimov",
        "isbn13": "9780553293357",
        "justification": "It shares the scope you liked. It is a favourite of the genre. It rewards a careful reader.",
    }
    values.update(overrides)
    return values


def _client(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    from book_lamp.services import llm_client

    with patch("book_lamp.services.llm_client.dspy.LM"):
        return llm_client.LLMClient()


def test_a_slashed_model_name_still_targets_the_configured_endpoint():
    """A provider prefix in LLM_MODEL is not a second provider selection."""
    from book_lamp.services.llm_client import _model_name

    assert _model_name("google/gemini-2.5-flash") == "openai/google/gemini-2.5-flash"
    assert _model_name("models/gemini-2.5-flash") == "openai/models/gemini-2.5-flash"
    assert _model_name("openai/gpt-4o") == "openai/openai/gpt-4o"


def test_the_program_receives_the_liked_and_existing_books(monkeypatch):
    client = _client(monkeypatch)
    program = _fake_program([_recommendation() for _ in range(3)])
    client.program = program

    with patch("book_lamp.services.llm_client.dspy.context", return_value=nullcontext()) as context:
        result = client.generate_recommendations(
            [{"title": "Dune", "author": "Frank Herbert", "series": "Dune Chronicles"}],
            ["Piranesi"],
        )

    assert len(result) == 3
    assert result[0] == _recommendation()
    assert "Dune" in program.inputs["liked_books"]
    assert "Dune Chronicles" in program.inputs["liked_books"]
    assert "Piranesi" in program.inputs["existing_books"]
    context.assert_called_once()


def test_the_real_dspy_program_returns_the_validated_list(monkeypatch):
    """The program is wired to DSPy, not only replaceable by a fake in tests."""
    client = _client(monkeypatch)
    client.lm = DummyLM([{"recommendations": [_recommendation() for _ in range(3)]}])

    result = client.generate_recommendations([{"title": "Dune", "author": "Frank Herbert"}], ["Piranesi"])

    assert [recommendation["title"] for recommendation in result] == ["Foundation"] * 3
    assert result[0]["isbn13"] == "9780553293357"


def test_a_ten_digit_isbn_is_stored_as_its_isbn13(monkeypatch):
    """The field is named isbn13, so a 10-digit answer is converted, not relabelled."""
    client = _client(monkeypatch)
    client.program = _fake_program([_recommendation(isbn13="0306406152") for _ in range(3)])

    with patch("book_lamp.services.llm_client.dspy.context", return_value=nullcontext()):
        result = client.generate_recommendations([{"title": "Dune", "author": "Herbert"}], [])

    assert result[0]["isbn13"] == "9780306406157"


def test_an_answer_that_is_not_three_valid_recommendations_is_no_answer(monkeypatch):
    """Half a recommendation is not stored as if the model had answered."""
    client = _client(monkeypatch)

    for broken in (
        [_recommendation(), _recommendation()],
        [_recommendation(isbn13="not-an-isbn") for _ in range(3)],
        [_recommendation(title="") for _ in range(3)],
        None,
    ):
        client.program = _fake_program(broken)
        with patch("book_lamp.services.llm_client.dspy.context", return_value=nullcontext()):
            assert client.generate_recommendations([{"title": "Dune", "author": "Herbert"}], []) == []


def test_a_failed_call_is_not_logged_as_a_timeout(monkeypatch, caplog):
    """Only a timeout is logged with the timeout's name; other errors are not."""
    client = _client(monkeypatch)
    client.program = _fake_program(error=RuntimeError("boom"))

    with caplog.at_level("ERROR"):
        with patch("book_lamp.services.llm_client.dspy.context", return_value=nullcontext()):
            assert client.generate_recommendations([{"title": "Dune", "author": "Herbert"}], []) == []

    assert "boom" in caplog.text
    assert "timed out" not in caplog.text


def test_a_timeout_is_logged_with_the_budget_that_ended_it(monkeypatch, caplog):
    client = _client(monkeypatch)
    client.program = _fake_program(error=TimeoutError("slow"))

    with caplog.at_level("ERROR"):
        with patch("book_lamp.services.llm_client.dspy.context", return_value=nullcontext()):
            assert client.generate_recommendations([{"title": "Dune", "author": "Herbert"}], []) == []

    assert "timed out" in caplog.text
    assert "15s" in caplog.text

"""The one place the app talks to a language model.

Recommendations are produced by a DSPy program rather than a hand-written
prompt: a signature states what the program takes and returns, and DSPy owns the
prompt it sends and the shape it reads back. The adapter still owns the budget
and the failure behaviour, so a timeout, a provider error or an answer that does
not carry three recommendations is no answer at all.
"""

import logging
import os
from typing import Any, Optional

import dspy
from openai import APITimeoutError
from pydantic import BaseModel

from book_lamp.utils.books import isbn10_to_isbn13, normalize_isbn

logger = logging.getLogger(__name__)

#: How long one generation may take. Gunicorn's default worker timeout is 30
#: seconds (``DEPLOYMENT.md`` runs it with no override), and a request that
#: outlives it is killed with no answer at all — the reader sees a skeleton that
#: never resolves. The provider's own default is 600 seconds with retries, which
#: is twenty times the budget this request has. One attempt inside this one fails
#: visibly, with a message, while there is still time to answer.
LLM_TIMEOUT_SECONDS = 15.0

#: Retries are deliberately zero: a second attempt would double the wait beyond
#: what the worker allows, and the page already offers the reader a reason.
LLM_MAX_RETRIES = 0

#: Exactly how many recommendations one answer must carry.
RECOMMENDATION_COUNT = 3


class RecommendedBook(BaseModel):
    """One recommendation, as the program's typed output declares it."""

    title: str
    author: str
    isbn13: str
    justification: str


class RecommendationSignature(dspy.Signature):
    """Recommend books the reader has not read or queued.

    Every recommendation must follow from a Book the reader rated five stars.
    Prefer, in this order: another unread book by the same author, a book by a
    similar author, a book that is similar in subject, genre, tone or theme, or
    the next book in the same series. Use British English spelling in every
    justification (for example 'favourite', 'organised', 'colour'). Do not
    recommend books that promote hate speech, illegal acts, self-harm, sexual
    violence or extreme gore; if the reading history leaves nothing safe to
    recommend, return no recommendations rather than a harmful one. Return
    exactly three different books, each with a three-sentence reason tied to the
    five-star Book it follows from.
    """

    liked_books: str = dspy.InputField(desc="The books the reader rated five stars, with their authors and series.")
    existing_books: str = dspy.InputField(desc="Books the reader has already read or put on their reading list.")
    recommendations: list[RecommendedBook] = dspy.OutputField(
        desc="Exactly three books, each with a title, an author, an ISBN-13 and a three-sentence justification."
    )


class RecommendationProgram(dspy.Module):
    """The DSPy program that asks the configured model for recommendations."""

    def __init__(self) -> None:
        super().__init__()
        self.recommend = dspy.Predict(RecommendationSignature)

    def forward(self, liked_books: str, existing_books: str) -> Any:
        return self.recommend(liked_books=liked_books, existing_books=existing_books)


def _model_name(model: str) -> str:
    """The provider-qualified name DSPy needs for an OpenAI-compatible endpoint.

    `LLM_BASE_URL` always points at an OpenAI-compatible endpoint, so DSPy's
    provider is always ``openai``. The configured ID is kept intact: LiteLLM
    strips only that leading ``openai/`` and sends the rest to the endpoint, so
    an OpenRouter ID like ``google/gemini-2.5-flash`` keeps its own namespace.
    """
    return f"openai/{model}"


def _validated(raw: Any) -> list[dict[str, str]]:
    """Turn the program's typed output into the four-key dicts callers expect.

    An answer that is not exactly three recommendations, or that leaves a field
    empty or an ISBN malformed, is no answer: the page says the attempt failed
    rather than storing half a recommendation.
    """
    if not isinstance(raw, (list, tuple)) or len(raw) != RECOMMENDATION_COUNT:
        return []

    recommendations: list[dict[str, str]] = []
    for item in raw:
        if isinstance(item, BaseModel):
            item = item.model_dump()
        if not isinstance(item, dict):
            return []

        title = str(item.get("title") or "").strip()
        author = str(item.get("author") or "").strip()
        isbn = normalize_isbn(str(item.get("isbn13") or ""))
        if len(isbn) == 10:
            isbn = isbn10_to_isbn13(isbn) or ""
        justification = str(item.get("justification") or "").strip()
        if not title or not author or len(isbn) != 13 or not justification:
            return []

        recommendations.append(
            {
                "title": title,
                "author": author,
                "isbn13": isbn,
                "justification": justification,
            }
        )

    return recommendations


class LLMClient:
    def __init__(self) -> None:
        # DSPy's default disk cache is backed by diskcache's pickle store and
        # writes to ~/.dspy_cache. Recommendations are never cached
        # (`cache=False` below), so the disk cache adds only a deserialization
        # risk; disable it for the whole process.
        dspy.configure_cache(enable_disk_cache=False)

        self.api_key = os.environ.get("LLM_API_KEY")
        self.base_url = os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1")
        self.model = os.environ.get("LLM_MODEL", "gpt-4o-mini")

        self.lm: Optional[dspy.LM] = None
        self.program: Optional[RecommendationProgram] = None

        if self.api_key:
            self.lm = dspy.LM(
                model=_model_name(self.model),
                # The configured endpoints are Chat Completions-compatible; the
                # default 'auto' would route openai/ models through Responses.
                model_type="chat",
                api_key=self.api_key,
                api_base=self.base_url,
                temperature=0.7,
                timeout=LLM_TIMEOUT_SECONDS,
                num_retries=LLM_MAX_RETRIES,
                # A recommendation is about the reader's current shelves, so a
                # cached answer for the same inputs would hide a change.
                cache=False,
            )
            self.program = RecommendationProgram()
        else:
            logger.warning(
                "LLM_API_KEY is not set. AI recommendations will be unavailable. "
                "Set LLM_API_KEY, LLM_BASE_URL, and LLM_MODEL in your .env file to enable this feature."
            )

    def generate_recommendations(self, liked_books: list[dict], existing_books: list[str]) -> list[dict]:
        """Ask the DSPy program for three recommendations, or answer with none."""
        if not self.lm or not self.program:
            logger.warning("LLM_API_KEY is not set. Cannot generate recommendations.")
            return []

        liked_str = ", ".join(
            f"'{book['title']}' by {book['author']}" + (f" (series: {book['series']})" if book.get("series") else "")
            for book in liked_books
        )
        existing_str = ", ".join(f"'{title}'" for title in existing_books)

        try:
            with dspy.context(lm=self.lm):
                prediction = self.program(liked_books=liked_str, existing_books=existing_str)
            return _validated(getattr(prediction, "recommendations", None))
        except (APITimeoutError, TimeoutError) as exc:
            # Named with the budget that produced it, so a slow provider can be
            # told apart from one that refused or returned nonsense.
            logger.error(f"LLM API timed out after {LLM_TIMEOUT_SECONDS:g}s: {exc}", exc_info=True)
            return []
        except Exception as exc:
            logger.error(f"Error calling LLM API: {exc}", exc_info=True)
            return []

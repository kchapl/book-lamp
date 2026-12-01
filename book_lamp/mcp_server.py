"""Read-only MCP server for Book Lamp.

Gemini's custom apps reach this over Streamable HTTP at `/mcp`. Authentication is
delegated to Google through FastMCP's OAuth proxy: Google has no Dynamic Client
Registration, so the proxy presents the interface MCP clients expect and forwards
the sign-in to Google (see ADR-0004).

The server reads as one configured reader — `BOOK_LAMP_USER_EMAIL` — and refuses
everybody else. Every tool is read-only, so the endpoint has no write path at all
and a mistake cannot damage the Reading Log.

Run it with `python -m book_lamp.mcp_server`, which needs the `mcp` extra.
"""

from __future__ import annotations

import logging
import os
import uuid
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Dict, List, Optional, Union
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import asyncpg
from cryptography.fernet import Fernet
from fastmcp import FastMCP
from fastmcp.server.auth.jwt_issuer import derive_jwt_key
from fastmcp.server.auth.oauth_proxy.models import ProxyDCRClient
from fastmcp.server.auth.providers.google import GoogleProvider
from fastmcp.server.dependencies import get_access_token
from key_value.aio.stores.postgresql import PostgreSQLStore
from key_value.aio.wrappers.encryption import FernetEncryptionWrapper
from mcp.server.auth.provider import OAuthClientInformationFull
from pydantic import AnyUrl

from book_lamp.services.mock_storage import MockStorage
from book_lamp.services.pg_storage import PostgresStorage
from book_lamp.services.storage_factory import _mock_storage_singleton, is_test_mode
from book_lamp.utils.books import normalize_isbn
from book_lamp.utils.readings import filter_reading_log, sort_reading_log

logger = logging.getLogger(__name__)

Storage = Union[MockStorage, PostgresStorage]

READER_EMAIL_ENV = "BOOK_LAMP_USER_EMAIL"
CLIENT_ID_ENV = "BOOK_LAMP_MCP_CLIENT_ID"
CLIENT_SECRET_ENV = "BOOK_LAMP_MCP_CLIENT_SECRET"
BASE_URL_ENV = "BOOK_LAMP_MCP_BASE_URL"
DATABASE_URL_ENV = "DATABASE_URL"

#: The table the MCP service owns. It is created on first use, so the OAuth state
#: does not need an Alembic migration or a release that touches the app's schema.
OAUTH_STATE_TABLE = "mcp_oauth_state"

#: What the server asks Google for: who the reader is, and nothing else. Both are
#: non-sensitive scopes, so publishing the consent screen needs no verification.
READER_SCOPES = ("openid", "https://www.googleapis.com/auth/userinfo.email")

#: How many Books a search hands back. A model needs the right one near the top,
#: not every near-match.
SEARCH_LIMIT = 10

INSTRUCTIONS = (
    "Book Lamp is one reader's personal reading history. A Book is a work, "
    "identified by its ISBN. A Reading is one attempt at a Book: it begins and "
    "ends, and its Reading Status is 'In Progress', 'Completed' or 'Abandoned'. "
    "This server only reads; it cannot change anything."
)


class NotTheReader(PermissionError):
    """Raised when the caller is not the one reader this server serves."""


def _required(name: str) -> str:
    """Read a required environment variable, or explain what is missing."""
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(
            f"{name} must be set. This server has no unauthenticated mode and no "
            "default reader, so it cannot start without it."
        )
    return value


def reader_email() -> str:
    """The one email this server reads as."""
    return _required(READER_EMAIL_ENV).lower()


#: Libpq accepts these URL parameters, but asyncpg treats unknown query
#: parameters as server startup settings and refuses the connection.
_LIBPQ_ONLY_PARAMETERS = frozenset({"channel_binding"})


def asyncpg_dsn(url: str) -> str:
    """Remove libpq-only query parameters before handing a URL to asyncpg."""
    parts = urlsplit(url)
    if not parts.query:
        return url

    query = [
        (name, value)
        for name, value in parse_qsl(parts.query, keep_blank_values=True)
        if name not in _LIBPQ_ONLY_PARAMETERS
    ]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


class BookLampOAuthStore(PostgreSQLStore):
    """The OAuth key-value store, with a pool built for Neon's pooler.

    The service has one reader, so a couple of connections is all it needs. The
    statement cache has to stay off because ``DATABASE_URL`` points at Neon's
    PgBouncer endpoint: named prepared statements belong to a backend connection,
    and transaction pooling hands the next query a different one.
    """

    async def _create_pool(self) -> asyncpg.Pool:
        if not self._url:
            raise RuntimeError("the OAuth state store needs DATABASE_URL")
        return await asyncpg.create_pool(
            asyncpg_dsn(self._url),
            min_size=1,
            max_size=2,
            statement_cache_size=0,
        )


def oauth_state_store() -> PostgreSQLStore:
    """The unencrypted store, created lazily and set up in the server lifespan."""
    return BookLampOAuthStore(
        url=_required(DATABASE_URL_ENV),
        table_name=OAUTH_STATE_TABLE,
    )


def _storage_encryption_key(client_secret: str) -> bytes:
    """A stable Fernet key from the Google client secret.

    No new setting is needed, and the same secret decrypts the store after a
    restart. A rotated secret deliberately cannot read the old rows.
    """
    return derive_jwt_key(high_entropy_material=client_secret, salt="book-lamp-mcp-oauth-state")


def encrypted_client_storage(store: Any, client_secret: str) -> FernetEncryptionWrapper:
    """Encrypt OAuth registrations and upstream tokens before they reach Postgres."""
    return FernetEncryptionWrapper(
        key_value=store,
        fernet=Fernet(key=_storage_encryption_key(client_secret)),
        raise_on_decryption_error=False,
    )


def oauth_state_lifespan(store: Any):
    """Set the store up before FastMCP binds its port.

    An unreachable database therefore fails startup rather than producing a
    service that passes its health check and refuses every OAuth request.
    """

    @asynccontextmanager
    async def lifespan(_server: FastMCP) -> AsyncIterator[Dict[str, Any]]:
        await store.setup()
        yield {}

    return lifespan


def _a_registration_we_could_have_issued(client_id: str) -> bool:
    """Whether this ID has the shape of the registrations this service issues.

    Registrations are ``uuid4`` strings (see ``mcp.server.auth.handlers.register``),
    so a UUID is *shaped* like one of ours. Anybody can make a UUID up, so this is
    a shape check and not proof of anything: it only keeps an ID of an entirely
    different kind out. What protects the reading log is PKCE plus the Google
    sign-in having to be the configured reader, as it is for any registration.
    """
    try:
        uuid.UUID(client_id)
    except ValueError:
        return False
    return True


#: The name carried by a client rebuilt for a lost registration. It is stored, so
#: it is how a later lookup tells such a client from one that registered itself.
RECOVERED_CLIENT_NAME = "book-lamp: recovered registration"


class BookLampGoogleProvider(GoogleProvider):
    """Google as the authenticator, tolerant of a registration we have lost.

    Google's custom apps register once and then bind that client ID to the
    Google account: removing and re-adding the app sends the same ID again, and
    it never calls ``/register`` a second time. Moving the OAuth store (ADR-0006)
    therefore could not carry Gemini's existing registration with it, and no
    operator action could clear the ID still being sent.

    An unknown ID shaped like one we issue is read as a registration this store
    has lost rather than a client to turn away. That gives up nothing: /register
    is already open to any caller, so this accepts exactly what a registration
    would have granted, PKCE still applies, and the reader's Google sign-in is
    what decides access.
    """

    async def get_client(self, client_id: str) -> Optional[OAuthClientInformationFull]:
        client = await super().get_client(client_id)
        if client is None:
            if not _a_registration_we_could_have_issued(client_id):
                return None
            return await self._recover(client_id)
        if client.client_name == RECOVERED_CLIENT_NAME:
            # The flag is excluded from what the store keeps, so a client read
            # back from it is given the flag again rather than refused.
            return client.model_copy(update={"allow_unregistered_redirect_uris": True})
        return client

    async def _recover(self, client_id: str) -> ProxyDCRClient:
        """Rebuild the client for a registration this store no longer has.

        Built the way FastMCP builds its own fallback client for an upstream ID,
        so a redirect pattern configured later still applies to this one.
        """
        recovered = ProxyDCRClient(
            client_id=client_id,
            client_secret=None,
            # The registered redirect belongs to the client Gemini used; the
            # authorization request's own URI is what the flow follows.
            redirect_uris=[AnyUrl("http://localhost")],
            grant_types=["authorization_code", "refresh_token"],
            # Without the scopes the request fails with invalid_scope instead of
            # reaching the consent page.
            scope=self._default_scope_str,
            token_endpoint_auth_method="none",
            application_type="web",
            allowed_redirect_uri_patterns=self._allowed_client_redirect_uris,
            allow_unregistered_redirect_uris=True,
            # Kept, because it is how a later lookup recognises this client as a
            # recovered one: the flag above does not survive the store.
            client_name=RECOVERED_CLIENT_NAME,
        )
        # Kept, so the recovery happens once: the next /authorize, /token or
        # refresh finds the row instead of rebuilding the client and logging again.
        await self._client_store.put(key=client_id, value=recovered)
        logger.info(f"MCP_CLIENT_REGISTRATION_LOST: recovered unknown client_id={client_id} and stored it")
        return recovered


def auth_provider(client_storage: Any) -> GoogleProvider:
    """Google as the authenticator, behind a proxy that speaks MCP's OAuth.

    The storage is required so it cannot be built without the lifespan that sets
    it up, which is what makes an unreachable database fail startup.
    """
    return BookLampGoogleProvider(
        client_id=_required(CLIENT_ID_ENV),
        client_secret=_required(CLIENT_SECRET_ENV),
        base_url=_required(BASE_URL_ENV),
        required_scopes=list(READER_SCOPES),
        client_storage=client_storage,
    )


def verified_reader_email() -> str:
    """The email on a verified Google token, or a refusal.

    Two things must hold: Google signed the token, and the address it carries is
    the one this server is configured for. Neither is assumed.
    """
    token = get_access_token()
    if token is None:
        raise NotTheReader("no verified token: this server answers over OAuth only")

    email = str(token.claims.get("email") or "").strip().lower()
    if not email or email != reader_email():
        raise NotTheReader(f"this server reads as {reader_email()} only")

    return email


def reader_storage() -> Storage:
    """Storage belonging to the reader the verified token names."""
    verified_reader_email()

    if is_test_mode():
        return _mock_storage_singleton

    user_id = PostgresStorage.find_user_id_by_email(reader_email())
    if user_id is None:
        raise NotTheReader(f"{reader_email()} is not a Book Lamp reader yet; sign in to the app once")
    return PostgresStorage(user_id=user_id)


def _looks_like_an_isbn(identifier: str) -> bool:
    """Whether the identifier is shaped like an ISBN rather than a title."""
    return len(normalize_isbn(identifier)) in (10, 13)


def _book_summary(book: Dict[str, Any]) -> Dict[str, Any]:
    """A Book reduced to what picks it out of a list."""
    return {
        "isbn13": book.get("isbn13", ""),
        "title": book.get("title", ""),
        "subtitle": book.get("subtitle"),
        "author": book.get("author", ""),
        "publication_year": book.get("publication_year"),
        "series": book.get("series"),
    }


def _reading_fields(reading: Dict[str, Any]) -> Dict[str, Any]:
    """A Reading's own fields, without the Book it belongs to."""
    return {
        "status": reading.get("status"),
        "start_date": reading.get("start_date"),
        "end_date": reading.get("end_date"),
        "rating": reading.get("rating") or 0,
    }


def build_server(auth: Optional[Any] = None, lifespan: Optional[Any] = None) -> FastMCP:
    """The server and its three tools.

    ``auth`` is passed in rather than read from the environment so a test can
    build the server without Google credentials; only :func:`main` reads them.
    ``lifespan`` is where a real server sets up persistent OAuth storage.
    """
    server = FastMCP(name="Book Lamp", instructions=INSTRUCTIONS, auth=auth, lifespan=lifespan)

    @server.tool
    def search_books(query: str) -> List[Dict[str, Any]]:
        """Find Books in the reading log by title, author, ISBN, series or category.

        Use this first when you have a title rather than an ISBN: it returns the
        closest matches and each one's ISBN, which `get_book` takes.
        """
        matches = reader_storage().search(query)
        return [_book_summary(book) for book in matches[:SEARCH_LIMIT]]

    @server.tool
    def get_book(identifier: str) -> Dict[str, Any]:
        """One Book and every Reading of it, newest first.

        Pass an ISBN (`9780593135204`), or a title when you do not have one. A
        title has to name exactly one Book; if several Books match, pick the
        right ISBN from `search_books` and pass that instead.
        """
        storage = reader_storage()

        book = storage.get_book_by_isbn(identifier) if _looks_like_an_isbn(identifier) else None

        if book is None:
            matches = storage.search(identifier)
            if not matches:
                raise ValueError(f"no Book in Book Lamp matches {identifier!r}")
            if len(matches) > 1:
                titles = ", ".join(f"{m.get('title')} ({m.get('isbn13')})" for m in matches[:SEARCH_LIMIT])
                raise ValueError(f"{identifier!r} matches {len(matches)} Books: {titles}")
            book = matches[0]

        readings = sorted(
            storage.get_readings(book_id=book["id"]),
            key=lambda reading: str(reading.get("start_date") or ""),
            reverse=True,
        )

        return {
            **_book_summary(book),
            "category": book.get("bisac_category"),
            "page_count": book.get("page_count"),
            "readings": [{"id": reading.get("id"), **_reading_fields(reading)} for reading in readings],
        }

    @server.tool
    def get_reading_log(
        status: Optional[str] = None,
        min_rating: Optional[int] = None,
        year: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """The reader's Readings, newest first — what they have started, finished or given up.

        Args:
            status: keep only this Reading Status: 'In Progress', 'Completed' or
                'Abandoned'.
            min_rating: keep only Readings rated at least this, on a 1–5 scale.
            year: keep only Readings that ended in this year — or, for one still
                open, that started in it.
        """
        log = filter_reading_log(
            reader_storage().get_reading_history(),
            status=status,
            min_rating=min_rating,
            year=None if year is None else str(year),
        )

        return [
            {
                "book_title": reading.get("book_title"),
                "book_author": reading.get("book_author"),
                **_reading_fields(reading),
            }
            for reading in sort_reading_log(log)
        ]

    return server


def main() -> None:
    """Serve over Streamable HTTP, which is all Gemini's custom apps accept."""
    # Every setting is read before the port opens, the reader's address included.
    # Left to the tools, a deploy missing only that one would bind, pass its health
    # check and refuse every call — a service that looks like a working one.
    reader_email()
    store = oauth_state_store()
    client_storage = encrypted_client_storage(store, _required(CLIENT_SECRET_ENV))
    server = build_server(
        auth=auth_provider(client_storage=client_storage),
        lifespan=oauth_state_lifespan(store),
    )
    server.run(transport="http", host="0.0.0.0", port=int(os.environ.get("PORT", "8000")))


if __name__ == "__main__":
    main()

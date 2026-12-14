# Porting Book Lamp to Scala and Scala.js

A plan for rebuilding this application with a Scala backend and a Scala.js
frontend. It is a plan, not a decision record: nothing in it has been built, and
no line of the new repository exists yet.

Read `CONTEXT.md` first. The domain language is what both codebases have to keep:
Book, Author, Reading, Reading List, Reading Log, Current Reading. A port that
renames those is a different product.

## What the application is now

| Part | Size | What it is |
| --- | --- | --- |
| `book_lamp/` | ~10,600 lines Python | Flask app: 12 blueprints, 34 endpoints under `/api`, 44 route declarations |
| `tests/` | ~10,700 lines, 39 files | pytest |
| `src/react/` | ~6,500 lines TS/TSX | React 19, Vite, react-router |
| `src/react/**/__tests__` | ~5,200 lines | Vitest |
| `book_lamp/static/css/` | ~3,750 lines | Design tokens and components, framework-free |
| `alembic/versions/` | 15 migrations | PostgreSQL schema and data repair |
| `book_lamp/mcp_server.py` | one service | fastmcp, read-only, separate Render service |
| `e2e/` | Playwright | Drives the built SPA against Flask |

The application is one reader's reading log behind Google One Tap sign-in. A Book
is a row keyed on its ISBN and shared by every reader; a Reading and a Reading
List row are what link a Book to a person.

## The target repository

One sbt build with a cross-compiled (`JVM` + `JS`) module in the middle. That
module is the reason to prefer Scala over a second Python repository: the rules
that decide whether two titles are one work, whether a name is a valid ISBN-13,
and how a search query scores, are pure functions today, and they can serve both
sides from one copy.

```
build.sbt                     crossProject(shared, web)(JVM, JS)
shared/   domain types, JSON codecs, ISBN, title and author rules, search scoring
server/   HTTP endpoints, storage, provider clients, jobs, auth
web/      pages, components, fetch client, routing
db/       Flyway SQL: one baseline, then changes
e2e/      Playwright, unchanged in purpose
```

### `shared`

Port these from `book_lamp/utils/` and `book_lamp/services/search.py` first.
They have the densest tests and no I/O:

- ISBN-13 validation and ISBN-10 conversion (`utils/books.py`).
- The title/subtitle split rule and the merge that keeps a subtitle from being
  stored twice (`normalise_title_pair`, `full_title`).
- Author name parsing into given names and family name, and the fold that makes
  `Tristan gooley` and `Tristan  Gooley` one Author (`utils/authors.py`).
- Publication year parsing, category labels, sort keys (`utils/sorting.py`).
- Reading rules: an end date is required for a finished Reading, a rating only
  on one, one open Reading per Book (`utils/readings.py`).
- The typo-tolerant search scorer (`services/search.py`): one query word may
  match literally, as a prefix, or as a correction with an edit budget; every
  word must match somewhere before a Book scores at all.

### `server`

| Need | Pick | Note |
| --- | --- | --- |
| Language | Scala 3.3 LTS | Pin the patch version in `build.sbt` |
| HTTP | Tapir on Netty, direct style | Or http4s Ember; Tapir gives a generated OpenAPI file |
| JSON | jsoniter-scala or Circe | Field names and nulls must match today's responses |
| Database | Skunk or doobie, HikariCP | Same PostgreSQL, same schema |
| Migrations | Flyway | One baseline from the live database, then changes |
| Concurrency | Ox | Structured concurrency on virtual threads; replaces `ThreadPoolExecutor` |
| HTTP client | sttp | For Open Library, Google Books, iTunes |
| Auth | Google's JWKS plus a signed session cookie | Replaces `google-auth` |
| Background work | Ox forks plus a `jobs` table | Replaces the in-process `JobQueue` |

### `web`

| Need | Pick | Note |
| --- | --- | --- |
| UI | Laminar or Tyrian | No React; the CSS is not tied to React |
| Routing | Waypoint | Replaces react-router |
| Fetch | sttp or `Fetch` from scalajs-dom | Keep the CSRF and 401 rules |
| Material controls | The same `@material/web` custom elements | They are web components, so Scala.js calls them directly |
| Drag and drop | HTML5 drag events, or a small SortableJS facade | `@dnd-kit` has no Scala equivalent |
| ISBN scan | `BarcodeDetector`, or a facade over `html5-qrcode` | The QR library has no Scala types |

## What carries over unchanged

- **The database.** Keep PostgreSQL and the tables. Do not model a new schema
  and migrate data into it; the schema already encodes hard-won rules.
- **The CSS.** `tokens.css`, `components.css`, `pages.css` and the Inter font
  files move across untouched. `DESIGN.md` stays the brief.
- **The e2e suite.** It drives a browser against a URL, so it gates the port
  before the port is finished. Keep it running against Flask on one port and the
  new server on another, until the new one passes.
- **The environment variables.** `DATABASE_URL`, `SECRET_KEY`,
  `GOOGLE_CLIENT_ID`, `GOOGLE_BOOKS_API_KEY`, `LLM_API_KEY`, and the four
  `BOOK_LAMP_MCP_*` settings.

## What must be rebuilt

These are the parts with no Scala counterpart, or with no counterpart at all:

1. **The MCP service.** `fastmcp` is Python. The MCP surface here is small and
   read-only — search Books, read one Book, read the Reading Log — but it also
   owns OAuth discovery, client registration recovery and a token store
   (ADR-0004, ADR-0006). Either implement the JSON-RPC methods and the
   `/.well-known/` documents in Scala, or leave this service on Python against
   the same database while the rest moves. The second option is the cheaper one
   and does not block the cutover.
2. **The provider bookkeeping** in `services/book_lookup.py`, about 1,670 lines.
   Retry with a shared time budget, API-key redaction in logs, cover-placeholder
   fingerprinting, and the title-family ranking that decides which edition the
   reader meant. Port it whole, with its tests; it is the most intricate code in
   the repository and the easiest to "simplify" wrongly.
3. **The Flask middleware** in `book_lamp/__init__.py`. See the next section.
4. **The test harness** (`TEST_MODE`, `/test/connect`, `/test/reset`,
   `MockStorage`). The e2e suite needs it, and so does local work without Google.

## The API is the contract

The React client is the specification. Freeze it before writing Scala:

1. Generate an OpenAPI document from the current Flask app, or record one
   response per endpoint into `tests/fixtures/`.
2. Build the Tapir endpoints from that document. Tapir can emit OpenAPI, so a
   diff between the two documents catches a dropped filter or a renamed field.
3. Add a parity check: run both servers against copies of the same database and
   compare response bodies for the same requests. Sorting, filters and error
   strings are where the two will disagree, and a text diff finds it faster than
   a reader does.

Endpoint groups, in the order they should be ported:

| Group | Endpoints |
| --- | --- |
| Reading | `GET /api/books/<id>`, readings create/edit/delete, `start-reading` |
| Catalogue | `GET/POST /api/books`, edit, delete, `search` |
| Reading List | get, reorder, remove, add |
| Discovery | `lookup`, `matches`, `discover` |
| History and stats | `history`, `dashboard`, `settings` |
| Pages | `author`, `publisher`, `series` |
| Housekeeping | `export/csv`, `books/import`, `jobs/<id>`, `fetch-covers` |
| Recommendations | `recommendations` |

## Database

Do not replay 15 Alembic files. Take one baseline schema from the live database
into `db/V1__baseline.sql`, then port only what the migrations *say*, not what
they did:

- One open Reading per Book (`0014`) is a rule the storage layer enforces, not
  only an index.
- An Author's identity is the name folded for case and whitespace (`0013`), and
  PostgreSQL's `lower()` and Python's `str.lower()` disagree on some input — so
  the fold has to live in one place in the new code too.
- A Book's subtitle is stored apart from its title (`0011`), and the split rule
  is shared with the Add a Book form.
- `books.author` is gone (`0008`); Authors are links with an order (`0006`).

Keep the constraint names and column names. That keeps the MCP service and any
old deployment working against the same database during the overlap.

## Behaviours that are easy to miss

Each of these is a few lines in Python and a decision in Scala:

- **CSRF.** A double-submit token: cookie `csrf_token`, header `X-CSRF-Token`,
  and every non-GET request checked (`middleware/csrf.py`).
- **Sessions live 31 days** and are re-asserted on the way out, because sign-in
  clears the session (`configure_sessions`).
- **Gzip** on HTML, CSS, JS and JSON, only above 1 KB, only when the client asks
  (`configure_compression`).
- **`TEST_MODE` is refused in production.** A production process that inherits
  the flag must fail to start, not open the app (`_test_mode_is_allowed`).
- **A 401 sends the browser to `/unauthorised`**, but never from that page
  itself, or it reloads forever (`src/react/services/api.ts`).
- **`428`-style refusals with plain strings.** Error bodies are `{"error": "…"}`
  and several screens show the text as typed, so the wording is user-facing.
- **A Book without an ISBN is refused**, because storage keys rows on it. That
  includes the constant `TEST_ISBN`.
- **CSV export guards against formula injection** (`_safe_csv_cell`) and starts
  with a UTF-8 BOM.
- **A placeholder cover is not a cover.** The check is on the bytes, not the
  host, and a real cover on a placeholder host is kept.

## Order of work

1. **Scaffold.** sbt build, three modules, Flyway baseline, OpenAPI snapshot of
   the current API. Exit: `sbt test` is green with one placeholder test, and the
   snapshot is committed.
2. **`shared`.** Port the pure rules with their pytest cases translated to
   MUnit. Exit: the new tests cover the same cases as the old ones, and the e2e
   suite still runs against Flask unchanged.
3. **Storage.** Repositories over the existing schema. Exit: a read-only diff
   script shows identical Books, Readings and Reading List rows for the same
   reader.
4. **Reading, Catalogue, Reading List, auth.** The core loop. Exit: the
   Playwright suite passes against the new server for those pages.
5. **Frontend shell**, then Books, Add a Book and Book Detail on the reused CSS.
   Exit: the same screenshots pass, or the differences are named and accepted.
6. **The rest of the pages**: History, Dashboard, Author, Publisher, Series,
   import and export, cover jobs.
7. **Recommendations, then MCP.** Exit: one question to Gemini answers from the
   new storage.
8. **Cut over**, then delete Flask. Keep one release where both can serve, so a
   rollback is a DNS or service switch, not a restore.

## Testing

- **Unit:** MUnit for `shared`, and for the server's pure functions. Translate
  the existing pytest cases rather than inventing new ones; they are the
  specification.
- **Endpoint:** Tapir's stub backend, plus one test per endpoint per error shape.
- **Frontend:** Scala.js tests for pure view logic; the DOM tests are the weakest
  part of a Laminar port, so lean on Playwright instead.
- **Parity:** the diff of old and new responses, run on every CI build until the
  cutover.
- **E2E:** Playwright stays. It is the only check that covers the whole stack.

## Deployment

Render has no Scala runtime, so build a Docker image: `sbt assembly`, run the
JVM jar, serve the Scala.js bundle and the CSS from the same service.

Then keep the two-release rule from `DEPLOYMENT.md` for schema changes: a
migration lands while the previous instance is still serving, so a column is
added in one release and removed in the next.

## Risks

| Risk | Why it matters | Response |
| --- | --- | --- |
| API drift | The React client and the e2e suite depend on exact shapes | OpenAPI diff, then response parity |
| CSS drift | A UI rewrite drifts from the design language | Reuse the stylesheets; review with screenshots |
| Provider behaviour | Five providers, each with its own failure modes | Port whole, with its tests |
| Scala.js bundle size | The current SPA is about 240 KB gzipped | Measure early on a slow connection |
| Two languages, one team | A port that stalls leaves two half-apps | Port screen by screen behind one URL |
| MCP parity | fastmcp does OAuth discovery for free | Leave it on Python until the app has moved |

## Open questions

1. Does the new frontend keep the Material Web custom elements, or use a Scala
   component library? The CSS favours keeping them; the wrappers are the work.
2. Is the MCP service ported at all, or kept as a Python service against the same
   database permanently? ADR-0004 made it a separate service on purpose, and
   that independence survives the port.
3. Does the reading log stay one reader's, or become multi-reader? A port is the
   cheapest moment to change it, and the most expensive moment to get wrong.
4. Which Scala.js build tool: sbt alone, or Scala CLI for the web module?

## How long

About 17,000 lines of application code and 16,000 lines of tests across 34
endpoints and 15 screens. That is a rewrite measured in months for one person,
not a weekend. The CSS and the pure rules are what make it feasible; the
provider clients and the MCP service are what make it long.

Library versions in this document are names, not pins. Resolve them from Maven
Central when the build starts, and record the pins in `build.sbt`.

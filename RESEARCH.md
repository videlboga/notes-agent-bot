# RESEARCH.md

Research for the task "Agent tool-calling skills: URL fetch, background media, structured answers"
in the `notes-agent-bot` project. This document is the source of truth for the PM/engineer/QA steps.

## Stack

- **Language/runtime:** Python 3. The bot (`notes-agent-bot`) targets Python 3.11
  (`Dockerfile`: `FROM python:3.11-slim`). `core_api` (cyberkitty119) targets Python 3.10
  (`Dockerfile.api`: `FROM python:3.10-slim`). New code must be compatible with **both 3.10 and 3.11**
  (use `from __future__ import annotations`, `X | Y` only in typing contexts guarded by it, prefer
  `Optional[...]`/`dict[str, Any]` for runtime schemas).
- **Bot framework:** aiogram 3 (`aiogram>=3.0,<4.0` in `requirements.txt`). Bot uses
  `Router`, `Bot`, `Dispatcher`, `MemoryStorage`; handlers receive `config: Config` and
  `client: AgentClient` via aiogram workflow data (`dp["config"]`, `dp["client"]` in `main.py`).
- **Bot HTTP client:** `aiohttp>=3.9,<4.0` (used inside `agent_client.py` for all core_api calls).
  Do NOT switch the bot to httpx — keep aiohttp for consistency with `AgentClient._post/_get`.
- **core_api stack:** FastAPI 0.108.0 + uvicorn + SQLAlchemy 2.0 + pydantic 2.5 + PostgreSQL
  (pgvector). Agent runtime is a custom ReAct loop in
  `core_api/domains/agent/core/agent_runtime.py` (`AgentSession._call_agent`).
- **LLM tool calling:** Not native function-calling. The agent prompt
  (`core_api/domains/agent/core/prompts.py:build_system_prompt`) instructs the model to return
  JSON `{"response": str, "actions": [{"tool": name, "args": {...}, "comment": str}], "suggestions": [...]}`.
  `agent_runtime._call_agent` parses that JSON and dispatches each action via
  `resolve_tool(name)` → `tool.func(session, args)`. New tools are added to the `TOOLS` list and
  are automatically picked up by `get_tool_specs()` (which feeds the system prompt) and
  `TOOL_REGISTRY` (which `resolve_tool` consults). No router changes needed for new tools.
- **URL extraction library:** `trafilatura` (chosen after testing — see Engineering Notes).
  Verified installable on Python 3.10 and 3.11 (pure-python wheel `trafilatura-2.1.0-py3-none-any.whl`
  + binary `lxml` wheels available for both). Already installed and working in the cyberkitty119
  `.venv`: `trafilatura.extract(html)` returns clean article text; `trafilatura.extract_metadata(html)`
  returns `.title`, `.sitename`, `.hostname`, `.url`, `.date`, `.author`. `httpx` (already a dependency,
  pinned `httpx==0.27.0` in `requirements/base.txt`) is used for the async HTTP fetch.
- **Build/test commands:**
  - Bot tests (this worktree): `/home/cyberkitty/Projects/Cyberkitty119/.venv/bin/python -m pytest -q`
    (project uses `conftest.py` with an aiogram stub so tests run without aiogram installed).
    Currently 18 tests pass.
  - core_api tests (cyberkitty119 repo): `cd /home/cyberkitty/Projects/Cyberkitty119 && .venv/bin/python -m pytest tests/ -q --ignore=tests/test_beta_mode.py`
    (pre-existing DB-dependent errors in `test_job_queue_db.py`/`test_fail_job_sanitize.py` are
    unrelated — they fail on SQLite/JSONB incompatibility, not on agent code).
  - The engineering gate for THIS worktree runs the bot's own `tests/` only.

## Architecture

### Repository layout (two repos involved)

This worktree (`notes-agent-bot`) is a SEPARATE git repo from `cyberkitty119`. Confirmed:
- Worktree root: `/home/cyberkitty/.control-room/worktrees/notes-agent-bot/run_a73da321`
  (branch `agent/run_a73da321`, 13 tracked files, base commit `6e6cfb0`).
- cyberkitty119 lives at `/home/cyberkitty/Projects/Cyberkitty119` (separate repo,
  `origin = https://github.com/videlboga/cyberkitty119.git`, branch `main` at `567799f`).

**Critical implication:** Tasks 1 & 2 (new `fetch_url` and `answer_question` tools) edit files in the
**cyberkitty119** repo (`core_api/domains/agent/core/tools.py`, `prompts.py`), NOT in this worktree.
Tasks 3 & 4 (background media, URL routing) edit files in **this** worktree
(`notes_agent_bot/handlers.py`, `agent_client.py`). The engineer must edit both repos. Confirm with
the PM which repo each commit lands in; the gate for this worktree only runs the bot tests, so
core_api tool changes must be validated by running the cyberkitty119 test suite separately.

### This worktree (notes-agent-bot) — key files

- `handlers.py` — aiogram router with 3 content paths:
  - `text_handler` (line 67): plain text → `client.chat()` → `/agent/chat`. **URLs already flow
    through here unchanged** — no client-side URL regex routing exists or is needed (Task 4 is
    satisfied by adding `fetch_url` to the agent's tools so the agent decides; the bot's
    `text_handler` needs NO change for URL routing, only a test asserting URL text reaches
    `/agent/chat` with the URL intact in the payload).
  - `file_handler` (line 105): splits documents by suffix → text-file ingest / media ASR / binary metadata.
  - `media_handler` (line 143) + `_voice_handler` (line 215): voice/audio/video → download to
    `_MEDIA_DIR` (`/app/media`, a bind-mount shared with the ASR worker) → `client.ingest_media()`
    → **blocking poll loop** (`while elapsed < _POLL_TIMEOUT` at line 283, `_POLL_TIMEOUT=600` at
    line 33, `_POLL_INTERVAL=2.5` at line 32). This blocks the handler for up to 10 min — Task 3
    replaces this with fire-and-forget + background `asyncio.create_task` polling.
- `agent_client.py` — `AgentClient` with `chat()`, `ingest()`, `ingest_media()`, `get_job_status()`.
  All use `aiohttp.ClientSession` with 60s (POST) / 30s (GET) timeouts. For background polling the
  existing `get_job_status()` is reused; no new client method is strictly required, but a
  `bot.send_message` path is needed (see Task 3 notes).
- `config.py` — frozen dataclass `Config(telegram_bot_token, core_api_base, default_model,
  log_level, max_file_size_mb)`.
- `main.py` — wires `Bot`, `Dispatcher`, injects `config`/`client` into workflow data.
- `conftest.py` — registers a minimal aiogram stub in `sys.modules` when real aiogram is absent, so
  tests import `handlers`/`agent_client` without aiogram installed. Tests use `MagicMock`+`AsyncMock`
  for aiogram `Message`/`Bot` objects.
- `tests/test_notes_agent_bot.py` — 18 tests covering config, `AgentClient` payload construction,
  handler routing, and the **current blocking** ASR polling loop (`test_voice_polling_completes_and_reports_transcript`,
  `test_voice_polling_reports_failure`, `test_voice_submit_failure_does_not_poll`,
  `test_voice_caption_is_sent_as_separate_chat`). These will need updating for Task 3.

### cyberkitty119 core_api — key files (for Tasks 1 & 2)

- `core_api/domains/agent/core/tools.py` (1602 lines):
  - `ToolResult` dataclass (line 53): `message: str, details: Optional[dict], suggestion: Optional[str], status: Optional[str]`.
  - `AgentTool` dataclass (line 62): `name, description, args_schema: dict, func, requires_note: bool=False`.
  - `_with_session` decorator (line 111): wraps `func(session, db, args)` — creates/closes a
    `SessionLocal()` DB session; awaits if coroutine. New tools MUST use `@_with_session`.
  - `_maybe_await` (line 137): awaits if awaitable, else returns — use for `IndexService().add(...)`
    which may be sync or async in tests.
  - `_generate_answer_for_query` (line 284): takes `(query, notes: list[dict])`, calls
    `call_agent_llm_with_retry` with a system prompt demanding JSON `{summary, highlights}`,
    parses/normalizes, returns `{"summary": str|None, "highlights": [{note_id, insight}]}` or None.
    **This is the logic to reuse for `answer_question`** (Task 2 says "вынести логику из
    `_tool_search_notes`"). Currently `_tool_search_notes` (line 800) inlines the search+summarize
    pipeline: `IndexService().search()` → active-note biasing → build `notes_payload` →
    `_generate_answer_for_query()` → format `parts` with summary/highlights/note_links →
    `ToolResult(message=..., details={"note_links": [...]})`.
  - `TOOLS` list (line 1526): 8 tools (`open_note, create_note, save_note, update_note_text,
    add_tags, remove_tags, set_status, search_notes`). New tools appended here.
  - `TOOL_REGISTRY` (line 1582) and `get_tool_specs()` (line 1585) are derived from `TOOLS`
    automatically — no separate registration needed.
  - Helpers available: `_coerce_tags`, `_coerce_links`, `_shorten`, `_note_preview`,
    `format_note_saved_message`, `_build_miniapp_note_link`.
- `core_api/domains/agent/core/prompts.py` — `build_system_prompt(tool_specs)` (line 10). The
  system prompt currently says "для вопросов используй `search_notes`" (line 32-33). Task 2 requires
  updating it to prefer `answer_question` for questions.
- `core_api/domains/agent/core/agent_runtime.py` — `AgentSession._call_agent` (line 189) runs the
  ReAct loop: builds prompt → LLM → parse JSON → for each action `resolve_tool` → `_invoke_tool` →
  collect `tool_results`. Special-cases `update_note_text` (line 268) and forces `search_notes` for
  question-like queries with no active note (line 383). **For `answer_question` to be preferred,
  the prompt change is the primary lever**; the runtime's forced-search fallback (line 383-395)
  hardcodes `search_notes` and may need a one-line tweak to use `answer_question` instead, but that
  is optional for MVP (the prompt can route the model there first).
- `transkribator_modules/db/database.py`:
  - `NoteService.create_note` (line 848): signature
    `(user, text, source="telegram", summary=None, type_hint=None, type_confidence=None,
    tags=None, links=None, drive_file_id=None, status=None, raw_link=None, draft_title=None,
    draft_md=None, meta=None, create_version=False, group_ids=None) -> Note`.
    `source` is a free-form `String` column (no enum) — `source="link"` is valid.
    `raw_link` stores the original URL. `links` is a JSON dict (e.g. `{"source_url": url}`).
  - `NoteService.get_note` (line 900), `update_note_metadata` (line 908).
  - `UserService.get_user_by_id` — used to resolve the user from `session.user_db_id`.
- `transkribator_modules/search/index.py` — `IndexService` (line 178): `async add(note_id, user_id,
  text, *, summary, type_hint, tags, links)` and `async search(user_id, query, k)`. After creating a
  note from a URL, call `IndexService().add(...)` (via `_maybe_await`) so it's searchable.
- `core_api/api/v1/agent.py` — `/agent/chat` (line 47) and `/agent/ingest` (line 116) endpoints.
  Response model `AgentMessageResponse(text, tool_results, suggestions)`.
- `core_api/api/v1/ingest.py` — `/ingest/media` (line 36) and `/ingest/job/{job_id}` (line 56).
  `JobStatusResponse` fields: `id, status, progress, error, stage, stage_label, stage_progress,
  result_transcript, note_id`.

## Acceptance Criteria

### Task 1 — `fetch_url` tool (cyberkitty119 `tools.py`)

1. A new `AgentTool` named `fetch_url` exists in the `TOOLS` list with
   `args_schema={"url": "str", "save_as_note": "bool|optional"}`.
2. `fetch_url` downloads the page via `httpx.AsyncClient` (async, with a timeout — recommend
   `httpx.AsyncClient(timeout=20.0, follow_redirects=True)`), then extracts readable text with
   `trafilatura.extract(html_text, include_comments=False, include_tables=False)` and pulls the
   title via `trafilatura.extract_metadata(html_text).title` (fall back to a `<title>` regex if
   metadata is None).
3. When `save_as_note` is true OR omitted (default true), it creates a note via
   `NoteService.create_note(user=user, text=extracted_text, source="link", summary=title,
   tags=["url"], raw_link=url, links={"source_url": url}, type_hint="link")` and indexes it via
   `IndexService().add(note.id, session.user_db_id, note.text, summary=note.summary, type_hint="link")`.
   The new note becomes the active note (`session.set_active_note(note, links=...)`).
4. Returns a `ToolResult` with `message` containing a short summary (title + first ~160 chars of
   text + `note_id`) and `details={"note_id": note.id, "url": url, "title": title}`.
5. On fetch failure (non-200, network error, empty extraction), returns
   `ToolResult(message="Не удалось загрузить страницу: <reason>", status="error")` WITHOUT creating
   a note.
6. The tool is decorated with `@_with_session` and resolves the user via
   `UserService(db).get_user_by_id(session.user_db_id)` (return an error `ToolResult` if the user
   is missing), mirroring `_tool_create_note` (line 1488).
7. **Tests** (in cyberkitty119 `tests/`, e.g. `tests/test_fetch_url_tool.py`): mock `httpx.AsyncClient`
   to return a fixed HTML fixture; mock `NoteService.create_note` and `IndexService().add`; assert
   a note is created with `source="link"`, `tags=["url"]`, `raw_link=url`, and the returned
   `ToolResult.details["note_id"]` matches. Include a failure-path test (HTTP 404 → no note created,
   `status="error"`).

### Task 2 — `answer_question` tool (cyberkitty119 `tools.py` + `prompts.py`)

1. A new `AgentTool` named `answer_question` exists in `TOOLS` with
   `args_schema={"query": "str", "k": "int|optional"}`.
2. The search+summarize logic is extracted from `_tool_search_notes` into a reusable helper, e.g.
   `async def _search_and_summarize(session, db, query, k=3) -> tuple[list[dict], Optional[dict], list[dict]]`
   returning `(notes_payload, summary_payload, link_entries)`. Both `_tool_search_notes` and
   `_tool_answer_question` call this helper (DRY — no duplicated search/bias/format code).
3. `answer_question` returns a structured `ToolResult` whose `message` contains the summary +
   highlights + note links (same formatting as the current `search_notes` output), and whose
   `details` contains `{"summary": ..., "highlights": [...], "note_links": [...]}`.
4. `prompts.py:build_system_prompt` is updated: replace/extend the rule "используй `search_notes`"
   (line 32-33) so that **for user questions the model prefers `answer_question`** (which returns the
   structured summary+highlights), while `search_notes` remains available for plain listing/retrieval.
5. **Tests** (cyberkitty119 `tests/`, e.g. `tests/test_answer_question_tool.py`): mock
   `IndexService().search` to return fixture notes; mock `call_agent_llm_with_retry` to return a
   JSON `{summary, highlights}`; assert the `ToolResult.details` has `summary`, `highlights` (with
   `note_id` + `insight`), and `note_links`.

### Task 3 — Background media processing (this worktree `handlers.py`)

1. `_voice_handler` no longer blocks the caller. After downloading the file and successfully
   submitting via `client.ingest_media()`, it immediately replies
   `"🎙 Принял, обрабатываю в фоне"` (or equivalent) and returns.
2. A background task (`asyncio.create_task`) polls `client.get_job_status(job_id)` on the
   `_POLL_INTERVAL`/`_POLL_TIMEOUT` cadence. On completion it sends the result to the user via
   `message.bot.send_message(chat_id=user.id, text=...)` with the transcript + `note_id` (same
   formatting as the current completed branch). On failure/timeout it sends a diagnostic message.
3. The background task must hold a strong reference (store it on a module-level set or on the
   `bot`/`client` object) so it isn't garbage-collected mid-flight, and must swallow/log its own
   exceptions to avoid "Task exception was never retrieved" warnings.
4. The caption-as-separate-chat behavior (current lines 249-257) is preserved.
5. The submit-failure path (no `job_id`, `success=False`) still replies inline with the error and
   does NOT spawn a background task.
6. **Tests** (`tests/test_notes_agent_bot.py`): update/replace the existing voice tests:
   - Assert `client.ingest_media` is awaited and the handler returns promptly (the reply is the
     "accepted in background" message, NOT the final transcript).
   - Assert a background task was created (`asyncio.create_task` mocked or the task tracked) and
     that when the job completes, `bot.send_message` is called with the transcript + `note_id`.
   - Assert on failure `bot.send_message` is called with the error text.
   - Assert submit-failure still replies inline and spawns no background task.

### Task 4 — URL routing (this worktree `handlers.py`)

1. NO client-side URL heuristic is added. `text_handler` continues to send all text (including URLs)
   to `/agent/chat` unchanged.
2. The agent routes URLs because `fetch_url` is now in its tool list (Task 1). The bot requires no
   new code for this beyond what Task 3/1 deliver.
3. **Test** (`tests/test_notes_agent_bot.py`): a test that sends a message containing a URL
   (`"https://example.com/article"`) through `text_handler` and asserts `client.chat` is called
   with the URL present unchanged in the `text` field of the payload (i.e. the bot does not strip or
   transform URLs). This codifies the "no client-side heuristic" contract.

## Engineering Notes

### Library choice for URL extraction (approaches tried)

I tested three extraction options before settling on `trafilatura`:

1. **trafilatura** (CHOSEN): Installed cleanly into the cyberkitty119 `.venv` (Python 3.14); pure-python
   wheel `trafilatura-2.1.0-py3-none-any.whl` downloads for Python 3.10 and 3.11 too. Verified
   `trafilatura.extract(html)` returns clean article text and `extract_metadata(html)` returns
   `.title/.sitename/.hostname/.url/.date/.author`. Pulls in `courlan, htmldate, justext, lxml,
   lxml_html_clean, babel, dateparser, ...` — all available as wheels for cp310/cp311. **This is the
   task's first-listed option and it works.**
2. **readability-lxml**: also pip-installable (`readability_lxml-0.8.4.1`), depends on `lxml` +
   `cssselect` + `chardet`. Lighter than trafilatura but gives less metadata (no sitename/date).
   Viable fallback if trafilatura proves too heavy, but trafilatura is preferred per the task spec.
3. **beautifulsoup4 + lxml**: available, but requires hand-written boilerplate extraction.
   Rejected as more code for worse results than trafilatura.
4. **stdlib regex fallback** (no dependency): tested — `re.sub(r'<[^>]+>', ' ', html)` produces
   noisy text with nav/script cruft. Keep as a LAST-resort fallback inside `fetch_url` only if
   `trafilatura.extract` returns None (e.g. non-HTML content), so the tool degrades gracefully
   rather than failing.

**Decision:** Add `trafilatura>=1.12` to `requirements/base.txt` (cyberkitty119) so it's available to
`core_api`. Import it lazily inside `_tool_fetch_url` (`try: import trafilatura except ImportError:
trafilatura = None`) and fall back to stdlib regex extraction if missing — this keeps the tool
functional even in minimal/test environments where trafilatura isn't installed (tests mock httpx
anyway, so the import guard keeps collection robust).

### httpx is already a core_api dependency

`httpx==0.27.0` is pinned in `requirements/base.txt` and already used in
`transkribator_modules/utils/large_file_downloader.py` and `transkribator_modules/search/embeddings.py`.
No new HTTP dependency is needed for `fetch_url` — use `httpx.AsyncClient`. Do NOT add `aiohttp` to
core_api for this; the bot uses aiohttp, core_api uses httpx.

### Two-repo edit boundary

- Tasks 1 & 2 → edit `/home/cyberkitty/Projects/Cyberkitty119/core_api/domains/agent/core/tools.py`
  and `.../prompts.py`, plus add tests under `/home/cyberkitty/Projects/Cyberkitty119/tests/`.
  Add `trafilatura>=1.12` to `/home/cyberkitty/Projects/Cyberkitty119/requirements/base.txt`.
- Tasks 3 & 4 → edit `/home/cyberkitty/.control-room/worktrees/notes-agent-bot/run_a73da321/handlers.py`
  and its `tests/test_notes_agent_bot.py`.
- The worktree's gate runs only the bot tests (`/home/cyberkitty/Projects/Cyberkitty119/.venv/bin/python -m pytest -q`
  in the worktree dir). core_api tool tests must be run in the cyberkitty119 repo:
  `cd /home/cyberkitty/Projects/Cyberkitty119 && .venv/bin/python -m pytest tests/test_fetch_url_tool.py tests/test_answer_question_tool.py -q`.
  Pre-existing DB-dependent failures in `test_job_queue_db.py`/`test_fail_job_sanitize.py` (SQLite
  vs JSONB) are unrelated and must NOT be "fixed" by the engineer — leave them alone.

### Do-not-touch list (from task)

`persistence.py`, `session_store.py`, `llm.py` (only if needed for retries). The new tools must not
modify these. `call_agent_llm_with_retry` (from `llm.py`) is already imported in `tools.py` (line 44)
and is reused as-is by the extracted `_search_and_summarize` helper.

### AgentTool.func signature & session lifecycle

`AgentTool.func` is called as `tool.func(session, args)` by `_execute_tool` (agent_runtime line 450).
`_with_session` adapts a `(session, db, args)` function to `(session, args)` by creating/closing a
`SessionLocal()`. New tools must follow this exact pattern (see `_tool_create_note` at line 1488 and
`_tool_search_notes` at line 800 as templates). `requires_note=False` for both new tools
(`fetch_url` and `answer_question` don't need a pre-existing active note).

### Background task safety (Task 3)

- Use `asyncio.create_task(coro)` and keep a reference in a module-level `set` (e.g.
  `_BACKGROUND_JOBS: set[asyncio.Task] = set()`; add the task, `task.add_done_callback(_BACKGROUND_JOBS.discard)`).
  Without a strong ref, the task can be GC'd before completion.
- The background task must do its own `try/except` with `logger.exception` so failures surface in
  logs and don't raise "Task exception was never retrieved".
- `message.bot.send_message(chat_id, text)` is the aiogram 3 API (confirmed via
  `python-telegram-bot` usage in core_api is a DIFFERENT library — the bot here is aiogram 3, where
  `Bot.send_message(chat_id, text)` is the correct call). In tests, `message.bot` is a `MagicMock`
  so `bot.send_message = AsyncMock(...)` works.
- The current `_voice_handler` edits a status `Message` (`status_msg.edit_text`) during polling.
  In the background model, prefer `bot.send_message` for the final result (a fresh message) rather
  than editing the original "accepted" message — simpler and avoids edit-rate-limit issues. The
  "accepted" reply can still be `message.answer(...)`.

### Test environment constraints

- The bot's `conftest.py` stubs aiogram when it's absent. Tests use `MagicMock`/`AsyncMock` and
  call handlers directly — no real aiogram/Telegram needed. New tests must follow this pattern.
- `pytest.ini` in the worktree is NOT present; the worktree relies on `conftest.py` +
  `pytest-asyncio` (async tests use `@pytest.mark.asyncio`). The cyberkitty119 `pytest.ini` sets
  `asyncio_mode = auto` and `testpaths = tests`.
- For core_api tool tests, `IndexService` and `call_agent_llm_with_retry` must be mocked
  (`unittest.mock.patch`) because they hit PostgreSQL/the LLM API. `SessionLocal` must be patched
  or the `_with_session` decorator's `db = SessionLocal()` will try to connect. Pattern: patch
  `tools.SessionLocal` to return a `MagicMock()`, and patch `tools.NoteService`/`tools.UserService`/
  `tools.IndexService` as needed.

### What I verified by actually running

- Bot test suite: 18/18 pass with the cyberkitty119 `.venv` python.
- `trafilatura.extract` + `extract_metadata` produce correct title + body from HTML fixtures.
- `trafilatura` and all its deps download as wheels for Python 3.10 and 3.11 (Docker targets).
- `httpx` is already installed (`0.28.1` in `.venv`, pinned `0.27.0` in requirements).
- `NoteService.create_note` accepts `source="link"`, `raw_link=url`, `links={...}`, `tags=[...]`.
- The bot's `text_handler` already forwards URLs to `/agent/chat` with no transformation — Task 4
  needs only a regression test, no handler change.
- `agent_runtime._call_agent` hardcodes a `search_notes` fallback for question-like queries
  (line 383-395); this is optional to change for MVP since the prompt update (Task 2.4) is the
  primary routing lever, but the engineer MAY update the fallback to call `answer_question` for
  consistency.
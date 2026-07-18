"""Tests for Notes Agent Bot: agent_client, handlers routing, config, ASR polling.

Uses monkeypatching of aiohttp sessions and aiogram message objects to avoid network
and real Telegram calls. Focused on the logic introduced by the agent-endpoint rework.
"""

import asyncio
import types as pytypes
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import agent_client
import config
import handlers


# ---------------------------------------------------------------------------
# config
# ---------------------------------------------------------------------------

def test_config_loads_defaults(monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.setenv("CORE_API_BASE", "http://bot-v2-core-api:8000")
    monkeypatch.setenv("LOG_LEVEL", "INFO")
    monkeypatch.setenv("MAX_FILE_SIZE_MB", "20")
    cfg = config.load_config()
    assert cfg.telegram_bot_token == ""
    assert cfg.core_api_base == "http://bot-v2-core-api:8000"
    assert cfg.max_file_size_mb == 20
    # No postgres fields exist on the dataclass
    assert not hasattr(cfg, "bot_token")
    assert not hasattr(cfg, "database_url")
    assert not hasattr(cfg, "postgres_host")


def test_config_reads_env(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setenv("CORE_API_BASE", "http://example:8000")
    monkeypatch.setenv("DEFAULT_MODEL", "glm-5.2")
    monkeypatch.setenv("MAX_FILE_SIZE_MB", "5")
    cfg = config.load_config()
    assert cfg.telegram_bot_token == "123:abc"
    assert cfg.default_model == "glm-5.2"
    assert cfg.max_file_size_mb == 5


# ---------------------------------------------------------------------------
# agent_client
# ---------------------------------------------------------------------------

class _FakeResp:
    def __init__(self, status, body):
        self.status = status
        self._body = body

    async def json(self):
        return self._body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class _FakeSession:
    def __init__(self, resp):
        self._resp = resp
        self.last_url = None
        self.last_json = None
        self.method = None

    def post(self, url, json=None, timeout=None):
        self.method = "post"
        self.last_url = url
        self.last_json = json
        return self._resp

    def get(self, url, timeout=None):
        self.method = "get"
        self.last_url = url
        return self._resp

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


@pytest.mark.asyncio
async def test_chat_builds_correct_payload_and_url():
    resp = _FakeResp(200, {"text": "ok", "tool_results": [], "suggestions": []})
    sess = _FakeSession(resp)
    with patch.object(agent_client.aiohttp, "ClientSession", return_value=sess):
        client = agent_client.AgentClient("http://core:8000/")
        out = await client.chat(telegram_id=42, text="hi", username="u", first_name="N")
    assert sess.last_url == "http://core:8000/api/v1/agent/chat"
    assert sess.last_json == {"telegram_id": 42, "text": "hi", "username": "u", "first_name": "N"}
    assert out["text"] == "ok"


@pytest.mark.asyncio
async def test_ingest_media_builds_correct_payload():
    resp = _FakeResp(200, {"success": True, "job_id": 7})
    sess = _FakeSession(resp)
    with patch.object(agent_client.aiohttp, "ClientSession", return_value=sess):
        client = agent_client.AgentClient("http://core:8000")
        out = await client.ingest_media(telegram_id=1, file_id="fid", audio_path="/app/media/a.ogg",
                                        message_id=99)
    assert sess.last_url == "http://core:8000/api/v1/ingest/media"
    assert sess.last_json == {
        "telegram_id": 1, "file_id": "fid", "audio_path": "/app/media/a.ogg", "message_id": 99,
    }
    assert out["job_id"] == 7


@pytest.mark.asyncio
async def test_ingest_media_omits_message_id_when_none():
    resp = _FakeResp(200, {"success": True, "job_id": 1})
    sess = _FakeSession(resp)
    with patch.object(agent_client.aiohttp, "ClientSession", return_value=sess):
        client = agent_client.AgentClient("http://core:8000")
        await client.ingest_media(telegram_id=1, file_id="fid", audio_path="/app/media/a.ogg")
    assert "message_id" not in sess.last_json


@pytest.mark.asyncio
async def test_get_job_status_url():
    resp = _FakeResp(200, {"id": 5, "status": "completed", "progress": 1.0, "note_id": 12})
    sess = _FakeSession(resp)
    with patch.object(agent_client.aiohttp, "ClientSession", return_value=sess):
        client = agent_client.AgentClient("http://core:8000")
        out = await client.get_job_status(5)
    assert sess.last_url == "http://core:8000/api/v1/ingest/job/5"
    assert out["status"] == "completed"
    assert out["note_id"] == 12


@pytest.mark.asyncio
async def test_post_handles_4xx():
    resp = _FakeResp(500, {"detail": "boom"})
    sess = _FakeSession(resp)
    with patch.object(agent_client.aiohttp, "ClientSession", return_value=sess):
        client = agent_client.AgentClient("http://core:8000")
        out = await client.chat(telegram_id=1, text="x")
    assert "Ошибка" in out["text"]


# ---------------------------------------------------------------------------
# handlers: routing helpers
# ---------------------------------------------------------------------------

def test_text_file_extension_set_covers_required():
    required = {".txt", ".md", ".py", ".json", ".yaml", ".csv", ".log", ".sql"}
    assert required.issubset(handlers._TEXT_FILE_EXTENSIONS)


def test_audio_extension_set_covers_ogg_mp3():
    assert ".ogg" in handlers._AUDIO_FILE_EXTENSIONS
    assert ".mp3" in handlers._AUDIO_FILE_EXTENSIONS


def test_format_response_with_suggestions():
    out = handlers._format_response({"text": "привет", "suggestions": ["a", "b"]})
    assert "привет" in out
    assert "💡" in out
    assert "• a" in out


def test_format_response_empty():
    out = handlers._format_response({})
    assert out  # non-empty fallback


def test_is_audio_mime():
    assert handlers._is_audio_mime("audio/ogg")
    assert handlers._is_audio_mime("video/mp4")
    assert not handlers._is_audio_mime("text/plain")
    assert not handlers._is_audio_mime(None)


# ---------------------------------------------------------------------------
# handlers: file routing decision (document suffix -> path)
# ---------------------------------------------------------------------------

def _make_user():
    u = MagicMock()
    u.id = 123
    u.username = "un"
    u.first_name = "F"
    u.last_name = "L"
    return u


def _make_doc(file_name, mime_type=None, file_size=100):
    doc = MagicMock()
    doc.file_name = file_name
    doc.mime_type = mime_type
    doc.file_size = file_size
    doc.file_id = "fid1234567890"
    return doc


@pytest.mark.asyncio
async def test_text_document_routes_to_ingest():
    """A .txt document should call client.ingest with kind=file and file contents."""
    doc = _make_doc("note.txt", "text/plain")
    msg = MagicMock()
    msg.document = doc
    msg.text = None
    msg.caption = "cap"
    msg.from_user = _make_user()
    msg.message_id = 1
    msg.answer = AsyncMock()

    # Let the handler create its own tempdir; fake_download writes the real
    # contents to whatever destination path the handler chose.
    async def fake_download(file_obj, destination):
        handlers.Path(str(destination)).write_text("содержимое файла", encoding="utf-8")
    msg.bot = MagicMock()
    msg.bot.download = AsyncMock(side_effect=fake_download)

    client = MagicMock()
    client.ingest = AsyncMock(return_value={"text": "saved", "tool_results": [], "suggestions": []})
    cfg = MagicMock()
    cfg.max_file_size_mb = 20

    await handlers._text_file_handler(msg, cfg, client, file_obj=doc,
                                       file_name="note.txt", mime_type="text/plain",
                                       caption="cap")

    payload = client.ingest.call_args.kwargs["payload"]
    assert payload["kind"] == "file"
    assert payload["filename"] == "note.txt"
    assert payload["text"] == "содержимое файла"
    assert payload["caption"] == "cap"


@pytest.mark.asyncio
async def test_binary_document_routes_to_ingest_metadata_only():
    doc = _make_doc("image.png", "image/png")
    msg = MagicMock()
    msg.from_user = _make_user()
    msg.answer = AsyncMock()
    client = MagicMock()
    client.ingest = AsyncMock(return_value={"text": "ok", "tool_results": [], "suggestions": []})
    cfg = MagicMock()

    await handlers._binary_file_handler(msg, cfg, client, file_obj=doc,
                                        file_name="image.png", mime_type="image/png", caption=None)
    payload = client.ingest.call_args.kwargs["payload"]
    assert payload["kind"] == "file"
    assert "image.png" in payload["text"]
    assert payload.get("text", "").startswith("Получен файл:")


# ---------------------------------------------------------------------------
# handlers: ASR background polling (fire-and-forget)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_voice_handler_returns_immediately_with_accepted(monkeypatch):
    """The handler should reply 'accepted' and NOT block waiting for the job."""
    monkeypatch.setattr(handlers, "_POLL_INTERVAL", 0.01)
    monkeypatch.setattr(handlers, "_POLL_TIMEOUT", 5.0)

    import tempfile
    tmp = tempfile.mkdtemp()
    monkeypatch.setattr(handlers, "_MEDIA_DIR", handlers.Path(tmp))

    file_obj = MagicMock()
    file_obj.file_id = "abcdef1234567890"
    file_obj.file_size = 1000

    msg = MagicMock()
    msg.from_user = _make_user()
    msg.message_id = 55
    msg.caption = None
    msg.answer = AsyncMock()
    msg.bot.download = AsyncMock()

    client = MagicMock()
    client.ingest_media = AsyncMock(return_value={"success": True, "job_id": 9})
    client.get_job_status = AsyncMock(return_value={"status": "completed", "progress": 1.0,
                                                    "result_transcript": "test", "note_id": 1})
    cfg = MagicMock()
    cfg.max_file_size_mb = 20

    # Patch create_task to capture the background coroutine
    captured_tasks = []

    def _fake_create_task(coro, **kw):
        captured_tasks.append(coro)
        task = MagicMock()
        task.add_done_callback = MagicMock()
        return task

    with patch.object(asyncio, "create_task", _fake_create_task):
        await handlers._voice_handler(msg, cfg, client, file_obj=file_obj, file_name="voice.ogg")

    # Handler replied immediately with "accepted"
    reply_text = msg.answer.call_args.args[-1]
    assert "Принял" in reply_text

    # A background task was created
    assert len(captured_tasks) == 1


@pytest.mark.asyncio
async def test_voice_submit_failure_does_not_spawn_background(monkeypatch):
    """Submit failure should reply inline and NOT create a background task."""
    import tempfile
    tmp = tempfile.mkdtemp()
    monkeypatch.setattr(handlers, "_MEDIA_DIR", handlers.Path(tmp))

    file_obj = MagicMock()
    file_obj.file_id = "fid1234567890"
    file_obj.file_size = 500
    msg = MagicMock()
    msg.from_user = _make_user()
    msg.message_id = 1
    msg.caption = None
    msg.answer = AsyncMock()
    msg.bot.download = AsyncMock()

    client = MagicMock()
    client.ingest_media = AsyncMock(return_value={"success": False, "error": "queue full"})
    cfg = MagicMock()

    captured_tasks = []

    async def _fake_create_task(coro, **kw):
        captured_tasks.append(coro)
        task = MagicMock()
        task.add_done_callback = MagicMock()
        return task

    with patch.object(asyncio, "create_task", _fake_create_task):
        await handlers._voice_handler(msg, cfg, client, file_obj=file_obj, file_name="v.ogg")

    assert len(captured_tasks) == 0
    reply_text = msg.answer.call_args.args[-1]
    assert "queue full" in reply_text


@pytest.mark.asyncio
async def test_voice_caption_is_sent_as_separate_chat(monkeypatch):
    """When a voice message has a caption, it's sent as a separate /agent/chat note first."""
    import tempfile
    tmp = tempfile.mkdtemp()
    monkeypatch.setattr(handlers, "_MEDIA_DIR", handlers.Path(tmp))
    monkeypatch.setattr(handlers, "_POLL_INTERVAL", 0.01)
    monkeypatch.setattr(handlers, "_POLL_TIMEOUT", 5.0)

    file_obj = MagicMock()
    file_obj.file_id = "fid1234567890"
    file_obj.file_size = 500
    msg = MagicMock()
    msg.from_user = _make_user()
    msg.message_id = 1
    msg.caption = "важная подпись"
    msg.answer = AsyncMock()
    msg.bot.download = AsyncMock()

    client = MagicMock()
    client.chat = AsyncMock(return_value={"text": "ok", "tool_results": [], "suggestions": []})
    client.ingest_media = AsyncMock(return_value={"success": True, "job_id": 3})
    cfg = MagicMock()

    captured_tasks = []

    def _fake_create_task(coro, **kw):
        captured_tasks.append(coro)
        task = MagicMock()
        task.add_done_callback = MagicMock()
        return task

    with patch.object(asyncio, "create_task", _fake_create_task):
        await handlers._voice_handler(msg, cfg, client, file_obj=file_obj, file_name="v.ogg",
                                      caption="важная подпись")

    client.chat.assert_awaited_once()
    chat_kwargs = client.chat.call_args.kwargs
    assert "важная подпись" in chat_kwargs["text"]


@pytest.mark.asyncio
async def test_poll_asr_job_completed_sends_transcript(monkeypatch):
    """Background polling: completed job sends transcript + note_id via bot.send_message."""
    monkeypatch.setattr(handlers, "_POLL_INTERVAL", 0.01)
    monkeypatch.setattr(handlers, "_POLL_TIMEOUT", 5.0)

    client = MagicMock()
    client.get_job_status = AsyncMock(return_value={
        "status": "completed", "progress": 1.0,
        "result_transcript": "привет мир", "note_id": 33,
    })
    bot = MagicMock()
    bot.send_message = AsyncMock()

    await handlers._poll_asr_job(client, 9, 123, bot, handlers.logger)

    bot.send_message.assert_awaited_once()
    text = bot.send_message.call_args.args[-1]
    assert "привет мир" in text
    assert "#33" in text


@pytest.mark.asyncio
async def test_poll_asr_job_failed_sends_error(monkeypatch):
    """Background polling: failed job sends error message."""
    monkeypatch.setattr(handlers, "_POLL_INTERVAL", 0.01)
    monkeypatch.setattr(handlers, "_POLL_TIMEOUT", 5.0)

    client = MagicMock()
    client.get_job_status = AsyncMock(return_value={
        "status": "failed", "error": "no audio", "progress": 0.0,
    })
    bot = MagicMock()
    bot.send_message = AsyncMock()

    await handlers._poll_asr_job(client, 2, 123, bot, handlers.logger)

    bot.send_message.assert_awaited_once()
    text = bot.send_message.call_args.args[-1]
    assert "❌" in text
    assert "no audio" in text


@pytest.mark.asyncio
async def test_poll_asr_job_timeout_sends_timeout(monkeypatch):
    """Background polling: timeout sends timeout message."""
    monkeypatch.setattr(handlers, "_POLL_INTERVAL", 0.01)
    monkeypatch.setattr(handlers, "_POLL_TIMEOUT", 0.05)  # very short timeout

    client = MagicMock()
    # Always return "processing" so we never complete
    client.get_job_status = AsyncMock(return_value={
        "status": "processing", "progress": 0.5,
    })
    bot = MagicMock()
    bot.send_message = AsyncMock()

    await handlers._poll_asr_job(client, 1, 123, bot, handlers.logger)

    bot.send_message.assert_awaited_once()
    text = bot.send_message.call_args.args[-1]
    assert "⏱" in text or "Превышено" in text


# ---------------------------------------------------------------------------
# handlers: URL routing (Task 4 — no client-side heuristic)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_text_handler_passes_url_unchanged():
    """A message containing a URL should reach /agent/chat with the URL intact."""
    msg = MagicMock()
    msg.text = "https://example.com/article"
    msg.from_user = _make_user()
    msg.answer = AsyncMock()

    client = MagicMock()
    client.chat = AsyncMock(return_value={"text": "ok", "tool_results": [], "suggestions": []})
    cfg = MagicMock()

    await handlers.text_handler(msg, cfg, client)

    client.chat.assert_awaited_once()
    payload_text = client.chat.call_args.kwargs["text"]
    assert "https://example.com/article" in payload_text
    # The bot does NOT strip or transform URLs
    assert payload_text == "https://example.com/article"

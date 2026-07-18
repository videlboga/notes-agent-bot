"""Telegram message handlers for Notes Agent Bot.

Three content paths, no client-side heuristics — the agent routes notes vs. questions:

  text  -> POST /agent/chat            (agent decides note vs. answer)
  file  -> POST /agent/ingest          (text files: .txt/.md/.py/...)
  voice -> POST /ingest/media + polling (ASR: transcribe -> finalize_note -> deliver)
"""

import asyncio
import logging
from pathlib import Path

from aiogram import Router, types
from aiogram.types import Message

from agent_client import AgentClient
from config import Config

logger = logging.getLogger(__name__)
router = Router()

_TEXT_FILE_EXTENSIONS = {".txt", ".md", ".markdown", ".py", ".json", ".yaml", ".yml", ".csv", ".log", ".sql"}
_AUDIO_FILE_EXTENSIONS = {".ogg", ".mp3", ".m4a", ".wav", ".opus"}
_VIDEO_FILE_EXTENSIONS = {".mp4", ".mov", ".avi", ".mkv", ".webm"}

# Shared volume mounted from the cyberkitty119 worker host path.
# The ASR worker reads files from here, so we write downloads into it.
_MEDIA_DIR = Path("/app/media")

# ASR job polling
_POLL_INTERVAL = 2.5  # seconds
_POLL_TIMEOUT = 600  # 10 minutes upper bound for a single transcription
_PROGRESS_THROTTLE = 0.08  # only notify when progress advances by >= this fraction

# Background task tracking: holds strong references so tasks aren't GC'd mid-flight.
_BACKGROUND_JOBS: set[asyncio.Task] = set()


def _user_name(user: types.User) -> tuple[str | None, str | None, str | None]:
    return user.username, user.first_name, user.last_name


def _format_response(resp: dict) -> str:
    text = resp.get("text", "")
    suggestions = resp.get("suggestions", [])
    if suggestions:
        text += "\n\n💡 Может быть полезно:\n" + "\n".join(f"• {s}" for s in suggestions[:5])
    return text or "Я получил сообщение, но ответ пуст."


@router.message(lambda msg: msg.text and msg.text.startswith("/"))
async def cmd_handler(message: Message, config: Config, client: AgentClient):
    if message.text == "/start":
        await message.answer(
            "Привет! Я агент-бот для заметок на базе cyberkitty119.\n\n"
            "Просто напиши мне текст, ссылку или пришли файл — я сохраню это в твои заметки "
            "и смогу отвечать на вопросы по ним.\n\n"
            "Примеры:\n"
            "• «Запиши: встреча в 15:00»\n"
            "• «Найди заметки про бюджет»\n"
            "• «Что я сохранил про Ивана?»\n\n"
            "Голосовые и аудио-файлы я транскрибирую и сохраняю как заметку."
        )
        return
    # All other commands are treated as agent requests
    await text_handler(message, config, client)


@router.message(lambda msg: bool(msg.text) and not msg.text.startswith("/"))
async def text_handler(message: Message, config: Config, client: AgentClient):
    """Text -> /agent/chat. The agent decides whether it's a note or a question."""
    username, first_name, last_name = _user_name(message.from_user)
    text = message.text or ""
    logger.info("text from telegram_id=%s len=%s", message.from_user.id, len(text))

    resp = await client.chat(
        telegram_id=message.from_user.id,
        text=text,
        username=username,
        first_name=first_name,
        last_name=last_name,
    )
    await message.answer(_format_response(resp))


@router.message(lambda msg: bool(msg.caption) and not bool(msg.text))
async def caption_handler(message: Message, config: Config, client: AgentClient):
    """Media with caption but no separate text: route caption as a text message via /agent/chat.

    The attached media itself is handled by file_handler/voice_handler in a separate update pass;
    here we only deal with the caption text.
    """
    username, first_name, last_name = _user_name(message.from_user)
    text = message.caption or ""
    logger.info("caption from telegram_id=%s len=%s", message.from_user.id, len(text))

    resp = await client.chat(
        telegram_id=message.from_user.id,
        text=text,
        username=username,
        first_name=first_name,
        last_name=last_name,
    )
    await message.answer(_format_response(resp))


@router.message(lambda msg: bool(msg.document))
async def file_handler(message: Message, config: Config, client: AgentClient):
    """Document handler. Splits into two paths:

    - text files (.txt/.md/.py/...) -> /agent/ingest with file contents
    - audio/video files            -> /ingest/media + ASR polling
    - anything else (binary/images) -> /agent/ingest as a file metadata note
    """
    user = message.from_user
    doc = message.document
    file_name = doc.file_name
    mime_type = doc.mime_type
    caption = message.caption

    max_size = config.max_file_size_mb * 1024 * 1024
    if doc.file_size and doc.file_size > max_size:
        await message.answer(f"Файл слишком большой (лимит {config.max_file_size_mb} МБ).")
        return

    suffix = (Path(file_name).suffix.lower() if file_name else "")
    logger.info("document from telegram_id=%s name=%s size=%s suffix=%s",
                user.id, file_name, doc.file_size, suffix)

    if suffix in _AUDIO_FILE_EXTENSIONS or suffix in _VIDEO_FILE_EXTENSIONS or _is_audio_mime(mime_type):
        await _voice_handler(message, config, client, file_obj=doc, file_name=file_name)
        return

    # Text-readable file -> read contents and ingest
    if suffix in _TEXT_FILE_EXTENSIONS:
        await _text_file_handler(message, config, client, file_obj=doc,
                                  file_name=file_name, mime_type=mime_type, caption=caption)
        return

    # Binary / image / unknown: ingest a metadata note without contents
    await _binary_file_handler(message, config, client, file_obj=doc,
                                file_name=file_name, mime_type=mime_type, caption=caption)


@router.message(lambda msg: bool(msg.voice) or bool(msg.audio) or bool(msg.video))
async def media_handler(message: Message, config: Config, client: AgentClient):
    """Voice / audio / video (non-document) messages -> ASR pipeline."""
    file_obj, file_name, mime_type, caption = _extract_media_info(message)
    if file_obj is None:
        await message.answer("Не удалось определить медиа-файл.")
        return

    max_size = config.max_file_size_mb * 1024 * 1024
    if file_obj.file_size and file_obj.file_size > max_size:
        await message.answer(f"Файл слишком большой (лимит {config.max_file_size_mb} МБ).")
        return

    await _voice_handler(message, config, client, file_obj=file_obj, file_name=file_name,
                         caption=caption)


async def _text_file_handler(message, config, client, file_obj, file_name, mime_type, caption):
    """Download a text file, read up to 8000 chars, POST /agent/ingest."""
    import tempfile

    with tempfile.TemporaryDirectory() as tmpdir:
        path = Path(tmpdir) / (file_name or "file")
        try:
            await message.bot.download(file_obj, destination=path)
        except Exception as e:
            logger.exception("download failed")
            await message.answer(f"Не удалось скачать файл: {e}")
            return

        try:
            content_text = path.read_text(encoding="utf-8", errors="replace")[:8000]
        except Exception as e:
            logger.warning("cannot read text file %s: %s", file_name, e)
            content_text = ""

    ingest_payload = {
        "kind": "file",
        "filename": file_name,
        "text": content_text,
    }
    if mime_type:
        ingest_payload["mime_type"] = mime_type
    if caption:
        ingest_payload["caption"] = caption

    resp = await client.ingest(telegram_id=message.from_user.id, payload=ingest_payload)
    await message.answer(_format_response(resp))


async def _binary_file_handler(message, config, client, file_obj, file_name, mime_type, caption):
    """Binary / image / unknown document -> /agent/ingest with a metadata-only note."""
    file_description = f"Получен файл: {file_name or 'без имени'}"
    if mime_type:
        file_description += f" (тип: {mime_type})"
    if caption:
        file_description += f"\nПодпись: {caption}"

    ingest_payload = {
        "kind": "file",
        "filename": file_name,
        "text": file_description,
    }
    if mime_type:
        ingest_payload["mime_type"] = mime_type
    if caption:
        ingest_payload["caption"] = caption

    resp = await client.ingest(telegram_id=message.from_user.id, payload=ingest_payload)
    await message.answer(_format_response(resp))


async def _voice_handler(message, config, client, file_obj, file_name, caption=None):
    """Download audio/video into the shared /app/media volume and submit to the ASR queue.

    Returns immediately with an "accepted" message; background polling delivers the
    final transcript via a separate message when the job completes.
    """
    user = message.from_user

    # Ensure the shared media dir exists (it's a bind-mount; create defensively).
    try:
        _MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    except Exception as e:
        logger.warning("cannot create %s: %s", _MEDIA_DIR, e)

    if not file_name:
        ext = ".ogg"
        if isinstance(file_obj, types.Audio):
            ext = Path(file_obj.file_name or "").suffix or ".mp3"
        elif isinstance(file_obj, types.Video):
            ext = Path(file_obj.file_name or "").suffix or ".mp4"
        file_name = f"{file_obj.file_id[-12:]}{ext}"

    audio_path = _MEDIA_DIR / file_name
    logger.info("voice from telegram_id=%s name=%s -> %s", user.id, file_name, audio_path)

    try:
        await message.bot.download(file_obj, destination=audio_path)
    except Exception as e:
        logger.exception("download failed")
        await message.answer(f"Не удалось скачать медиа: {e}")
        return

    # If the user attached a caption, send it as its own note via /agent/chat first.
    if caption:
        try:
            await client.chat(
                telegram_id=user.id,
                text=f"Подпись к голосовому сообщению ({file_name}): {caption}",
                username=user.username, first_name=user.first_name, last_name=user.last_name,
            )
        except Exception:
            logger.debug("caption ingest failed (non-fatal)", exc_info=True)

    submit = await client.ingest_media(
        telegram_id=user.id,
        file_id=file_obj.file_id,
        audio_path=str(audio_path),
        message_id=message.message_id,
    )

    if not submit.get("success", False):
        err = submit.get("error", "неизвестная ошибка")
        await message.answer(f"Не удалось поставить в очередь ASR: {err}")
        return

    job_id = submit.get("job_id")
    if not job_id:
        await message.answer("core_api не вернул job_id.")
        return

    logger.info("ASR job_id=%s queued for telegram_id=%s", job_id, user.id)

    # Reply immediately with an "accepted" message, then poll in background.
    await message.answer("🎙 Принял, обрабатываю в фоне")

    # Fire-and-forget background polling task
    task = asyncio.create_task(
        _poll_asr_job(
            client=client,
            job_id=job_id,
            chat_id=user.id,
            bot=message.bot,
            logger=logger,
        )
    )
    _BACKGROUND_JOBS.add(task)
    task.add_done_callback(_BACKGROUND_JOBS.discard)


async def _poll_asr_job(client, job_id: int, chat_id: int, bot, logger):
    """Background task: poll ASR job status and deliver result to the user."""
    try:
        elapsed = 0.0
        final = None
        while elapsed < _POLL_TIMEOUT:
            await asyncio.sleep(_POLL_INTERVAL)
            elapsed += _POLL_INTERVAL

            status = await client.get_job_status(job_id)
            job_status = status.get("status", "processing")

            if job_status == "completed":
                final = status
                break
            if job_status == "failed":
                final = status
                break

        if final is None:
            await bot.send_message(
                chat_id,
                "⏱ Превышено время ожидания транскрипции. Попробуй ещё раз.",
            )
            return

        if final.get("status") == "completed":
            transcript = (final.get("result_transcript") or "").strip()
            note_id = final.get("note_id")
            if transcript:
                text = f"✅ Распознал:\n\n{transcript}"
                if note_id:
                    text += f"\n\n📌 Заметка #{note_id}"
            else:
                text = "✅ Сохранено" + (f" (заметка #{note_id})" if note_id else "")
            await bot.send_message(chat_id, text)
        else:
            err = final.get("error", "неизвестная ошибка")
            await bot.send_message(chat_id, f"❌ Не удалось распознать: {err}")
    except Exception:
        logger.exception("Background ASR polling failed for job_id=%s", job_id)
        try:
            await bot.send_message(chat_id, "❌ Ошибка при обработке голосового сообщения.")
        except Exception:
            pass


def _extract_media_info(message: Message) -> tuple[types.File | None, str | None, str | None, str | None]:
    """Return (file_object, filename, mime_type, caption) for voice/audio/video."""
    if message.voice:
        vc = message.voice
        return vc, f"voice_{vc.file_id[-8:]}.ogg", vc.mime_type, message.caption
    if message.audio:
        aud = message.audio
        return aud, aud.file_name or f"audio_{aud.file_id[-8:]}.mp3", aud.mime_type, message.caption
    if message.video:
        vid = message.video
        return vid, vid.file_name or f"video_{vid.file_id[-8:]}.mp4", vid.mime_type, message.caption
    return None, None, None, None


def _is_audio_mime(mime_type: str | None) -> bool:
    if not mime_type:
        return False
    mt = mime_type.lower()
    return mt.startswith("audio/") or mt.startswith("video/")

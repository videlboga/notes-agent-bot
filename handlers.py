"""Telegram message handlers for Notes Agent Bot."""

import logging
import os
import re
import tempfile
from pathlib import Path

from aiogram import Router, types
from aiogram.types import Message

from agent_client import AgentClient
from config import Config

logger = logging.getLogger(__name__)
router = Router()

# Simple URL regex to detect links in text
URL_RE = re.compile(r"https?://[^\s\]\)<>]+", re.IGNORECASE)

_TEXT_FILE_EXTENSIONS = {".txt", ".md", ".markdown", ".py", ".json", ".yaml", ".yml", ".csv", ".log", ".sql"}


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
            "• «Что я сохранил про Ивана?»"
        )
        return
    # All other commands are treated as agent requests
    await text_handler(message, config, client)


@router.message(lambda msg: bool(msg.text) and not msg.text.startswith("/"))
async def text_handler(message: Message, config: Config, client: AgentClient):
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
    """Media with caption: forward caption as a note with context."""
    await text_handler(message, config, client)


@router.message(lambda msg: bool(msg.document) or bool(msg.photo) or bool(msg.video) or bool(msg.audio) or bool(msg.voice))
async def file_handler(message: Message, config: Config, client: AgentClient):
    user = message.from_user
    username, first_name, last_name = _user_name(user)

    file_obj, file_name, mime_type, caption = _extract_file_info(message)
    if file_obj is None:
        await message.answer("Не удалось определить файл.")
        return

    max_size = config.max_file_size_mb * 1024 * 1024
    if file_obj.file_size and file_obj.file_size > max_size:
        await message.answer(f"Файл слишком большой (лимит {config.max_file_size_mb} МБ).")
        return

    logger.info("file from telegram_id=%s name=%s size=%s", user.id, file_name, file_obj.file_size)

    with tempfile.TemporaryDirectory() as tmpdir:
        path = Path(tmpdir) / (file_name or "file")
        try:
            await message.bot.download(file_obj, destination=path)
        except Exception as e:
            logger.exception("download failed")
            await message.answer(f"Не удалось скачать файл: {e}")
            return

        content_text = ""
        if path.suffix.lower() in _TEXT_FILE_EXTENSIONS:
            try:
                content_text = path.read_text(encoding="utf-8", errors="replace")[:8000]
            except Exception as e:
                logger.warning("cannot read text file %s: %s", file_name, e)

        file_description = f"Получен файл: {file_name or 'без имени'}"
        if mime_type:
            file_description += f" (тип: {mime_type})"
        if caption:
            file_description += f"\nПодпись: {caption}"
        if content_text:
            file_description += f"\n\nСодержимое файла:\n{content_text}"

        # Try ingest endpoint first for structured ingestion; fallback to chat
        ingest_payload = {
            "kind": "file",
            "filename": file_name,
            "mime_type": mime_type,
            "caption": caption,
            "text": content_text,
        }
        resp = await client.ingest(
            telegram_id=user.id,
            payload=ingest_payload,
        )
        # If ingest returns empty/error-looking text, fall back to plain chat note
        if not resp.get("text") or "Ошибка" in resp.get("text", ""):
            resp = await client.chat(
                telegram_id=user.id,
                text=file_description,
                username=username,
                first_name=first_name,
                last_name=last_name,
            )

    await message.answer(_format_response(resp))


def _extract_file_info(message: Message) -> tuple[types.File | None, str | None, str | None, str | None]:
    """Return (file_object, filename, mime_type, caption) for the first attached file."""
    if message.document:
        doc = message.document
        return doc, doc.file_name, doc.mime_type, message.caption
    if message.photo:
        photo = message.photo[-1]  # largest
        return photo, f"photo_{photo.file_id[-8:]}.jpg", "image/jpeg", message.caption
    if message.video:
        vid = message.video
        return vid, vid.file_name or f"video_{vid.file_id[-8:]}.mp4", vid.mime_type, message.caption
    if message.audio:
        aud = message.audio
        return aud, aud.file_name or f"audio_{aud.file_id[-8:]}.mp3", aud.mime_type, message.caption
    if message.voice:
        vc = message.voice
        return vc, f"voice_{vc.file_id[-8:]}.ogg", vc.mime_type, message.caption
    return None, None, None, None

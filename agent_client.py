"""HTTP client for cyberkitty119 core_api agent endpoints."""

import logging
from typing import Any

import aiohttp

logger = logging.getLogger(__name__)


class AgentClient:
    def __init__(self, base_url: str, default_model: str | None = None):
        self.base_url = base_url.rstrip("/")
        self.default_model = default_model

    async def chat(self, telegram_id: int, text: str, username: str | None = None,
                   first_name: str | None = None, last_name: str | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "telegram_id": telegram_id,
            "text": text,
        }
        if username:
            payload["username"] = username
        if first_name:
            payload["first_name"] = first_name
        if last_name:
            payload["last_name"] = last_name

        url = f"{self.base_url}/api/v1/agent/chat"
        logger.debug("POST %s for telegram_id=%s", url, telegram_id)
        return await self._post(url, payload)

    async def ingest(self, telegram_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        url = f"{self.base_url}/api/v1/agent/ingest"
        logger.debug("POST %s for telegram_id=%s", url, telegram_id)
        return await self._post(url, {
            "telegram_id": telegram_id,
            "payload": payload,
        })

    async def ingest_media(self, telegram_id: int, file_id: str, audio_path: str,
                           message_id: int | None = None) -> dict[str, Any]:
        """Submit a media file to the ASR queue. Returns {success, job_id, error?}."""
        payload: dict[str, Any] = {
            "telegram_id": telegram_id,
            "file_id": file_id,
            "audio_path": audio_path,
        }
        if message_id is not None:
            payload["message_id"] = message_id

        url = f"{self.base_url}/api/v1/ingest/media"
        logger.debug("POST %s for telegram_id=%s audio_path=%s", url, telegram_id, audio_path)
        return await self._post(url, payload)

    async def get_job_status(self, job_id: int) -> dict[str, Any]:
        """Poll ASR job status. Returns {id, status, progress, error?, stage?, stage_label?,
        result_transcript?, note_id?}."""
        url = f"{self.base_url}/api/v1/ingest/job/{job_id}"
        logger.debug("GET %s", url)
        return await self._get(url)

    async def _post(self, url: str, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(url, json=payload,
                                        timeout=aiohttp.ClientTimeout(total=60)) as resp:
                    body = await resp.json()
                    if resp.status >= 400:
                        logger.error("core_api error %s: %s", resp.status, body)
                        return {
                            "text": f"Ошибка сервера: {resp.status}. Попробуй позже.",
                            "tool_results": [],
                            "suggestions": [],
                        }
                    return body
        except aiohttp.ClientConnectorError as e:
            logger.error("Cannot connect to core_api at %s: %s", url, e)
            return {
                "text": "Не удалось подключиться к серверу заметок. Проверь, что core-api запущен.",
                "tool_results": [],
                "suggestions": [],
            }
        except Exception as e:
            logger.exception("Unexpected error calling core_api")
            return {
                "text": f"Внутренняя ошибка: {e}",
                "tool_results": [],
                "suggestions": [],
            }

    async def _get(self, url: str) -> dict[str, Any]:
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url, timeout=aiohttp.ClientTimeout(total=30)) as resp:
                    body = await resp.json()
                    if resp.status >= 400:
                        logger.error("core_api error %s: %s", resp.status, body)
                        return {"status": "failed", "error": f"HTTP {resp.status}", "progress": 0.0}
                    return body
        except aiohttp.ClientConnectorError as e:
            logger.error("Cannot connect to core_api at %s: %s", url, e)
            return {"status": "failed", "error": "core_api недоступен", "progress": 0.0}
        except Exception as e:
            logger.exception("Unexpected error calling core_api")
            return {"status": "failed", "error": f"Внутренняя ошибка: {e}", "progress": 0.0}
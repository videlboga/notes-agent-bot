"""Configuration for Notes Agent Bot."""

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Config:
    telegram_bot_token: str
    core_api_base: str
    default_model: str | None
    log_level: str
    max_file_size_mb: int


def load_config() -> Config:
    return Config(
        telegram_bot_token=os.environ.get("TELEGRAM_BOT_TOKEN", ""),
        core_api_base=os.environ.get("CORE_API_BASE", "http://bot-v2-core-api:8000"),
        default_model=os.environ.get("DEFAULT_MODEL") or None,
        log_level=os.environ.get("LOG_LEVEL", "INFO"),
        max_file_size_mb=int(os.environ.get("MAX_FILE_SIZE_MB", "20")),
    )
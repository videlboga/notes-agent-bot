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
    database_url: str | None
    postgres_user: str
    postgres_password: str
    postgres_db: str
    postgres_host: str
    postgres_port: str


def load_config() -> Config:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    if not token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is not set")
    return Config(
        telegram_bot_token=token,
        core_api_base=os.environ.get("CORE_API_BASE", "http://bot-v2-core-api:8000").rstrip("/"),
        default_model=os.environ.get("DEFAULT_MODEL") or None,
        log_level=os.environ.get("LOG_LEVEL", "INFO"),
        max_file_size_mb=int(os.environ.get("MAX_FILE_SIZE_MB", "20")),
        database_url=os.environ.get("DATABASE_URL") or None,
        postgres_user=os.environ.get("POSTGRES_USER", "transkribator"),
        postgres_password=os.environ.get("POSTGRES_PASSWORD", "transkribator"),
        postgres_db=os.environ.get("POSTGRES_DB", "transkribator"),
        postgres_host=os.environ.get("POSTGRES_HOST", "bot-v2-postgres"),
        postgres_port=os.environ.get("POSTGRES_PORT", "5432"),
    )

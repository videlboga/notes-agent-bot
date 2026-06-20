"""Entry point for Notes Agent Bot."""

import asyncio
import logging
import sys

from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand

from agent_client import AgentClient
from config import load_config
from handlers import router


def setup_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        stream=sys.stdout,
    )


async def main():
    config = load_config()
    setup_logging(config.log_level)

    if not config.telegram_bot_token:
        logging.error("TELEGRAM_BOT_TOKEN is not set. Bot cannot start.")
        sys.exit(1)

    logging.info("Starting Notes Agent Bot; core_api=%s", config.core_api_base)

    client = AgentClient(base_url=config.core_api_base, default_model=config.default_model)

    bot = Bot(token=config.telegram_bot_token)
    storage = MemoryStorage()
    dp = Dispatcher(storage=storage)

    # Pass shared objects into handlers via workflow data
    dp["config"] = config
    dp["client"] = client

    dp.include_router(router)

    await bot.set_my_commands([
        BotCommand(command="start", description="Начать / справка"),
    ])

    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())

# Notes Agent Bot

Новый Telegram-бот для заметок на базе cyberkitty119. Работает как отдельный сервис и использует существующий `core_api` (`/api/v1/agent/chat` и `/api/v1/agent/ingest`) для обработки сообщений, сохранения заметок и поиска.

## Возможности
- Принимает текст, ссылки, файлы, фото, видео, аудио из Telegram.
- Сохраняет заметки в ту же БД, что и cyberkitty119.
- Отвечает на вопросы по заметкам пользователя через агентный API.
- Свободный чат: без жёсткого меню.

## Архитектура
```
Пользователь (Telegram)
        ↓
notes-agent-bot (aiogram 3, Docker/systemd)
        ↓
core-api cyberkitty119 (http://bot-v2-core-api:8000)
        ↓
PostgreSQL (bot-v2-postgres) + векторный/текстовый поиск
```

## Запуск (Docker Compose на proxy)
```bash
cd /opt/notes_agent_bot
cp .env.example .env
# отредактируй .env: TELEGRAM_BOT_TOKEN
docker compose up -d --build
```

## Запуск (systemd)
```bash
cd /opt/notes_agent_bot
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# отредактируй .env
sudo cp systemd/notes-agent-bot.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now notes-agent-bot
```

## Переменные окружения
| Переменная | Описание |
|---|---|
| `TELEGRAM_BOT_TOKEN` | Токен нового бота от @BotFather |
| `CORE_API_BASE` | URL core_api (внутри Docker: `http://bot-v2-core-api:8000`; для systemd: `http://127.0.0.1:8001`) |
| `DEFAULT_MODEL` | Опциональная модель для агента |
| `LOG_LEVEL` | Уровень логирования (INFO) |
| `MAX_FILE_SIZE_MB` | Лимит размера файла (20) |

## Проверка
1. Написать боту `/start`.
2. Отправить текст: `Запиши тестовую заметку`.
3. Спросить: `Что я сохранил?`
4. Отправить файл `.txt` и убедиться, что содержимое попало в заметки.

## Сервис не изменяет cyberkitty119
- Новый код находится в `/opt/notes_agent_bot`.
- Использует существующий `core_api` и БД cyberkitty119 как бэкенд.
- Не вносит изменений в репозиторий cyberkitty119.

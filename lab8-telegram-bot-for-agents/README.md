# Лабораторная работа 8: Telegram Bot для A2A агента

Telegram-бот на базе **aiogram 3** для взаимодействия с агентами платформы **Cloud.ru AI Agents** по протоколу **A2A** (поддержка текстовых и голосовых сообщений с транскрибацией через `ffmpeg`, меню подключения, повторных попыток и трейсинга OpenTelemetry).

## Требования

- **Python 3.12+**
- **[uv](https://github.com/astral-sh/uv)** — менеджер зависимостей
- Системный пакет **ffmpeg** (уже включён в `Dockerfile`, нужен для обработки голосовых сообщений)
- Токен Telegram-бота от `@BotFather`
- URL развёрнутого A2A-агента

## Быстрый старт

### 1. Локальный запуск через `uv`

```bash
cd lab8-telegram-bot-for-agents
cp .env.example .env
# Заполните TELEGRAM_BOT_TOKEN и PUBLIC_URL в .env
uv sync
uv run python main.py
```

### 2. Запуск в Docker / Docker Compose

```bash
cd lab8-telegram-bot-for-agents
cp .env.example .env
# Сборка и запуск через Docker
docker buildx build --platform linux/amd64 -t telegram-bot-for-agents:latest .
docker run --rm --env-file .env telegram-bot-for-agents:latest

# Или через Docker Compose
docker compose up --build -d
```

## Переменные окружения

| Переменная | Описание | Обязательно |
|------------|----------|-------------|
| `TELEGRAM_BOT_TOKEN` | Токен бота от `@BotFather` | Да |
| `PUBLIC_URL` | URL A2A-агента для подключения из меню бота | Нет (нужен при подключении к агенту) |
| `TELEGRAM_BOT_USERNAME` | Имя бота без `@` | Нет |
| `HANDLE_MESSAGE_EDITS` | Переотправлять запрос при редактировании сообщения (`true` по умолчанию) | Нет |
| `HANDLE_MESSAGE_DELETES` | Обрабатывать удаление сообщений (`false` по умолчанию) | Нет |
| `EDIT_RESPONSE_TIMEOUT` | Таймаут отмены предыдущего запроса в секундах (`30` по умолчанию) | Нет |

## Структура проекта

```text
lab8-telegram-bot-for-agents/
├── main.py                 # Точка входа бота
├── config/
│   ├── __init__.py
│   └── config.py           # Конфигурация через pydantic-settings
├── src/
│   ├── handlers/
│   │   └── common.py       # Обработчики команд, меню, текста и голоса
│   ├── keyboards/          # Inline-клавиатуры меню
│   ├── services/
│   │   ├── agent_connector.py # JSON-RPC клиент A2A с ретраями и трейсингом
│   │   └── request_manager.py # Отмена и очистка активных задач
│   └── utils/
│       ├── commands.py
│       ├── session.py
│       └── voice_processor.py # Конвертация аудио и транскрибация речи
├── test/
│   └── test_bot_imports.py
├── .env.example
├── Dockerfile
├── docker-compose.yaml
├── pyproject.toml
├── uv.lock
└── README.md
```

# Лабораторная работа 7: Mattermost Bot для A2A агента

Бот для **Mattermost**, интегрированный с агентом по протоколу **A2A** (поддержка прямых сообщений, упоминаний `@bot_name`, команд `/a2a help` / `/a2a status`, потоковых ответов и экспорта трейсов OpenTelemetry).

## Требования

- **Python 3.10+** (в Docker-образе используется Python 3.12)
- **[uv](https://github.com/astral-sh/uv)** — менеджер зависимостей
- Доступ к серверу Mattermost (токен бот-аккаунта)
- URL развёрнутого A2A-агента

## Быстрый старт

### 1. Локальный запуск через `uv`

```bash
cd lab7-mattermost-bot-for-agents
cp .env.example .env
# Заполните MATTERMOST_URL, MATTERMOST_TOKEN и A2A_BASE_URL в .env
uv sync
uv run python bot.py
```

### 2. Запуск в Docker

```bash
cd lab7-mattermost-bot-for-agents
docker buildx build --platform linux/amd64 -t mattermost-bot-for-agents:latest .
docker run --rm --env-file .env mattermost-bot-for-agents:latest
```

## Переменные окружения

| Переменная | Описание | Обязательно |
|------------|----------|-------------|
| `MATTERMOST_URL` | URL сервера Mattermost (например, `https://mm.example.com` или `http://localhost:8065`) | Да |
| `MATTERMOST_TOKEN` | Токен бот-аккаунта Mattermost | Да |
| `MATTERMOST_BOT_USERNAME` | Имя бота (опционально, определяется автоматически) | Нет |
| `A2A_BASE_URL` | Базовый URL A2A-агента | Да |
| `A2A_TOKEN` | Bearer-токен для доступа к защищённому A2A-агенту | Нет |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | Базовый URL или `/v1/traces` endpoint OTLP-коллектора | Нет |
| `OTEL_ENDPOINT_API_KEY` | Ключ авторизации к OTLP-коллектору | Нет |
| `OTEL_AUTH_SCHEME` | Схема авторизации OTLP (`Bearer` или `Api-Key`) | Нет |
| `OTEL_SERVICE_NAME` | Имя сервиса в трейсах (по умолчанию `mattermost-a2a-bot`) | Нет |
| `LOG_LEVEL` | Уровень логирования (`INFO`, `DEBUG`, `WARNING`, `ERROR`) | Нет |

## Структура проекта

```text
lab7-mattermost-bot-for-agents/
├── bot.py                 # Точка входа и управление жизненным циклом Mattermost Driver
├── a2a_client.py          # Асинхронный клиент A2A (обычные и streaming-запросы)
├── mattermost_handler.py  # Обработка событий WebSocket Mattermost
├── commands.py            # Команды /a2a help и /a2a status
├── config.py              # Загрузка и валидация переменных окружения
├── telemetry.py           # Настройка OpenTelemetry OTLP HTTP экспорта
├── test/
│   └── test_bot_config.py
├── .env.example
├── Dockerfile
├── pyproject.toml
├── uv.lock
└── README.md
```

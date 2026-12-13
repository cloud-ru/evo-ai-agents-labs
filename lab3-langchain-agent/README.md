# Лабораторная работа 3: LangChain Agent для AI Agents

Эта лабораторная работа демонстрирует создание агента на базе **LangChain** и его интеграцию с платформой **Cloud.ru AI Agents** по протоколам A2A и MCP (Streamable HTTP).

## Технологии

- **Python 3.12** + **uv**
- **LangChain** (`>=0.3.0`) + **LangChain OpenAI**
- **MCP Python SDK** (`>=1.0.0`) — подключение к MCP-серверам по Streamable HTTP (`/mcp`)
- **A2A SDK** (`>=0.3.4`) — протокол Agent-to-Agent
- **OpenTelemetry / OpenInference** — экспорт трейсов в платформенный коллектор

## Структура проекта

```text
lab3-langchain-agent/
├── src/
│   ├── __init__.py
│   ├── agent.py              # Конфигурация ChatOpenAI и динамическая загрузка MCP-инструментов
│   ├── mcp_config.py         # Парсинг MCP_SERVERS_JSON, авторизация MCP_{ID}_* и Streamable HTTP клиент
│   ├── telemetry.py          # Настройка OTLP HTTP экспорта и OpenInference-инструментации LangChain
│   ├── a2a_wrapper.py        # Обёртка для A2A протокола и памяти сессий
│   ├── agent_task_manager.py # Интеграция с A2A AgentExecutor
│   └── start_a2a.py          # Точка входа приложения и health-эндпоинты
├── test/
│   └── test_platform_contract.py
├── .env.example
├── Dockerfile
├── pyproject.toml
├── uv.lock
└── README.md
```

## Переменные окружения

| Переменная | Описание |
|------------|----------|
| `LLM_MODEL` | Название модели (например, `Qwen/Qwen3-Coder-480B-A35B-Instruct`; префикс `hosted_vllm/` при наличии снимается автоматически) |
| `LLM_API_BASE` | Базовый URL OpenAI-совместимого API |
| `LLM_API_KEY` | API-ключ для доступа к модели |
| `LLM_AUTH_SCHEME` | Схема авторизации к LLM: `Bearer` (по умолчанию) или `Api-Key` |
| `LLM_TEMPERATURE` / `LLM_MAX_TOKENS` | Опциональные параметры генерации |
| `LLM_HEADERS_JSON` | Дополнительные HTTP-заголовки к LLM в формате JSON-объекта |
| `AGENT_NAME` / `AGENT_DESCRIPTION` / `AGENT_VERSION` | Метаданные карточки агента (`AgentCard`) |
| `AGENT_SYSTEM_PROMPT` | Системный промпт агента |
| `AGENT_URL` / `URL_AGENT` | Публичный URL агента (по умолчанию `http://localhost:<PORT>`) |
| `PORT` | Порт HTTP-сервера (по умолчанию `8000`) |
| `MCP_SERVERS_JSON` | JSON-массив объявлений MCP-серверов (`name`, `id`, `url`, `auth_type`, `allowed_tools`) |
| `MCP_<ID>_API_KEY` | Ключ для MCP-сервера с `auth_type="api_key"` |
| `MCP_<ID>_SERVICE_ACCOUNT_KEY_ID` / `_SECRET` | Ключи сервисного аккаунта для `auth_type="token"` (обмен через IAM) |
| `ENABLE_OTEL` | Включение экспорта телеметрии (`true`/`false`) |
| `OTEL_ENDPOINT` / `OTEL_ENDPOINT_API_KEY` / `OTEL_AUTH_SCHEME` | Параметры OTLP-коллектора платформы |

## Локальный запуск

1. Запустите MCP-сервер `lab1` на порту `8000`.
2. Скопируйте `.env.example` в `.env`, заполните `LLM_API_KEY` и запустите агента на свободном порту (например, `10003`):

```bash
cp .env.example .env
uv sync
PORT=10003 uv run python src/start_a2a.py
```

Проверка готовности:

```bash
curl http://localhost:10003/health/live
curl http://localhost:10003/health/ready
```

## Сборка и публикация Docker-образа

```bash
docker buildx build --platform linux/amd64 -t langchain-agent:latest .
docker tag langchain-agent:latest <registry>.cr.cloud.ru/langchain-agent-repo:v1.0.0
docker push <registry>.cr.cloud.ru/langchain-agent-repo:v1.0.0
```

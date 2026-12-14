# Лабораторные работы по AI-агентам (Cloud.ru AI Agents)

Этот репозиторий содержит 10 практических лабораторных работ и примеров интеграций, посвящённых разработке и развёртыванию AI-агентов, MCP-серверов, чат-ботов и клиентских UI в продукте [AI Agents](https://cloud.ru/products/evolution-ai-agents) на платформе [Cloud.ru Evolution](https://cloud.ru/docs).

- [Документация продукта AI Agents](https://cloud.ru/docs/ai-agents/ug/index?highlight=AI+Agents&source-platform=Evolution)
- [Консоль Cloud.ru Evolution AI Agents](https://console.cloud.ru/spa/ml-ai-agents)

## Содержание

1. [Лабораторная работа 1: MCP-сервер финансовых расчётов (Python / FastMCP)](#лабораторная-работа-1-mcp-сервер-финансовых-расчётов-python--fastmcp) — `lab1-mcp-finance-lab/`
2. [Лабораторная работа 2: Агент на базе Google ADK](#лабораторная-работа-2-агент-на-базе-google-adk) — `lab2-adk-agent/`
3. [Лабораторная работа 3: Агент на базе LangChain](#лабораторная-работа-3-агент-на-базе-langchain) — `lab3-langchain-agent/`
4. [Лабораторная работа 4: Агент на базе SmolAgents](#лабораторная-работа-4-агент-на-базе-smolagents) — `lab4-smolagents-agent/`
5. [Лабораторная работа 5: Мультиагентная команда на базе CrewAI](#лабораторная-работа-5-мультиагентная-команда-на-базе-crewai) — `lab5-crewai-agent/`
6. [Лабораторная работа 6: Агент на базе Strands Agents с Meta-Tooling](#лабораторная-работа-6-агент-на-базе-strands-agents-с-meta-tooling) — `lab6-strands-agent/`
7. [Лабораторная работа 7: Mattermost-бот для A2A-агента](#лабораторная-работа-7-mattermost-бот-для-a2a-агента) — `lab7-mattermost-bot-for-agents/`
8. [Лабораторная работа 8: Telegram-бот для A2A-агента](#лабораторная-работа-8-telegram-бот-для-a2a-агента) — `lab8-telegram-bot-for-agents/`
9. [Лабораторная работа 9: MCP-сервер финансовых расчётов на Go](#лабораторная-работа-9-mcp-сервер-финансовых-расчётов-на-go) — `lab9-mcp-finance-go/`
10. [Лабораторная работа 10: Веб-интерфейс A2UI Renderer](#лабораторная-работа-10-веб-интерфейс-a2ui-renderer) — `lab10-a2a-a2ui-renderer/`

---

## Лабораторная работа 1: MCP-сервер финансовых расчётов (Python / FastMCP)

Расположение: [`lab1-mcp-finance-lab/`](lab1-mcp-finance-lab/)

MCP-сервер на базе **FastMCP** (протокол Streamable HTTP `/mcp`), предоставляющий 5 финансовых инструментов:
- `loan_schedule_annuity` — расчёт графика аннуитетного кредита
- `loan_schedule_differential` — расчёт графика дифференцированного кредита
- `deposit_schedule_compound` — расчёт вклада с капитализацией и пополнениями
- `compare_loan_schedules` — сравнение аннуитетного и дифференцированного кредитов
- `investment_calculator` — калькулятор инвестиций с метриками ROI

**Стек:** Python 3.12, `uv`, FastMCP, Prometheus, OpenTelemetry, Docker (`uid=10001`).

---

## Лабораторная работа 2: Агент на базе Google ADK

Расположение: [`lab2-adk-agent/`](lab2-adk-agent/)

Эталонный пример упаковки пользовательского агента на **Google ADK** в Docker-образ для платформы AI Agents:
- Автоматическое подключение MCP-серверов через `MCP_SERVERS_JSON` (Streamable HTTP `/mcp`, фильтр `allowed_tools` и авторизация `MCP_<ID>_*` через API-ключ или IAM сервисный аккаунт)
- Поддержка моделей Foundation Models (`Bearer`) и ML Inference (`Api-Key`) через `LiteLLM`
- Readiness/liveness эндпоинты `/health/ready` и `/health/live` на порту `PORT=8000`
- Экспорт трейсов OpenTelemetry / OpenInference (`OTEL_*`) в коллектор платформы

**Стек:** Python 3.12, `uv`, Google ADK, A2A SDK, LiteLLM, OpenInference, Docker (`uid=10001`, `HOME=/tmp`).

---

## Лабораторная работа 3: Агент на базе LangChain

Расположение: [`lab3-langchain-agent/`](lab3-langchain-agent/)

Агент на базе **LangChain** (`ChatOpenAI` + `AgentExecutor`) с динамическим получением схем инструментов из подключённых MCP-серверов (`MCP_SERVERS_JSON`), поддержкой A2A протокола, памяти сессий и платформенного трейсинга `OTEL_*`.

**Стек:** Python 3.12, `uv`, LangChain, MCP Python SDK, A2A SDK, OpenInference, Docker.

---

## Лабораторная работа 4: Агент на базе SmolAgents

Расположение: [`lab4-smolagents-agent/`](lab4-smolagents-agent/)

Кодогенерирующий агент на базе **SmolAgents** (`CodeAgent` + `LiteLLMModel`) от Hugging Face, вызывающий разрешённые MCP-инструменты напрямую из генерируемого Python-кода.

**Стек:** Python 3.12, `uv`, SmolAgents, MCP Python SDK, A2A SDK, LiteLLM, OpenInference, Docker.

---

## Лабораторная работа 5: Мультиагентная команда на базе CrewAI

Расположение: [`lab5-crewai-agent/`](lab5-crewai-agent/)

Двухагентная команда (**Координатор** + **Исполнитель**) на базе **CrewAI** с последовательным планированием и вызовом MCP-инструментов по протоколу Streamable HTTP.

**Стек:** Python 3.12, `uv`, CrewAI, MCP Python SDK, A2A SDK, LiteLLM, OpenInference, Docker.

---

## Лабораторная работа 6: Агент на базе Strands Agents с Meta-Tooling

Расположение: [`lab6-strands-agent/`](lab6-strands-agent/)

Агент на базе **Strands Agents** с поддержкой динамического создания и загрузки новых инструментов на лету (`/tmp/tools` в read-only контейнере) и интеграцией с внешними MCP-серверами.

**Стек:** Python 3.12, `uv`, Strands Agents, MCP Python SDK, A2A SDK, LiteLLM, OpenTelemetry, Docker.

---

## Лабораторная работа 7: Mattermost-бот для A2A-агента

Расположение: [`lab7-mattermost-bot-for-agents/`](lab7-mattermost-bot-for-agents/)

Чат-бот для интеграции A2A-агентов в **Mattermost**: обработка прямых сообщений и упоминаний `@bot_name`, команды `/a2a help` и `/a2a status`, потоковые ответы и OpenTelemetry-трейсинг.

**Стек:** Python 3.10+, `uv`, `mattermostdriver`, A2A SDK, OpenTelemetry, Docker.

---

## Лабораторная работа 8: Telegram-бот для A2A-агента

Расположение: [`lab8-telegram-bot-for-agents/`](lab8-telegram-bot-for-agents/)

Telegram-бот на базе **aiogram 3** для общения с A2A-агентами: интерактивное меню подключения, текстовые и голосовые сообщения (транскрибация через `ffmpeg`), механизм повторных попыток (`Retry`) и история ошибок.

**Стек:** Python 3.12, `uv`, `aiogram 3`, `pydantic-settings`, A2A SDK, `ffmpeg`, Docker.

---

## Лабораторная работа 9: MCP-сервер финансовых расчётов на Go

Расположение: [`lab9-mcp-finance-go/`](lab9-mcp-finance-go/)

Высокопроизводительная реализация финансового MCP-сервера (те же 5 инструментов расчёта кредитов, вкладов и инвестиций, что и в `lab1`) на языке **Go** с поддержкой протокола MCP Streamable HTTP (`/mcp`), метрик Prometheus (`/metrics`), health-проб (`/health`) и трейсинга OpenTelemetry.

**Стек:** Go 1.21, Prometheus Client, OpenTelemetry Go SDK, multi-stage Alpine Docker (`uid=10001`).

---

## Лабораторная работа 10: Веб-интерфейс A2UI Renderer

Расположение: [`lab10-a2a-a2ui-renderer/`](lab10-a2a-a2ui-renderer/)

Фронтенд-приложение на **React + TypeScript** для общения с A2A-агентами и динамического рендеринга интерактивных интерфейсов по протоколу [A2UI](https://a2ui.org) (`@json-render/core`).

**Стек:** Node.js 18, TypeScript, React 19, Tailwind CSS, Zod, Docker + Nginx.

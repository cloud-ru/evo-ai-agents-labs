# Запуск агента из Docker-образа в AI Agents (Google ADK)

Этот гайд описывает пошаговый процесс упаковки и запуска собственного агента в платформе **AI Agents** с использованием **Docker** и **google-adk**.

---

## Важные моменты

### 1. Не используйте файловую систему в рантайме
Агенты в AI Agents **не должны писать в корневую файловую систему контейнера** во время выполнения (контейнер запускается от непривилегированного пользователя `uid=10001`, для временных файлов доступен только `/tmp`).  
Все необходимые файлы и зависимости нужно упаковывать на этапе сборки Docker-образа.

### 2. Переменные окружения
AI Agents автоматически прокидывает готовые переменные окружения в контейнер. Задавать системные переменные вручную не нужно.

| Переменная                             | Описание                                                                                                                                                   |
|----------------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------|
| `AGENT_NAME`                           | Название агента (UI). Используется для карточки A2A-агента и `service.name` в телеметрии                                                                   |
| `AGENT_DESCRIPTION`                    | Описание агента (UI) для карточки A2A-агента                                                                                                               |
| `AGENT_VERSION`                        | Версия агента (по умолчанию `1.0.0`)                                                                                                                       |
| `AGENT_SYSTEM_PROMPT`                  | Системный промпт агента                                                                                                                                    |
| `URL_AGENT` / `AGENT_URL`              | Публичный URL агента вида `https://<agent_id>-agent.ai-agent.inference.cloud.ru` (локально по умолчанию `http://localhost:$PORT`)                          |
| `PORT`                                 | Порт HTTP-сервера и health-проб `/health/live`, `/health/ready` (по умолчанию `8000`)                                                                      |
| `ENTITY_ID`                            | Идентификатор агента (передаётся заголовком `X-Internal-Entity-ID` при вызовах LLM и MCP)                                                                  |
| `LLM_MODEL`                            | Название модели в Foundation Models или ML Inference (например, `Qwen/Qwen3-Coder-480B-A35B-Instruct`; префикс `hosted_vllm/` подставляется автоматически) |
| `LLM_API_BASE`                         | Базовый URL провайдера LLM (например, `https://foundation-models.api.cloud.ru/v1`)                                                                         |
| `LLM_API_KEY`                          | Ключ доступа к LLM                                                                                                                                         |
| `LLM_AUTH_SCHEME`                      | Схема авторизации к LLM: `Bearer` (Foundation Models) или `Api-Key` (ML Inference)                                                                         |
| `LLM_TEMPERATURE`, `LLM_MAX_TOKENS`    | Опциональные параметры генерации из настроек агента в UI                                                                                                   |
| `MCP_SERVERS_JSON`                     | JSON-массив подключённых Streamable HTTP MCP-серверов (`[{name, id, url, auth_type?, allowed_tools}]`); без `allowed_tools` или при `[]` тулы не публикуются |
| `MCP_<ID>_API_KEY`                     | API-ключ для MCP-сервера с `auth_type: "api_key"` (`<ID>` — нормализованный `id` в верхнем регистре)                                                       |
| `MCP_<ID>_SERVICE_ACCOUNT_KEY_ID`      | `key_id` сервисного аккаунта для MCP-сервера с `auth_type: "token"`                                                                                        |
| `MCP_<ID>_SERVICE_ACCOUNT_KEY_SECRET`  | `key_secret` сервисного аккаунта для MCP-сервера с `auth_type: "token"`                                                                                    |
| `IAM_PUBLIC_API_ENDPOINT`              | Базовый URL IAM для обмена сервисного ключа на Bearer-токен (по умолчанию `https://iam.api.cloud.ru`)                                                      |
| `ENABLE_OTEL`                          | Включение OTLP-экспорта трейсов (`true` на платформе)                                                                                                      |
| `OTEL_ENDPOINT`                        | Базовый OTLP-адрес коллектора платформы (`https://<project_id>-observability.<domain>`, экспорт идёт на `/v1/traces`)                                      |
| `OTEL_ENDPOINT_API_KEY`                | Ключ авторизации к OTLP-коллектору                                                                                                                         |
| `OTEL_AUTH_SCHEME`                     | Схема авторизации к OTLP-коллектору (`Api-Key` или `Bearer`)                                                                                               |
| `OTEL_PROJECT_NAME`                    | Namespace проекта (`agent-project-<project_uuid>`), из которого извлекается атрибут `cloud.ai-agents.project.id`                                           |

---

## Пошаговый гайд

### Шаг 1. Создаём реестр в **Artifact Registry**
Откройте UI cloud.ru и создайте новый реестр.

![create_reestr](docs/create-reestr.png)

---

### Шаг 2. Создаём репозиторий
Создайте репозиторий для хранения Docker-образа вашего агента.

![create_repo](docs/create_repo.png)

---

### Шаг 3. Загружаем Docker-образ

#### 3.0 Аутентификация
Пройдите аутентификацию в Artifact Registry:  
[Инструкция cloud.ru](https://cloud.ru/docs/artifact-registry-evolution/ug/topics/quickstart)

#### 3.1 Сборка образа

```bash
docker buildx build --platform linux/amd64 -t adk-agent .
```

#### 3.2 Присваиваем тег

```bash
docker tag adk-agent:latest cloudru-labs.cr.cloud.ru/adk-agent:v1.0.0
```

#### 3.3 Публикуем образ

```bash
docker push cloudru-labs.cr.cloud.ru/adk-agent:v1.0.0
```

После успешной загрузки образ будет доступен в реестре.

![artifact_upload_success.png](docs/artifact_upload_success.png)

---

### Шаг 4. Создаём агента в UI cloud.ru

1. Задайте название агента.
2. Укажите Docker-образ, загруженный ранее.
3. Введите системный промпт.
4. Выберите MCP-сервер с нужными инструментами.

![create_agent.png](docs/create_agent.png)
![create_agent_2.png](docs/create_agent_2.png)

---

### Шаг 5. Используем агента

После создания вы можете общаться с агентом напрямую через UI чата.

![agent_chat_1.png](docs/agent_chat_1.png)

---

## Локальный запуск и тестирование

```bash
cp .env.example .env
uv sync
uv run python src/start_a2a.py
```

Запуск unit-тестов:

```bash
PYTHONPATH=src uv run python -m unittest discover -s test -v
```

---

## Резюме

* Все зависимости упаковываем на этапе сборки Docker-образа через `uv sync --frozen`.
* Переменные окружения (`LLM_*`, `MCP_SERVERS_JSON`, `MCP_<ID>_*`, `OTEL_*`, `URL_AGENT`, `PORT`) задаются платформой автоматически.
* Основной процесс: **собираем → тегируем → пушим → создаём агента через UI → общаемся**.

"""Определение агентов и MCP-инструментов для CrewAI crew."""

from __future__ import annotations

import json
import os
from typing import Any, Mapping, Optional

os.environ.setdefault("CREWAI_DISABLE_TELEMETRY", "true")
os.environ.setdefault("OTEL_SDK_DISABLED", "false")
os.environ.setdefault("CREWAI_STORAGE_DIR", "/tmp/crewai")

from crewai import Agent, LLM
from crewai.tools import BaseTool
from pydantic import BaseModel, Field

from mcp_config import (
    ConfiguredMCPServer,
    DiscoveredMCPTool,
    call_mcp_tool_sync,
    discover_mcp_tools_sync,
    ensure_header_safe,
    json_schema_to_pydantic_model,
    normalize_auth_scheme,
)

DEFAULT_SYSTEM_PROMPT = (
    "Ты полезный AI-ассистент. Используй доступные инструменты для решения задач пользователя."
)
_LITELLM_AUTH_PATCHED = False


def _preserve_explicit_litellm_auth_header() -> None:
    """Не даёт HostedVLLMChatConfig в LiteLLM >=1.80 перезаписывать явный заголовок Authorization (например, Api-Key)."""
    global _LITELLM_AUTH_PATCHED
    if _LITELLM_AUTH_PATCHED:
        return
    try:
        from litellm.llms.hosted_vllm.chat.transformation import HostedVLLMChatConfig

        orig_validate = HostedVLLMChatConfig.validate_environment

        def _patched_validate(self, headers: dict, *args: Any, **kwargs: Any) -> dict:
            explicit_auth = next(
                (v for k, v in (headers or {}).items() if k.lower() == "authorization"),
                None,
            )
            result = orig_validate(self, headers, *args, **kwargs)
            if explicit_auth is not None:
                result["Authorization"] = explicit_auth
            return result

        HostedVLLMChatConfig.validate_environment = _patched_validate  # type: ignore[method-assign]
        _LITELLM_AUTH_PATCHED = True
    except Exception:  # noqa: BLE001
        return


def resolve_litellm_model(raw_model: str | None) -> str:
    """Добавляет префикс hosted_vllm/ для LiteLLM, если платформа передала имя модели без него."""
    model = (raw_model or "").strip()
    if model and not model.startswith("hosted_vllm/"):
        return f"hosted_vllm/{model}"
    return model or "hosted_vllm/gpt-4o-mini"


def build_crewai_llm_kwargs(
    environ: Optional[Mapping[str, str]] = None,
) -> dict[str, Any]:
    """Формирует параметры crewai.LLM (через LiteLLM) с учётом LLM_AUTH_SCHEME, ENTITY_ID и лимитов."""
    env = os.environ if environ is None else environ
    api_key = (env.get("LLM_API_KEY") or "").strip() or None
    api_base = (env.get("LLM_API_BASE") or "").strip() or None

    kwargs: dict[str, Any] = {
        "model": resolve_litellm_model(env.get("LLM_MODEL")),
        "is_litellm": True,
        "api_base": api_base,
        "api_key": api_key,
    }

    headers: dict[str, str] = {}
    entity_id = (env.get("ENTITY_ID") or "").strip()
    if entity_id:
        headers["X-Internal-Entity-ID"] = ensure_header_safe(entity_id, "ENTITY_ID")

    raw_llm_headers = (env.get("LLM_HEADERS_JSON") or "").strip()
    if raw_llm_headers:
        try:
            parsed_headers = json.loads(raw_llm_headers)
        except json.JSONDecodeError as exc:
            raise ValueError("LLM_HEADERS_JSON contains invalid JSON") from exc
        if not isinstance(parsed_headers, dict):
            raise ValueError("LLM_HEADERS_JSON must be a JSON object")
        for key, val in parsed_headers.items():
            if not isinstance(key, str) or not isinstance(val, str):
                raise ValueError("LLM_HEADERS_JSON keys and values must be strings")
            headers[ensure_header_safe(key, "LLM header name")] = ensure_header_safe(
                val, f"LLM header {key}"
            )

    auth_scheme = normalize_auth_scheme(env.get("LLM_AUTH_SCHEME") or "Bearer")
    has_explicit_auth = any(k.lower() == "authorization" for k in headers)
    if api_key and not has_explicit_auth and auth_scheme != "Bearer":
        headers["Authorization"] = (
            f"{auth_scheme} {ensure_header_safe(api_key, 'LLM_API_KEY')}"
        )

    if headers:
        _preserve_explicit_litellm_auth_header()
        kwargs["extra_headers"] = headers

    raw_temp = (env.get("LLM_TEMPERATURE") or "").strip()
    if raw_temp:
        try:
            temperature = float(raw_temp)
        except ValueError as exc:
            raise ValueError("LLM_TEMPERATURE must be numeric") from exc
        if not 0.0 <= temperature <= 2.0:
            raise ValueError("LLM_TEMPERATURE must be between 0.0 and 2.0")
        kwargs["temperature"] = temperature

    raw_max_tokens = (env.get("LLM_MAX_TOKENS") or "").strip()
    if raw_max_tokens:
        try:
            max_tokens = int(raw_max_tokens)
        except ValueError as exc:
            raise ValueError("LLM_MAX_TOKENS must be an integer") from exc
        if max_tokens <= 0:
            raise ValueError("LLM_MAX_TOKENS must be positive")
        kwargs["max_tokens"] = max_tokens

    return kwargs


class PlatformCrewLLM(LLM):
    """LLM-обёртка CrewAI с включённым native OpenAI tool-calling для hosted_vllm моделей платформы."""

    def supports_function_calling(self) -> bool:
        raw_flag = (os.getenv("LLM_SUPPORTS_FUNCTION_CALLING") or "true").strip().lower()
        return raw_flag not in {"0", "false", "no"}


class PlatformCrewMCPTool(BaseTool):
    """Адаптер MCP-инструмента к CrewAI BaseTool по реальной схеме параметров."""

    name: str
    description: str
    args_schema: type[BaseModel]
    mcp_server: ConfiguredMCPServer = Field(exclude=True)
    remote_tool_name: str = Field(exclude=True)

    def _run(self, **kwargs: Any) -> str:
        text, is_error = call_mcp_tool_sync(
            self.mcp_server, self.remote_tool_name, kwargs
        )
        return f"Ошибка инструмента {self.name}: {text}" if is_error else text


def build_crewai_mcp_tools(
    servers: list[ConfiguredMCPServer],
) -> list[PlatformCrewMCPTool]:
    if not servers:
        return []
    discovered: list[DiscoveredMCPTool] = discover_mcp_tools_sync(servers)
    tools: list[PlatformCrewMCPTool] = []
    for item in discovered:
        args_model = json_schema_to_pydantic_model(
            item.exposed_name, item.input_schema
        )
        tools.append(
            PlatformCrewMCPTool(
                name=item.exposed_name,
                description=item.description,
                args_schema=args_model,
                mcp_server=item.server,
                remote_tool_name=item.remote_name,
            )
        )
    return tools


def create_crew_agents(
    llm: LLM,
    tools: list[BaseTool],
    system_prompt: Optional[str] = None,
) -> list[Agent]:
    """Создаёт команду из координатора и исполнителя."""
    prompt_note = (system_prompt or "").strip() or DEFAULT_SYSTEM_PROMPT

    coordinator = Agent(
        role="Координатор",
        goal="Проанализировать запрос пользователя и составить чёткий план решения задачи",
        backstory=(
            f"Опытный координатор AI-команды. Дополнительные инструкции системы: {prompt_note}"
        ),
        verbose=False,
        allow_delegation=False,
        llm=llm,
    )

    executor = Agent(
        role="Исполнитель",
        goal="Точно выполнить запрос пользователя, применяя доступные инструменты",
        backstory=(
            f"Квалифицированный специалист-исполнитель. Дополнительные инструкции системы: {prompt_note}"
        ),
        tools=tools,
        verbose=False,
        allow_delegation=False,
        llm=llm,
    )

    return [coordinator, executor]

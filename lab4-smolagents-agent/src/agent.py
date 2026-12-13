"""Определение SmolAgents агента с поддержкой MCP инструментов по контракту Cloud.ru AI Agents."""

from __future__ import annotations

import json
import os
from typing import Any, Mapping, Optional

from smolagents import CodeAgent, LiteLLMModel, Tool

from mcp_config import (
    ConfiguredMCPServer,
    DiscoveredMCPTool,
    build_mcp_servers,
    call_mcp_tool_sync,
    discover_mcp_tools_sync,
    ensure_header_safe,
    json_schema_to_smolagents_inputs,
    normalize_auth_scheme,
    sanitize_python_tool_name,
)

DEFAULT_SYSTEM_PROMPT = (
    "Ты полезный AI-ассистент. Используй доступные инструменты и Python-код для решения задач пользователя."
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


def build_litellm_model_kwargs(
    environ: Optional[Mapping[str, str]] = None,
) -> dict[str, Any]:
    """Формирует параметры smolagents.LiteLLMModel с учётом LLM_AUTH_SCHEME, ENTITY_ID, LLM_HEADERS_JSON и лимитов."""
    env = os.environ if environ is None else environ
    api_key = (env.get("LLM_API_KEY") or "").strip() or None
    api_base = (env.get("LLM_API_BASE") or "").strip() or None

    kwargs: dict[str, Any] = {
        "model_id": resolve_litellm_model(env.get("LLM_MODEL")),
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


class PlatformSmolMCPTool(Tool):
    """Адаптер MCP-инструмента к smolagents.Tool для вызова из Python-кода CodeAgent."""

    skip_forward_signature_validation = True
    output_type = "string"

    def __init__(self, mcp_tool: DiscoveredMCPTool, py_name: str) -> None:
        self.mcp_tool = mcp_tool
        self.name = py_name
        self.description = mcp_tool.description
        self.inputs = json_schema_to_smolagents_inputs(mcp_tool.input_schema)
        self._param_order = list(self.inputs.keys())
        super().__init__()

    def forward(self, *args: Any, **kwargs: Any) -> str:
        call_args: dict[str, Any] = {}
        for idx, value in enumerate(args):
            if idx < len(self._param_order):
                call_args[self._param_order[idx]] = value
        call_args.update(kwargs)
        text, is_error = call_mcp_tool_sync(
            self.mcp_tool.server, self.mcp_tool.remote_name, call_args
        )
        return f"Ошибка инструмента {self.name}: {text}" if is_error else text


def build_smolagents_mcp_tools(
    servers: list[ConfiguredMCPServer],
) -> list[PlatformSmolMCPTool]:
    if not servers:
        return []
    discovered = discover_mcp_tools_sync(servers)
    tools: list[PlatformSmolMCPTool] = []
    used_names: set[str] = set()
    for item in discovered:
        py_name = sanitize_python_tool_name(item.exposed_name)
        if py_name in used_names:
            idx = 2
            while f"{py_name}_{idx}" in used_names:
                idx += 1
            py_name = f"{py_name}_{idx}"
        used_names.add(py_name)
        tools.append(PlatformSmolMCPTool(item, py_name))
    return tools


class SmolPlatformAgent:
    """SmolAgents CodeAgent с поддержкой динамических MCP-инструментов по Streamable HTTP."""

    def __init__(self, environ: Optional[Mapping[str, str]] = None) -> None:
        env = os.environ if environ is None else environ
        self.model = LiteLLMModel(**build_litellm_model_kwargs(env))
        self.mcp_servers = build_mcp_servers(env)
        self.instructions = (
            (env.get("AGENT_SYSTEM_PROMPT") or "").strip() or DEFAULT_SYSTEM_PROMPT
        )

    def run_sync(
        self, query: str, chat_history: Optional[list[tuple[str, str]]] = None
    ) -> str:
        tools = build_smolagents_mcp_tools(self.mcp_servers)
        agent = CodeAgent(
            tools=tools,
            model=self.model,
            instructions=self.instructions,
            max_steps=15,
        )
        if chat_history:
            history_lines = [
                f"{'Пользователь' if role == 'user' else 'Ассистент'}: {text}"
                for role, text in chat_history
            ]
            task = (
                "Контекст предыдущего диалога:\n"
                + "\n".join(history_lines)
                + f"\n\nТекущий запрос пользователя:\n{query}"
            )
        else:
            task = query

        result = agent.run(task)
        return str(result) if result is not None else ""


def create_smolagents_agent(
    environ: Optional[Mapping[str, str]] = None,
) -> SmolPlatformAgent:
    """Создаёт экземпляр SmolPlatformAgent с валидацией конфигурации на старте."""
    return SmolPlatformAgent(environ=environ)

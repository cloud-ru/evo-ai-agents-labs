"""Определение Strands Agents агента с meta-tooling и MCP интеграцией по контракту Cloud.ru AI Agents."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
from typing import Any, Mapping, Optional

os.environ.setdefault("BYPASS_TOOL_CONSENT", "true")

from strands import Agent
from strands.models.litellm import LiteLLMModel
from strands.tools.tools import PythonAgentTool

from mcp_config import (
    ConfiguredMCPServer,
    DiscoveredMCPTool,
    build_mcp_servers,
    call_mcp_tool_sync,
    discover_mcp_tools_sync,
    ensure_header_safe,
    normalize_auth_scheme,
)

try:
    from strands.tools import editor, load_tool, shell

    _HAS_META_TOOLS = True
except ImportError:
    _HAS_META_TOOLS = False

RUNTIME_TOOLS_DIR = Path(os.getenv("STRANDS_TOOLS_DIR", "/tmp/tools"))

TOOL_BUILDER_SYSTEM_PROMPT = f"""Ты агент на базе Strands Agents, который может использовать инструменты из подключённых MCP-серверов и создавать новые инструменты на лету (meta-tooling).

Когда пользователь просит создать новый инструмент:
1. Определи следующую доступную версию инструмента (`custom_tool_0`, `custom_tool_1` и т.д.).
2. Создай файл `{RUNTIME_TOOLS_DIR}/custom_tool_X.py` со структурой Strands (`TOOL_SPEC` и функция `custom_tool_X(tool_use, **kwargs)`).
3. Используй инструмент `load_tool` с полным путём `{RUNTIME_TOOLS_DIR}/custom_tool_X.py` для загрузки инструмента.
4. Сообщи пользователю, что инструмент создан и готов к работе.

Для прикладных задач и расчётов всегда используй доступные MCP-инструменты.
"""


def prepare_runtime_tools_dir(
    target_dir: Path = RUNTIME_TOOLS_DIR,
    packaged_dir: Path = Path("/app/tools"),
) -> Path:
    """Создаёт доступную на запись директорию в /tmp/tools для meta-tooling в read-only контейнере."""
    target_dir.mkdir(parents=True, exist_ok=True)
    if packaged_dir.is_dir() and packaged_dir.resolve() != target_dir.resolve():
        for src_file in packaged_dir.glob("*.py"):
            dst_file = target_dir / src_file.name
            if not dst_file.exists():
                shutil.copy2(src_file, dst_file)
    return target_dir


def resolve_litellm_model(raw_model: str | None) -> str:
    """Добавляет префикс hosted_vllm/ для LiteLLM, если платформа передала имя модели без него."""
    model = (raw_model or "").strip()
    if model and not model.startswith("hosted_vllm/"):
        return f"hosted_vllm/{model}"
    return model or "hosted_vllm/gpt-4o-mini"


def build_strands_litellm_kwargs(
    environ: Optional[Mapping[str, str]] = None,
) -> dict[str, Any]:
    """Формирует параметры strands.models.litellm.LiteLLMModel по контракту платформы."""
    env = os.environ if environ is None else environ
    api_key = (env.get("LLM_API_KEY") or "").strip() or None
    api_base = (env.get("LLM_API_BASE") or "").strip() or None

    client_args: dict[str, Any] = {}
    if api_base:
        client_args["api_base"] = api_base
    if api_key:
        client_args["api_key"] = api_key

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
        client_args["extra_headers"] = headers

    params: dict[str, Any] = {}
    raw_temp = (env.get("LLM_TEMPERATURE") or "").strip()
    if raw_temp:
        try:
            temperature = float(raw_temp)
        except ValueError as exc:
            raise ValueError("LLM_TEMPERATURE must be numeric") from exc
        if not 0.0 <= temperature <= 2.0:
            raise ValueError("LLM_TEMPERATURE must be between 0.0 and 2.0")
        params["temperature"] = temperature

    raw_max_tokens = (env.get("LLM_MAX_TOKENS") or "").strip()
    if raw_max_tokens:
        try:
            max_tokens = int(raw_max_tokens)
        except ValueError as exc:
            raise ValueError("LLM_MAX_TOKENS must be an integer") from exc
        if max_tokens <= 0:
            raise ValueError("LLM_MAX_TOKENS must be positive")
        params["max_tokens"] = max_tokens

    result: dict[str, Any] = {
        "client_args": client_args,
        "model_id": resolve_litellm_model(env.get("LLM_MODEL")),
    }
    if params:
        result["params"] = params
    return result


def _make_strands_mcp_tool(item: DiscoveredMCPTool) -> PythonAgentTool:
    tool_spec = {
        "name": item.exposed_name,
        "description": item.description,
        "inputSchema": {"json": item.input_schema},
    }

    def _callback(tool_use: dict[str, Any], **_kwargs: Any) -> dict[str, Any]:
        tool_use_id = tool_use.get("toolUseId", "")
        raw_input = tool_use.get("input")
        arguments = raw_input if isinstance(raw_input, Mapping) else {}
        text, is_error = call_mcp_tool_sync(
            item.server, item.remote_name, arguments
        )
        return {
            "toolUseId": tool_use_id,
            "status": "error" if is_error else "success",
            "content": [{"text": text or ("Error" if is_error else "OK")}],
        }

    return PythonAgentTool(item.exposed_name, tool_spec, _callback)


def build_strands_mcp_tools(
    servers: list[ConfiguredMCPServer],
) -> list[PythonAgentTool]:
    if not servers:
        return []
    discovered = discover_mcp_tools_sync(servers)
    return [_make_strands_mcp_tool(item) for item in discovered]


class StrandsPlatformAgent:
    """Фабрика сессионных Strands Agent с meta-tooling в /tmp/tools и Streamable HTTP MCP."""

    def __init__(self, environ: Optional[Mapping[str, str]] = None) -> None:
        env = os.environ if environ is None else environ
        prepare_runtime_tools_dir()
        self.model = LiteLLMModel(**build_strands_litellm_kwargs(env))
        self.mcp_servers = build_mcp_servers(env)
        self.system_prompt = (
            (env.get("AGENT_SYSTEM_PROMPT") or "").strip()
            or TOOL_BUILDER_SYSTEM_PROMPT
        )

    def create_session_agent(self) -> Agent:
        base_tools: list[Any] = [load_tool, editor, shell] if _HAS_META_TOOLS else []
        mcp_tools = build_strands_mcp_tools(self.mcp_servers)
        return Agent(
            model=self.model,
            tools=[*base_tools, *mcp_tools],
            system_prompt=self.system_prompt,
            callback_handler=None,
        )


def create_strands_agent(
    environ: Optional[Mapping[str, str]] = None,
) -> StrandsPlatformAgent:
    """Создаёт экземпляр StrandsPlatformAgent с валидацией конфигурации на старте."""
    return StrandsPlatformAgent(environ=environ)

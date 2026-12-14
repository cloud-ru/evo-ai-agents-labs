"""Определение LangChain агента с поддержкой MCP инструментов по контракту Cloud.ru AI Agents."""

from __future__ import annotations

import json
import os
from typing import Any, Mapping, Optional

from langchain.agents import AgentExecutor, create_openai_tools_agent
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from langchain_core.tools import StructuredTool
from langchain_openai import ChatOpenAI

from mcp_config import (
    ConfiguredMCPServer,
    DiscoveredMCPTool,
    build_mcp_servers,
    call_mcp_tool_async,
    call_mcp_tool_sync,
    discover_mcp_tools_async,
    ensure_header_safe,
    json_schema_to_pydantic_model,
    normalize_auth_scheme,
)

DEFAULT_SYSTEM_PROMPT = (
    "Ты полезный AI-ассистент. Используй доступные инструменты для решения задач пользователя."
)


def resolve_openai_model(raw_model: str | None) -> str:
    """Нормализует имя модели для прямого клиента ChatOpenAI (убирает префикс hosted_vllm/)."""
    model = (raw_model or "").strip()
    if model.startswith("hosted_vllm/"):
        return model.removeprefix("hosted_vllm/")
    return model or "gpt-4o-mini"


def build_chat_openai_kwargs(
    environ: Optional[Mapping[str, str]] = None,
) -> dict[str, Any]:
    """Формирует параметры ChatOpenAI с учётом LLM_AUTH_SCHEME, ENTITY_ID, LLM_HEADERS_JSON и лимитов."""
    env = os.environ if environ is None else environ
    api_key = (env.get("LLM_API_KEY") or "").strip() or "placeholder-key"
    base_url = (env.get("LLM_API_BASE") or "").strip() or None

    kwargs: dict[str, Any] = {
        "model": resolve_openai_model(env.get("LLM_MODEL")),
        "base_url": base_url,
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
    raw_real_key = (env.get("LLM_API_KEY") or "").strip()
    if raw_real_key and not has_explicit_auth and auth_scheme != "Bearer":
        headers["Authorization"] = (
            f"{auth_scheme} {ensure_header_safe(raw_real_key, 'LLM_API_KEY')}"
        )

    if headers:
        kwargs["default_headers"] = headers

    raw_temp = (env.get("LLM_TEMPERATURE") or "").strip()
    if raw_temp:
        try:
            temperature = float(raw_temp)
        except ValueError as exc:
            raise ValueError("LLM_TEMPERATURE must be numeric") from exc
        if not 0.0 <= temperature <= 2.0:
            raise ValueError("LLM_TEMPERATURE must be between 0.0 and 2.0")
        kwargs["temperature"] = temperature
    else:
        kwargs["temperature"] = 0.7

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


def _make_structured_tool(mcp_tool: DiscoveredMCPTool) -> StructuredTool:
    args_model = json_schema_to_pydantic_model(
        mcp_tool.exposed_name, mcp_tool.input_schema
    )

    def _sync_call(**kwargs: Any) -> str:
        text, is_error = call_mcp_tool_sync(
            mcp_tool.server, mcp_tool.remote_name, kwargs
        )
        return f"Ошибка инструмента {mcp_tool.exposed_name}: {text}" if is_error else text

    async def _async_call(**kwargs: Any) -> str:
        text, is_error = await call_mcp_tool_async(
            mcp_tool.server, mcp_tool.remote_name, kwargs
        )
        return f"Ошибка инструмента {mcp_tool.exposed_name}: {text}" if is_error else text

    return StructuredTool.from_function(
        func=_sync_call,
        coroutine=_async_call,
        name=mcp_tool.exposed_name,
        description=mcp_tool.description,
        args_schema=args_model,
    )


class LangChainPlatformAgent:
    """LangChain-агент с динамическим получением разрешённых MCP-инструментов по Streamable HTTP."""

    def __init__(self, environ: Optional[Mapping[str, str]] = None) -> None:
        env = os.environ if environ is None else environ
        self.llm = ChatOpenAI(**build_chat_openai_kwargs(env))
        self.mcp_servers: list[ConfiguredMCPServer] = build_mcp_servers(env)
        raw_prompt = (env.get("AGENT_SYSTEM_PROMPT") or "").strip() or DEFAULT_SYSTEM_PROMPT
        self.escaped_system_prompt = raw_prompt.replace("{", "{{").replace("}", "}}")

    async def _load_tools(self) -> list[StructuredTool]:
        if not self.mcp_servers:
            return []
        discovered = await discover_mcp_tools_async(self.mcp_servers)
        return [_make_structured_tool(t) for t in discovered]

    async def ainvoke(
        self, query: str, chat_history: list[tuple[str, str]]
    ) -> tuple[str, list[str]]:
        """Выполняет запрос и возвращает (ответ, список вызванных инструментов)."""
        tools = await self._load_tools()
        if not tools:
            prompt = ChatPromptTemplate.from_messages(
                [
                    ("system", self.escaped_system_prompt),
                    MessagesPlaceholder(variable_name="chat_history"),
                    ("human", "{input}"),
                ]
            )
            msg = await (prompt | self.llm).ainvoke(
                {"input": query, "chat_history": chat_history}
            )
            return str(getattr(msg, "content", msg)), []

        prompt = ChatPromptTemplate.from_messages(
            [
                ("system", self.escaped_system_prompt),
                MessagesPlaceholder(variable_name="chat_history"),
                ("human", "{input}"),
                MessagesPlaceholder(variable_name="agent_scratchpad"),
            ]
        )
        agent = create_openai_tools_agent(self.llm, tools, prompt)
        executor = AgentExecutor(
            agent=agent,
            tools=tools,
            verbose=False,
            return_intermediate_steps=True,
            handle_parsing_errors=True,
            max_iterations=15,
        )
        result = await executor.ainvoke(
            {"input": query, "chat_history": chat_history}
        )
        used_tools = [
            getattr(step[0], "tool", "tool")
            for step in result.get("intermediate_steps", [])
            if step
        ]
        return str(result.get("output", "")), used_tools


def create_langchain_agent(
    environ: Optional[Mapping[str, str]] = None,
) -> LangChainPlatformAgent:
    """Создаёт экземпляр LangChainPlatformAgent с валидацией конфигурации на старте."""
    return LangChainPlatformAgent(environ=environ)

from __future__ import annotations

import json
import os
import re
from typing import Any, Mapping, Optional

from google.adk.agents import Agent
from google.adk.models.lite_llm import LiteLlm

from mcp_config import (
    build_mcp_toolsets,
    ensure_header_safe,
    normalize_auth_scheme,
)


def resolve_litellm_model(raw_model: str | None) -> str:
    """Добавляет префикс hosted_vllm/ для LiteLLM, если платформа передала имя модели без него."""
    model = (raw_model or "").strip()
    if model and not model.startswith("hosted_vllm/"):
        return f"hosted_vllm/{model}"
    return model


def sanitize_adk_agent_name(raw_name: str | None, default: str = "Work_Agent") -> str:
    """Приводит AGENT_NAME к валидному Python-идентификатору для Google ADK Agent."""
    cleaned = re.sub(r"[^A-Za-z0-9_]", "_", (raw_name or "").strip())
    if not cleaned:
        return default
    if cleaned[0].isdigit():
        return f"agent_{cleaned}"
    return cleaned


def build_llm_kwargs(environ: Optional[Mapping[str, str]] = None) -> dict[str, Any]:
    """Формирует параметры вызова LiteLlm с учётом LLM_AUTH_SCHEME, ENTITY_ID, LLM_HEADERS_JSON и лимитов."""
    env = os.environ if environ is None else environ
    kwargs: dict[str, Any] = {
        "model": resolve_litellm_model(env.get("LLM_MODEL")),
        "api_base": (env.get("LLM_API_BASE") or "").strip() or None,
        "api_key": (env.get("LLM_API_KEY") or "").strip() or None,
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
    if kwargs["api_key"] and not has_explicit_auth and auth_scheme != "Bearer":
        headers["Authorization"] = (
            f"{auth_scheme} {ensure_header_safe(kwargs['api_key'], 'LLM_API_KEY')}"
        )

    if headers:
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


llm_model = LiteLlm(**build_llm_kwargs())

worker_agent = Agent(
    model=llm_model,
    name=sanitize_adk_agent_name(os.getenv("AGENT_NAME")),
    description=(os.getenv("AGENT_DESCRIPTION") or "").strip() or "This agent do work",
    instruction=os.getenv("AGENT_SYSTEM_PROMPT") or "",
    tools=build_mcp_toolsets(),
)

root_agent = worker_agent

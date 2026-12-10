from __future__ import annotations
import os

from google.adk.agents import Agent
from google.adk.models.lite_llm import LiteLlm

from mcp_config import build_mcp_toolsets


def resolve_litellm_model(raw_model: str | None) -> str:
    """Добавляет префикс hosted_vllm/ для LiteLLM, если платформа передала имя модели без него."""
    model = (raw_model or "").strip()
    if model and not model.startswith("hosted_vllm/"):
        return f"hosted_vllm/{model}"
    return model


llm_model = LiteLlm(
    model=resolve_litellm_model(os.getenv("LLM_MODEL")),
    api_base=os.getenv("LLM_API_BASE"),
    api_key=os.getenv("LLM_API_KEY"),
)

worker_agent = Agent(
    model=llm_model,
    name=os.getenv("AGENT_NAME", "Work_Agent").replace(" ", "_").replace("-", "_"),
    description=os.getenv("AGENT_DESCRIPTION", "This agent do work"),
    instruction=os.getenv("AGENT_SYSTEM_PROMPT") or "",
    tools=build_mcp_toolsets(),
)

root_agent = worker_agent

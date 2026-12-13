"""Определение CrewAI crew по контракту платформы Cloud.ru AI Agents."""

from __future__ import annotations

import os
from typing import Mapping, Optional

os.environ.setdefault("CREWAI_DISABLE_TELEMETRY", "true")
os.environ.setdefault("OTEL_SDK_DISABLED", "false")
os.environ.setdefault("CREWAI_STORAGE_DIR", "/tmp/crewai")

from crewai import Crew, LLM, Process

from agents import (
    DEFAULT_SYSTEM_PROMPT,
    PlatformCrewLLM,
    build_crewai_llm_kwargs,
    build_crewai_mcp_tools,
    create_crew_agents,
)
from mcp_config import build_mcp_servers
from tasks import create_tasks


class CrewPlatformAgent:
    """Обёртка над CrewAI с валидацией LLM/MCP конфигурации и динамической загрузкой MCP-инструментов."""

    def __init__(self, environ: Optional[Mapping[str, str]] = None) -> None:
        env = os.environ if environ is None else environ
        self.llm = PlatformCrewLLM(**build_crewai_llm_kwargs(env))
        self.mcp_servers = build_mcp_servers(env)
        self.system_prompt = (
            (env.get("AGENT_SYSTEM_PROMPT") or "").strip() or DEFAULT_SYSTEM_PROMPT
        )

    def run_sync(
        self, query: str, chat_history: Optional[list[tuple[str, str]]] = None
    ) -> str:
        tools = build_crewai_mcp_tools(self.mcp_servers)
        agents = create_crew_agents(self.llm, tools, self.system_prompt)
        tasks = create_tasks(agents)
        crew = Crew(
            agents=agents,
            tasks=tasks,
            process=Process.sequential,
            verbose=False,
        )
        if chat_history:
            history_text = "\n".join(
                f"{'Пользователь' if role == 'user' else 'Ассистент'}: {text}"
                for role, text in chat_history
            )
        else:
            history_text = "Нет предыдущих сообщений."

        result = crew.kickoff(
            inputs={"query": query, "chat_history": history_text}
        )
        raw_text = getattr(result, "raw", None)
        if isinstance(raw_text, str) and raw_text.strip():
            return raw_text.strip()
        return str(result) if result else ""


def create_crew(
    environ: Optional[Mapping[str, str]] = None,
) -> CrewPlatformAgent:
    """Создаёт экземпляр CrewPlatformAgent с валидацией конфигурации на старте."""
    return CrewPlatformAgent(environ=environ)

"""Обертка Strands Agents агента для A2A протокола."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, AsyncGenerator, Dict

from strands import Agent

from agent import StrandsPlatformAgent

logger = logging.getLogger(__name__)


class StrandsA2AWrapper:
    """Обертка для преобразования Strands Agents агента в A2A-совместимый интерфейс."""

    SUPPORTED_CONTENT_TYPES = ["text", "text/plain"]

    def __init__(self, platform_agent: StrandsPlatformAgent):
        self.platform_agent = platform_agent
        self.sessions: Dict[str, Agent] = {}
        self.session_locks: Dict[str, asyncio.Lock] = {}

    async def _get_or_create_session_agent(self, session_id: str) -> Agent:
        if session_id not in self.sessions:
            self.sessions[session_id] = await asyncio.to_thread(
                self.platform_agent.create_session_agent
            )
            self.session_locks[session_id] = asyncio.Lock()
        return self.sessions[session_id]

    async def invoke(self, query: str, session_id: str) -> Dict[str, Any]:
        """Выполняет запрос к сессионному агенту Strands и возвращает результат."""
        try:
            session_agent = await self._get_or_create_session_agent(session_id)
            lock = self.session_locks[session_id]
            async with lock:
                result = await session_agent.invoke_async(query)
            output = str(result).strip() if result is not None else ""
            return {
                "is_task_complete": True,
                "require_user_input": False,
                "content": output,
                "is_error": False,
                "is_event": False,
            }
        except Exception as exc:
            logger.error("Error in invoke: %s", exc, exc_info=True)
            return {
                "is_task_complete": True,
                "require_user_input": False,
                "content": f"Ошибка: {exc}",
                "is_error": True,
                "is_event": False,
            }

    async def stream(
        self, query: str, session_id: str
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """Выполняет запрос к агенту Strands и отправляет финальный результат в A2A."""
        result = await self.invoke(query, session_id)
        yield result

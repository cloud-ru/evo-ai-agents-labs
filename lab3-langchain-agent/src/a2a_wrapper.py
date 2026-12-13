"""Обертка LangChain агента для A2A протокола."""

from __future__ import annotations

import logging
from typing import Any, AsyncGenerator, Dict

from agent import LangChainPlatformAgent

logger = logging.getLogger(__name__)


class LangChainA2AWrapper:
    """Обертка для преобразования LangChain агента в A2A-совместимый интерфейс."""

    SUPPORTED_CONTENT_TYPES = ["text", "text/plain"]

    def __init__(self, platform_agent: LangChainPlatformAgent):
        self.platform_agent = platform_agent
        self.sessions: Dict[str, list[tuple[str, str]]] = {}

    def _get_session_history(self, session_id: str) -> list[tuple[str, str]]:
        if session_id not in self.sessions:
            self.sessions[session_id] = []
        return self.sessions[session_id]

    async def invoke(self, query: str, session_id: str) -> Dict[str, Any]:
        """Выполняет запрос к агенту и возвращает результат."""
        try:
            chat_history = self._get_session_history(session_id)
            output, _ = await self.platform_agent.ainvoke(query, list(chat_history))
            chat_history.append(("human", query))
            chat_history.append(("assistant", output))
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
        """Выполняет запрос к агенту с отправкой промежуточных событий инструментов и финального ответа."""
        try:
            chat_history = self._get_session_history(session_id)
            output, used_tools = await self.platform_agent.ainvoke(
                query, list(chat_history)
            )
            for tool_name in used_tools:
                yield {
                    "is_task_complete": False,
                    "require_user_input": False,
                    "content": f"Использован инструмент: {tool_name}",
                    "is_error": False,
                    "is_event": True,
                }

            chat_history.append(("human", query))
            chat_history.append(("assistant", output))

            yield {
                "is_task_complete": True,
                "require_user_input": False,
                "content": output,
                "is_error": False,
                "is_event": False,
            }
        except Exception as exc:
            logger.error("Error in stream: %s", exc, exc_info=True)
            yield {
                "is_task_complete": True,
                "require_user_input": False,
                "content": f"Ошибка: {exc}",
                "is_error": True,
                "is_event": False,
            }

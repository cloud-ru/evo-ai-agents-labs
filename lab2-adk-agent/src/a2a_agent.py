from typing import Any, AsyncGenerator, Dict
import asyncio
import logging

from google.adk import Runner
from google.adk.artifacts import InMemoryArtifactService
from google.adk.auth.credential_service.in_memory_credential_service import (
    InMemoryCredentialService,
)
from google.adk.memory import InMemoryMemoryService
from google.adk.sessions import InMemorySessionService, Session
from google.genai import types

from agent import worker_agent

logger = logging.getLogger("agent_logger")


class A2Aagent:
    def __init__(self):
        self.agent = worker_agent
        self.runner = Runner(
            app_name=self.agent.name,
            agent=self.agent,
            artifact_service=InMemoryArtifactService(),
            session_service=InMemorySessionService(),
            memory_service=InMemoryMemoryService(),
            credential_service=InMemoryCredentialService(),
        )

    async def get_session(self, session_id: str) -> Session:
        session = await self.runner.session_service.get_session(
            app_name=self.agent.name,
            user_id="a2a_user",
            session_id=session_id,
        )

        if session is None:
            session = await self.runner.session_service.create_session(
                app_name=self.agent.name,
                user_id="a2a_user",
                session_id=session_id,
            )

        return session

    async def invoke(self, query: str, session_id: str) -> Dict[str, Any]:
        """Execute the agent and return the final response."""
        session = await self.get_session(session_id)

        content = types.Content(
            role="user",
            parts=[types.Part.from_text(text=query)],
        )
        last_event = None
        async for event in self.runner.run_async(
            user_id=session.user_id, session_id=session.id, new_message=content
        ):
            last_event = event

        parts = (
            (last_event.content.parts or [])
            if (last_event and last_event.content)
            else []
        )
        response = "\n".join(p.text for p in parts if p.text)

        return {
            "is_task_complete": True,
            "require_user_input": False,
            "content": response,
            "is_error": False,
            "is_event": False,
        }

    async def stream(
        self, query: str, session_id: str
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """Stream the agent's processing and responses."""
        session = await self.get_session(session_id)

        content = types.Content(
            role="user",
            parts=[types.Part.from_text(text=query)],
        )
        last_event = None
        async for event in self.runner.run_async(
            user_id=session.user_id, session_id=session.id, new_message=content
        ):
            event_parts = (event.content.parts or []) if event.content else []
            for part in event_parts:
                if (
                    part.function_call is not None
                    and part.function_call.args
                    and "short_info_to_user_what_you_do" in part.function_call.args
                ):
                    yield {
                        "is_task_complete": True,
                        "require_user_input": False,
                        "content": part.function_call.args[
                            "short_info_to_user_what_you_do"
                        ],
                        "is_error": False,
                        "is_event": True,
                    }

            last_event = event

        final_parts = (
            (last_event.content.parts or [])
            if (last_event and last_event.content)
            else []
        )
        response = "\n".join(p.text for p in final_parts if p.text)

        yield {
            "is_task_complete": True,
            "require_user_input": False,
            "content": response,
            "is_error": False,
            "is_event": False,
        }

    def sync_invoke(self, query: str, session_id: str) -> Dict[str, Any]:
        """Synchronous wrapper for invoke."""
        return asyncio.run(self.invoke(query, session_id))

    SUPPORTED_CONTENT_TYPES = ["text", "text/plain"]

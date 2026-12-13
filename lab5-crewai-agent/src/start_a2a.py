"""Точка входа для запуска CrewAI crew через A2A протокол."""

import atexit
import logging
import os

os.environ.setdefault("CREWAI_DISABLE_TELEMETRY", "true")
os.environ.setdefault("OTEL_SDK_DISABLED", "false")
os.environ.setdefault("CREWAI_STORAGE_DIR", "/tmp/crewai")

from dotenv import load_dotenv

load_dotenv()

from a2a.server.apps import A2AStarletteApplication
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.tasks import InMemoryTaskStore
from a2a.types import AgentCapabilities, AgentCard
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from telemetry import W3CTraceContextMiddleware, setup_telemetry

LOG_LEVEL = (os.getenv("LOG_LEVEL") or "INFO").strip().upper()
logging.basicConfig(
    level=getattr(logging, LOG_LEVEL, logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger(__name__)


async def health_live(_request: Request) -> JSONResponse:
    return JSONResponse({"status": "ok"})


async def health_ready(_request: Request) -> JSONResponse:
    return JSONResponse({"status": "ready"})


def resolve_agent_url(port: int) -> str:
    return (
        (os.getenv("AGENT_URL") or "").strip()
        or (os.getenv("URL_AGENT") or "").strip()
        or f"http://localhost:{port}"
    )


def main() -> None:
    """Основная функция запуска сервера."""
    try:
        tracer_provider = setup_telemetry()
        if tracer_provider is not None:
            atexit.register(tracer_provider.shutdown)

        from a2a_wrapper import CrewAIA2AWrapper
        from agent_task_manager import CrewAIAgentExecutor
        from crew import create_crew

        host = (os.getenv("HOST") or "").strip() or "0.0.0.0"
        port = int((os.getenv("PORT") or "").strip() or "8000")
        agent_url = resolve_agent_url(port)

        platform_crew = create_crew()
        agent_wrapper = CrewAIA2AWrapper(platform_crew)
        agent_executor_a2a = CrewAIAgentExecutor(agent_wrapper)

        capabilities = AgentCapabilities(streaming=True)
        agent_card = AgentCard(
            name=(os.getenv("AGENT_NAME") or "").strip() or "CrewAI Agent",
            description=(os.getenv("AGENT_DESCRIPTION") or "").strip()
            or "CrewAI Agent для AI Agents платформы",
            url=agent_url,
            version=(os.getenv("AGENT_VERSION") or "").strip() or "1.0.0",
            default_input_modes=agent_wrapper.SUPPORTED_CONTENT_TYPES,
            default_output_modes=agent_wrapper.SUPPORTED_CONTENT_TYPES,
            capabilities=capabilities,
            skills=[],
        )

        request_handler = DefaultRequestHandler(
            agent_executor=agent_executor_a2a,
            task_store=InMemoryTaskStore(),
        )
        server = A2AStarletteApplication(
            agent_card=agent_card,
            http_handler=request_handler,
        )
        health_routes = [
            Route("/health", health_live, methods=["GET"]),
            Route("/health/live", health_live, methods=["GET"]),
            Route("/health/ready", health_ready, methods=["GET"]),
        ]
        app = server.build(routes=health_routes)
        if tracer_provider is not None:
            app.add_middleware(W3CTraceContextMiddleware)

        import uvicorn

        logger.info("Starting CrewAI Agent server on %s:%d", host, port)
        uvicorn.run(app, host=host, port=port)
    except Exception as exc:
        logger.error("An error occurred during server startup: %s", exc, exc_info=True)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()

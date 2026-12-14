"""Настройка OpenTelemetry / OpenInference по контракту платформы Cloud.ru AI Agents."""

from __future__ import annotations

import logging
import os
from typing import Mapping, Optional
import uuid

os.environ.setdefault("CREWAI_DISABLE_TELEMETRY", "true")
os.environ.setdefault("OTEL_SDK_DISABLED", "false")
os.environ.setdefault("CREWAI_STORAGE_DIR", "/tmp/crewai")

from openinference.instrumentation import TraceConfig
from openinference.instrumentation.crewai import CrewAIInstrumentor
from opentelemetry import context as otel_context
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.trace.sampling import ALWAYS_ON, ParentBased
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from starlette.types import ASGIApp, Receive, Scope, Send

from mcp_config import ensure_header_safe, normalize_auth_scheme

logger = logging.getLogger(__name__)

PROJECT_RESOURCE_KEY = "cloud.ai-agents.project.id"
_INSTRUMENTED = False


def _parse_bool(value: Optional[str], *, default: bool) -> bool:
    if value is None or not value.strip():
        return default
    lowered = value.strip().lower()
    if lowered in {"1", "true", "yes"}:
        return True
    if lowered in {"0", "false", "no"}:
        return False
    raise ValueError(f"Invalid boolean value: {value!r}")


def _resolve_project_id(environ: Mapping[str, str], resource: Resource) -> Optional[str]:
    explicit_project = (environ.get("EVOLUTION_PROJECT_ID") or "").strip()
    resource_project = resource.attributes.get(PROJECT_RESOURCE_KEY)
    resource_project_str = str(resource_project).strip() if resource_project else ""

    candidate = explicit_project or resource_project_str
    if candidate:
        try:
            normalized = str(uuid.UUID(candidate))
            if (
                explicit_project
                and resource_project_str
                and normalized != str(uuid.UUID(resource_project_str))
            ):
                raise ValueError("Conflicting telemetry project IDs")
        except (ValueError, TypeError, AttributeError) as exc:
            raise ValueError("Invalid or conflicting telemetry project IDs") from exc
        return normalized

    legacy_namespace = (environ.get("OTEL_PROJECT_NAME") or "").strip()
    if legacy_namespace:
        try:
            return str(uuid.UUID(legacy_namespace.removeprefix("agent-project-")))
        except ValueError:
            return None

    return None


def setup_telemetry(
    environ: Optional[Mapping[str, str]] = None,
    *,
    default_service_name: str = "crewai-agent",
    instrument_framework: bool = True,
) -> Optional[TracerProvider]:
    """Настраивает OTLP HTTP экспорт трейсов и OpenInference-инструментацию CrewAI."""
    global _INSTRUMENTED
    env = os.environ if environ is None else environ

    if not _parse_bool(env.get("ENABLE_OTEL"), default=True):
        logger.info("OpenTelemetry export disabled via ENABLE_OTEL=false")
        return None

    explicit_traces_endpoint = (
        env.get("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT") or ""
    ).strip()
    base_endpoint = (env.get("OTEL_ENDPOINT") or "").strip().rstrip("/")
    trace_endpoint = explicit_traces_endpoint or (
        f"{base_endpoint}/v1/traces" if base_endpoint else ""
    )
    if not trace_endpoint:
        return None

    service_name = (
        (env.get("OTEL_SERVICE_NAME") or "").strip()
        or (env.get("AGENT_NAME") or "").strip()
        or default_service_name
    )

    resource_attributes: dict[str, str] = {
        "service.name": service_name,
        "service.namespace": "a2a-agent",
        "app.name": service_name,
    }
    for attr_key, raw_val in (
        ("agent.version", env.get("AGENT_VERSION")),
        ("llm.model", env.get("LLM_MODEL")),
        (
            "deployment.environment",
            env.get("CORE_AGENT_ENVIRONMENT") or env.get("ENVIRONMENT"),
        ),
    ):
        if raw_val and raw_val.strip():
            resource_attributes[attr_key] = raw_val.strip()

    resource = Resource.create(resource_attributes)
    project_id = _resolve_project_id(env, resource)
    if project_id:
        resource = resource.merge(Resource({PROJECT_RESOURCE_KEY: project_id}))

    api_key = (
        env.get("OTEL_API_KEY") or env.get("OTEL_ENDPOINT_API_KEY") or ""
    ).strip()
    auth_scheme = normalize_auth_scheme(env.get("OTEL_AUTH_SCHEME") or "Bearer")
    headers = (
        {"Authorization": f"{auth_scheme} {ensure_header_safe(api_key, 'OTEL API key')}"}
        if api_key
        else None
    )

    sampler = (
        None
        if (env.get("OTEL_TRACES_SAMPLER") or "").strip()
        else ParentBased(root=ALWAYS_ON, remote_parent_not_sampled=ALWAYS_ON)
    )
    tracer_provider = TracerProvider(resource=resource, sampler=sampler)
    tracer_provider.add_span_processor(
        BatchSpanProcessor(OTLPSpanExporter(endpoint=trace_endpoint, headers=headers))
    )
    trace.set_tracer_provider(tracer_provider)

    capture_content = _parse_bool(
        env.get("OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT"), default=True
    )
    if instrument_framework and not _INSTRUMENTED:
        trace_config = TraceConfig(
            hide_inputs=not capture_content,
            hide_outputs=not capture_content,
            hide_input_messages=not capture_content,
            hide_output_messages=not capture_content,
            hide_input_text=not capture_content,
            hide_output_text=not capture_content,
        )
        CrewAIInstrumentor().instrument(
            tracer_provider=tracer_provider,
            config=trace_config,
        )
        _INSTRUMENTED = True

    logger.info(
        "OpenTelemetry configured: traces_endpoint=%s service_name=%s credentials=%s",
        trace_endpoint,
        service_name,
        bool(api_key),
    )
    return tracer_provider


class W3CTraceContextMiddleware:
    """Извлекает входящий W3C traceparent для A2A-запросов, игнорируя /health*."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self._propagator = TraceContextTextMapPropagator()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("path", "").startswith("/health"):
            await self.app(scope, receive, send)
            return

        carrier = {
            key.decode("latin-1").lower(): val.decode("latin-1")
            for key, val in scope.get("headers", ())
        }
        if "traceparent" not in carrier:
            await self.app(scope, receive, send)
            return

        extracted = self._propagator.extract(carrier)
        span_ctx = trace.get_current_span(extracted).get_span_context()
        if not span_ctx.is_valid:
            await self.app(scope, receive, send)
            return

        token = otel_context.attach(extracted)
        try:
            await self.app(scope, receive, send)
        finally:
            otel_context.detach(token)

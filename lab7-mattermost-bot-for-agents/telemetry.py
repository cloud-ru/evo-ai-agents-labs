"""Настройка OpenTelemetry телеметрии для Mattermost A2A бота."""

from __future__ import annotations

import logging
from typing import Any, Optional

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from config import config

logger = logging.getLogger(__name__)

_tracer: Optional[trace.Tracer] = None


def _resolve_traces_endpoint(raw_endpoint: str) -> str:
    cleaned = raw_endpoint.strip().rstrip("/")
    if cleaned.endswith("/v1/traces"):
        return cleaned
    return f"{cleaned}/v1/traces"


def setup_telemetry() -> trace.Tracer:
    """Настраивает OpenTelemetry экспорт при наличии OTEL_EXPORTER_OTLP_ENDPOINT."""
    global _tracer

    if _tracer is not None:
        return _tracer

    if not config.OTEL_EXPORTER_OTLP_ENDPOINT:
        logger.info("OTEL_EXPORTER_OTLP_ENDPOINT не задан, экспорт трейсов отключён")
        _tracer = trace.get_tracer(__name__)
        return _tracer

    try:
        resource = Resource.create(
            {
                "service.name": config.OTEL_SERVICE_NAME,
                "service.type": "mattermost-bot",
            }
        )
        tracer_provider = TracerProvider(resource=resource)
        headers = (
            {"Authorization": f"{config.OTEL_AUTH_SCHEME} {config.OTEL_ENDPOINT_API_KEY}"}
            if config.OTEL_ENDPOINT_API_KEY
            else None
        )
        traces_endpoint = _resolve_traces_endpoint(config.OTEL_EXPORTER_OTLP_ENDPOINT)
        otlp_exporter = OTLPSpanExporter(endpoint=traces_endpoint, headers=headers)
        tracer_provider.add_span_processor(BatchSpanProcessor(otlp_exporter))
        trace.set_tracer_provider(tracer_provider)

        _tracer = trace.get_tracer(__name__)
        logger.info(
            "Телеметрия настроена: endpoint=%s, service=%s",
            traces_endpoint,
            config.OTEL_SERVICE_NAME,
        )
        return _tracer
    except Exception as exc:
        logger.error("Ошибка настройки телеметрии: %s", exc)
        _tracer = trace.NoOpTracer()
        return _tracer


def get_tracer() -> trace.Tracer:
    if _tracer is None:
        return setup_telemetry()
    return _tracer


def create_span(
    name: str,
    attributes: Optional[dict[str, Any]] = None,
    kind: trace.SpanKind = trace.SpanKind.INTERNAL,
) -> trace.Span:
    tracer = get_tracer()
    span = tracer.start_span(name, kind=kind)
    if attributes:
        for key, value in attributes.items():
            if value is not None:
                span.set_attribute(key, str(value))
    return span


def set_span_attribute(span: trace.Span, key: str, value: Any) -> None:
    if span and value is not None:
        try:
            span.set_attribute(key, str(value))
        except Exception as exc:
            logger.warning("Не удалось установить атрибут %s: %s", key, exc)

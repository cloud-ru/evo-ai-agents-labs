"""Тесты контракта платформы: MCP_SERVERS_JSON, MCP_{ID}_*, LLM_AUTH_SCHEME, OTEL_* и health."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import threading
import unittest
from unittest.mock import patch

from google.adk.tools.mcp_tool import StreamableHTTPConnectionParams
import litellm
from opentelemetry import trace
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
)
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from agent import build_llm_kwargs, resolve_litellm_model, sanitize_adk_agent_name
from mcp_config import (
    build_mcp_toolsets,
    normalize_mcp_id,
    parse_mcp_servers_json,
    resolve_iam_token_url,
)
from start_a2a import resolve_agent_url
from telemetry import W3CTraceContextMiddleware, setup_telemetry


class _MockIAMHandler(BaseHTTPRequestHandler):
    requests_log: list[dict] = []
    mode: str = "ok"

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        self.__class__.requests_log.append({"path": self.path, "body": body})

        if self.__class__.mode == "redirect":
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1:9/evil")
            self.end_headers()
            return

        payload = json.dumps(
            {"access_token": "iam-jwt-token-123", "expires_in": 600}
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format, *args):  # noqa: A002
        return


class MCPConfigTests(unittest.TestCase):
    def setUp(self):
        self._proxy_patch = patch.dict(
            os.environ, {"NO_PROXY": "*", "no_proxy": "*"}, clear=False
        )
        self._proxy_patch.start()
        self.addCleanup(self._proxy_patch.stop)

    def test_empty_and_missing_mcp_servers_json(self):
        self.assertEqual(parse_mcp_servers_json(None), [])
        self.assertEqual(parse_mcp_servers_json(""), [])
        self.assertEqual(parse_mcp_servers_json("   "), [])
        self.assertEqual(parse_mcp_servers_json("[]"), [])
        self.assertEqual(build_mcp_toolsets({}), [])
        self.assertEqual(build_mcp_toolsets({"MCP_SERVERS_JSON": "[]"}), [])

    def test_normalize_mcp_id(self):
        self.assertEqual(normalize_mcp_id("01j8zq-mcp.v1"), "01J8ZQ_MCP_V1")
        self.assertEqual(normalize_mcp_id("finance_server"), "FINANCE_SERVER")

    def test_streamable_http_configuration(self):
        env = {
            "MCP_SERVERS_JSON": json.dumps(
                [
                    {
                        "name": "finance",
                        "id": "01j8zq",
                        "url": "https://01j8zq-mcp-server.ai-agent.inference.cloud.ru/mcp",
                        "allowed_tools": ["loan_schedule_annuity"],
                    }
                ]
            )
        }
        toolsets = build_mcp_toolsets(env)
        self.assertEqual(len(toolsets), 1)
        self.assertIsInstance(
            toolsets[0]._connection_params, StreamableHTTPConnectionParams
        )
        self.assertEqual(toolsets[0].tool_filter, ["loan_schedule_annuity"])
        self.assertEqual(toolsets[0]._connection_params.timeout, 30.0)
        self.assertEqual(toolsets[0]._connection_params.sse_read_timeout, 300.0)

    def test_absent_or_empty_allowed_tools_is_fail_closed(self):
        for declaration in (
            {
                "name": "empty-tools",
                "id": "srv-1",
                "url": "https://srv-1-mcp-server.ai-agent.inference.cloud.ru/mcp",
                "allowed_tools": [],
            },
            {
                "name": "omitted-tools",
                "id": "srv-2",
                "url": "https://srv-2-mcp-server.ai-agent.inference.cloud.ru/mcp",
            },
        ):
            with self.subTest(name=declaration["name"]):
                env = {"MCP_SERVERS_JSON": json.dumps([declaration])}
                self.assertEqual(build_mcp_toolsets(env), [])

    def test_api_key_auth_common_headers_and_reserved_headers(self):
        env = {
            "ENTITY_ID": "agent-uuid-42",
            "MCP_HEADERS_JSON": json.dumps(
                {"X-Custom": "val", "Authorization": "Bearer should-be-overridden"}
            ),
            "MCP_SERVERS_JSON": json.dumps(
                [
                    {
                        "name": "docs",
                        "id": "01j8-zr",
                        "url": "https://docs-mcp-server.ai-agent.inference.cloud.ru/mcp",
                        "auth_type": "api_key",
                        "allowed_tools": ["search_docs"],
                    }
                ]
            ),
            "MCP_01J8_ZR_API_KEY": "secret-api-key-999",
        }
        toolsets = build_mcp_toolsets(env)
        self.assertEqual(len(toolsets), 1)
        headers = toolsets[0]._header_provider(None)
        self.assertEqual(headers["Authorization"], "Api-Key secret-api-key-999")
        self.assertEqual(headers["X-Internal-Entity-ID"], "agent-uuid-42")
        self.assertEqual(headers["X-Custom"], "val")

        bad_env = {
            **env,
            "MCP_HEADERS_JSON": json.dumps({"Mcp-Session-Id": "forged"}),
        }
        with self.assertRaisesRegex(ValueError, "reserved transport header"):
            build_mcp_toolsets(bad_env)

    def test_missing_api_key_fails_fast_even_when_allowed_tools_empty(self):
        env = {
            "MCP_SERVERS_JSON": json.dumps(
                [
                    {
                        "name": "docs",
                        "id": "01j8-zr",
                        "url": "https://docs-mcp-server.ai-agent.inference.cloud.ru/mcp",
                        "auth_type": "api_key",
                        "allowed_tools": [],
                    }
                ]
            )
        }
        with self.assertRaisesRegex(ValueError, "MCP_01J8_ZR_API_KEY"):
            build_mcp_toolsets(env)

    def test_token_auth_iam_exchange_caching_and_redirect_refusal(self):
        _MockIAMHandler.requests_log = []
        _MockIAMHandler.mode = "ok"
        server = ThreadingHTTPServer(("127.0.0.1", 0), _MockIAMHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            env = {
                "IAM_PUBLIC_API_ENDPOINT": f"http://127.0.0.1:{port}",
                "MCP_SERVERS_JSON": json.dumps(
                    [
                        {
                            "name": "web-searcher",
                            "id": "01J8ZQ",
                            "url": "https://example-mcp-server.ai-agent.inference.cloud.ru/mcp",
                            "auth_type": "token",
                            "allowed_tools": ["search_news"],
                        }
                    ]
                ),
                "MCP_01J8ZQ_SERVICE_ACCOUNT_KEY_ID": "sa-key-id",
                "MCP_01J8ZQ_SERVICE_ACCOUNT_KEY_SECRET": "sa-key-secret",
            }
            self.assertEqual(
                resolve_iam_token_url(env), f"http://127.0.0.1:{port}/api/v1/auth/token"
            )
            toolsets = build_mcp_toolsets(env)
            self.assertEqual(len(toolsets), 1)

            h1 = toolsets[0]._header_provider(None)
            h2 = toolsets[0]._header_provider(None)
            self.assertEqual(h1["Authorization"], "Bearer iam-jwt-token-123")
            self.assertEqual(h2["Authorization"], "Bearer iam-jwt-token-123")
            self.assertEqual(len(_MockIAMHandler.requests_log), 1)
            self.assertEqual(
                _MockIAMHandler.requests_log[0],
                {
                    "path": "/api/v1/auth/token",
                    "body": {"keyId": "sa-key-id", "secret": "sa-key-secret"},
                },
            )

            _MockIAMHandler.mode = "redirect"
            toolsets_redirect = build_mcp_toolsets(env)
            with self.assertRaises(ConnectionError):
                toolsets_redirect[0]._header_provider(None)
        finally:
            server.shutdown()
            server.server_close()

    def test_colliding_ids_and_duplicate_names_rejected(self):
        with self.assertRaisesRegex(ValueError, "Colliding MCP server IDs"):
            parse_mcp_servers_json(
                json.dumps(
                    [
                        {"name": "s1", "id": "a-b", "url": "https://s1.example.com/mcp"},
                        {"name": "s2", "id": "a_b", "url": "https://s2.example.com/mcp"},
                    ]
                )
            )
        with self.assertRaisesRegex(ValueError, "Duplicate MCP server name"):
            parse_mcp_servers_json(
                json.dumps(
                    [
                        {"name": "dup", "id": "s1", "url": "https://s1.example.com/mcp"},
                        {"name": "dup", "id": "s2", "url": "https://s2.example.com/mcp"},
                    ]
                )
            )


class LLMAndAgentConfigTests(unittest.TestCase):
    def setUp(self):
        self._proxy_patch = patch.dict(
            os.environ, {"NO_PROXY": "*", "no_proxy": "*"}, clear=False
        )
        self._proxy_patch.start()
        self.addCleanup(self._proxy_patch.stop)

    def test_resolve_litellm_model_prefix(self):
        self.assertEqual(
            resolve_litellm_model("GigaChat/GigaChat-4-37B-A3"),
            "hosted_vllm/GigaChat/GigaChat-4-37B-A3",
        )
        self.assertEqual(
            resolve_litellm_model("hosted_vllm/GigaChat/GigaChat-4-37B-A3"),
            "hosted_vllm/GigaChat/GigaChat-4-37B-A3",
        )
        self.assertEqual(
            resolve_litellm_model("openai/gpt-oss-120b"),
            "hosted_vllm/openai/gpt-oss-120b",
        )
        self.assertEqual(resolve_litellm_model(None), "")

    def test_sanitize_adk_agent_name_and_agent_url(self):
        self.assertEqual(
            sanitize_adk_agent_name("agent-compare-serious-543cb"),
            "agent_compare_serious_543cb",
        )
        self.assertEqual(sanitize_adk_agent_name("123-bot"), "agent_123_bot")
        self.assertEqual(sanitize_adk_agent_name(""), "Work_Agent")

        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(resolve_agent_url(8080), "http://localhost:8080")
        with patch.dict(
            os.environ,
            {"URL_AGENT": "https://u-agent.cloud.ru", "AGENT_URL": "https://a-agent.cloud.ru"},
            clear=True,
        ):
            self.assertEqual(resolve_agent_url(8000), "https://a-agent.cloud.ru")

    def test_llm_auth_scheme_and_entity_headers_on_real_wire(self):
        seen_headers: list[dict[str, str]] = []

        class _MockVLLM(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                _ = self.rfile.read(int(self.headers.get("Content-Length", "0")))
                seen_headers.append({k.lower(): v for k, v in self.headers.items()})
                body = json.dumps(
                    {
                        "id": "chatcmpl-1",
                        "object": "chat.completion",
                        "created": 1,
                        "model": "qwen3-8-flash-next2",
                        "choices": [
                            {
                                "index": 0,
                                "message": {"role": "assistant", "content": "ok"},
                                "finish_reason": "stop",
                            }
                        ],
                    }
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format, *args):  # noqa: A002
                return

        server = ThreadingHTTPServer(("127.0.0.1", 0), _MockVLLM)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            kwargs = build_llm_kwargs(
                {
                    "LLM_MODEL": "qwen3-8-flash-next2",
                    "LLM_API_BASE": f"http://127.0.0.1:{server.server_port}/v1",
                    "LLM_API_KEY": "ml-inference-key",
                    "LLM_AUTH_SCHEME": "Api-Key",
                    "ENTITY_ID": "entity-777",
                    "LLM_TEMPERATURE": "0.2",
                    "LLM_MAX_TOKENS": "512",
                }
            )
            self.assertEqual(kwargs["temperature"], 0.2)
            self.assertEqual(kwargs["max_tokens"], 512)
            resp = litellm.completion(
                messages=[{"role": "user", "content": "ping"}],
                **kwargs,
            )
            self.assertEqual(resp.choices[0].message.content, "ok")
            self.assertEqual(len(seen_headers), 1)
            self.assertEqual(
                seen_headers[0].get("authorization"), "Api-Key ml-inference-key"
            )
            self.assertEqual(
                seen_headers[0].get("x-internal-entity-id"), "entity-777"
            )
        finally:
            server.shutdown()
            server.server_close()


class TelemetryContractTests(unittest.TestCase):
    def setUp(self):
        self._proxy_patch = patch.dict(
            os.environ, {"NO_PROXY": "*", "no_proxy": "*"}, clear=False
        )
        self._proxy_patch.start()
        self.addCleanup(self._proxy_patch.stop)

    def test_otlp_export_resource_tenancy_auth_and_unsampled_parent(self):
        received_requests: list[tuple[dict[str, str], ExportTraceServiceRequest]] = []

        class _MockCollector(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
                proto_req = ExportTraceServiceRequest.FromString(raw)
                headers = {k.lower(): v for k, v in self.headers.items()}
                headers[":path"] = self.path
                received_requests.append((headers, proto_req))
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, format, *args):  # noqa: A002
                return

        collector = ThreadingHTTPServer(("127.0.0.1", 0), _MockCollector)
        thread = threading.Thread(target=collector.serve_forever, daemon=True)
        thread.start()
        project_uuid = "2de35aa8-4439-4fd0-8a59-f9e860f4aeca"
        trace_id = "33333333333333333333333333333333"
        parent_id = "4444444444444444"

        try:
            self.assertIsNone(
                setup_telemetry(
                    {
                        "ENABLE_OTEL": "false",
                        "OTEL_ENDPOINT": f"http://127.0.0.1:{collector.server_port}",
                    },
                    instrument_adk=False,
                )
            )

            provider = setup_telemetry(
                {
                    "ENABLE_OTEL": "true",
                    "OTEL_ENDPOINT": f"http://127.0.0.1:{collector.server_port}",
                    "OTEL_ENDPOINT_API_KEY": "otel-secret-key",
                    "OTEL_AUTH_SCHEME": "Api-Key",
                    "OTEL_PROJECT_NAME": f"agent-project-{project_uuid}",
                    "AGENT_NAME": "agent-compare-serious-543cb",
                    "AGENT_VERSION": "1.0.0",
                    "LLM_MODEL": "GigaChat/GigaChat-4-37B-A3",
                },
                instrument_adk=False,
            )
            self.assertIsNotNone(provider)
            tracer = provider.get_tracer("test")

            async def a2a_endpoint(_req):
                with tracer.start_as_current_span("adk.agent.run"):
                    return JSONResponse({"ok": True})

            async def health_ready(_req):
                return JSONResponse({"status": "ready"})

            app = Starlette(
                routes=[
                    Route("/", a2a_endpoint, methods=["POST"]),
                    Route("/health/ready", health_ready, methods=["GET"]),
                ]
            )
            app.add_middleware(W3CTraceContextMiddleware)

            with TestClient(app) as client:
                # Health check с traceparent не должен порождать спанов
                r_health = client.get(
                    "/health/ready",
                    headers={"traceparent": f"00-{trace_id}-{parent_id}-00"},
                )
                self.assertEqual(r_health.status_code, 200)

                # A2A вызов с unsampled traceparent (00 от Knative queue-proxy) должен записаться
                r_a2a = client.post(
                    "/",
                    json={},
                    headers={"traceparent": f"00-{trace_id}-{parent_id}-00"},
                )
                self.assertEqual(r_a2a.status_code, 200)

            self.assertTrue(provider.force_flush())
            provider.shutdown()

            self.assertEqual(len(received_requests), 1)
            hdrs, proto_payload = received_requests[0]
            self.assertEqual(hdrs[":path"], "/v1/traces")
            self.assertEqual(hdrs.get("authorization"), "Api-Key otel-secret-key")

            res_attrs = {
                a.key: a.value.string_value
                for a in proto_payload.resource_spans[0].resource.attributes
            }
            self.assertEqual(res_attrs.get("cloud.ai-agents.project.id"), project_uuid)
            self.assertEqual(
                res_attrs.get("service.name"), "agent-compare-serious-543cb"
            )
            self.assertEqual(res_attrs.get("app.name"), "agent-compare-serious-543cb")
            self.assertEqual(res_attrs.get("service.namespace"), "a2a-agent")

            spans = proto_payload.resource_spans[0].scope_spans[0].spans
            self.assertEqual(len(spans), 1)
            self.assertEqual(spans[0].name, "adk.agent.run")
            self.assertEqual(spans[0].trace_id.hex(), trace_id)
            self.assertEqual(spans[0].parent_span_id.hex(), parent_id)
        finally:
            trace._TRACER_PROVIDER = None  # noqa: SLF001
            collector.shutdown()
            collector.server_close()


if __name__ == "__main__":
    unittest.main()

"""Unit-тесты платформенного контракта MCP, LLM и OTel для lab3-langchain-agent."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import sys
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src")))

from agent import build_chat_openai_kwargs, resolve_openai_model  # noqa: E402
from mcp_config import (  # noqa: E402
    build_mcp_servers,
    json_schema_to_pydantic_model,
    normalize_mcp_id,
    parse_mcp_servers_json,
)
from start_a2a import resolve_agent_url  # noqa: E402
from telemetry import setup_telemetry  # noqa: E402


class PlatformContractTests(unittest.TestCase):
    def test_mcp_config_fail_closed_and_auth_headers(self) -> None:
        self.assertEqual(normalize_mcp_id("finance-mcp.v1"), "FINANCE_MCP_V1")
        self.assertEqual(parse_mcp_servers_json(""), [])

        raw_no_tools = json.dumps(
            [{"name": "fin", "id": "fin-1", "url": "https://example.com/mcp"}]
        )
        self.assertEqual(build_mcp_servers({"MCP_SERVERS_JSON": raw_no_tools}), [])

        raw_api_key = json.dumps(
            [
                {
                    "name": "fin",
                    "id": "fin-1",
                    "url": "https://example.com/mcp",
                    "auth_type": "api_key",
                    "allowed_tools": ["loan_schedule_annuity"],
                }
            ]
        )
        with self.assertRaises(ValueError):
            build_mcp_servers({"MCP_SERVERS_JSON": raw_api_key})

        servers = build_mcp_servers(
            {
                "MCP_SERVERS_JSON": raw_api_key,
                "MCP_FIN_1_API_KEY": "secret-123",
                "ENTITY_ID": "entity-abc",
                "MCP_HEADERS_JSON": '{"X-Trace": "yes"}',
            }
        )
        self.assertEqual(len(servers), 1)
        self.assertEqual(
            servers[0].build_headers(),
            {
                "X-Internal-Entity-ID": "entity-abc",
                "X-Trace": "yes",
                "Authorization": "Api-Key secret-123",
            },
        )

    def test_json_schema_to_pydantic_model(self) -> None:
        schema = {
            "type": "object",
            "properties": {
                "principal": {"type": "number", "description": "Loan amount"},
                "months": {"type": "integer"},
                "start_date": {"anyOf": [{"type": "string"}, {"type": "null"}]},
            },
            "required": ["principal", "months"],
        }
        model_cls = json_schema_to_pydantic_model("loan_schedule_annuity", schema)
        inst = model_cls(principal=100000, months=12)
        self.assertEqual(inst.principal, 100000.0)
        self.assertEqual(inst.months, 12)
        self.assertIsNone(inst.start_date)

    def test_llm_kwargs_and_agent_url(self) -> None:
        self.assertEqual(
            resolve_openai_model("hosted_vllm/Qwen/Qwen3-Coder-480B-A35B-Instruct"),
            "Qwen/Qwen3-Coder-480B-A35B-Instruct",
        )
        kwargs = build_chat_openai_kwargs(
            {
                "LLM_MODEL": "hosted_vllm/qwen3-8-flash-next2",
                "LLM_API_BASE": "https://example.com/v1",
                "LLM_API_KEY": "ml-key",
                "LLM_AUTH_SCHEME": "Api-Key",
                "ENTITY_ID": "ent-42",
                "LLM_TEMPERATURE": "0.2",
                "LLM_MAX_TOKENS": "512",
            }
        )
        self.assertEqual(kwargs["model"], "qwen3-8-flash-next2")
        self.assertEqual(kwargs["temperature"], 0.2)
        self.assertEqual(kwargs["max_tokens"], 512)
        self.assertEqual(
            kwargs["default_headers"],
            {
                "X-Internal-Entity-ID": "ent-42",
                "Authorization": "Api-Key ml-key",
            },
        )

        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(resolve_agent_url(8000), "http://localhost:8000")

    def test_otel_export_and_project_id(self) -> None:
        received: list[tuple[str, dict[str, str], bytes]] = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                ln = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(ln)
                received.append(
                    (self.path, {k.lower(): v for k, v in self.headers.items()}, body)
                )
                self.send_response(200)
                self.end_headers()

            def log_message(self, *args):  # noqa: ANN002
                return

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            proj = "2de35aa8-4439-4fd0-8a59-f9e860f4aeca"
            provider = setup_telemetry(
                {
                    "ENABLE_OTEL": "true",
                    "OTEL_ENDPOINT": f"http://127.0.0.1:{srv.server_address[1]}",
                    "OTEL_ENDPOINT_API_KEY": "otel-secret",
                    "OTEL_AUTH_SCHEME": "Api-Key",
                    "OTEL_PROJECT_NAME": f"agent-project-{proj}",
                    "AGENT_NAME": "lc-test-agent",
                },
                instrument_framework=False,
            )
            self.assertIsNotNone(provider)
            assert provider is not None
            with provider.get_tracer("test").start_as_current_span("ping"):
                pass
            provider.force_flush()
            provider.shutdown()
            self.assertEqual(len(received), 1)
            self.assertEqual(received[0][0], "/v1/traces")
            self.assertEqual(received[0][1].get("authorization"), "Api-Key otel-secret")
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()

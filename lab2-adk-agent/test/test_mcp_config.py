"""Тесты парсинга MCP_SERVERS_JSON, авторизации MCP_{ID}_* и health-эндпоинтов."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import threading
import unittest

from google.adk.tools.mcp_tool import SseConnectionParams, StreamableHTTPConnectionParams

from agent import resolve_litellm_model
from mcp_config import (
    build_mcp_toolsets,
    normalize_mcp_id,
    parse_mcp_servers_json,
    resolve_iam_token_url,
)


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

        payload = json.dumps({"access_token": "iam-jwt-token-123", "expires_in": 600}).encode(
            "utf-8"
        )
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format, *args):  # noqa: A002
        return


class MCPConfigTests(unittest.TestCase):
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

    def test_streamable_http_and_sse_transport_selection(self):
        env = {
            "MCP_SERVERS_JSON": json.dumps(
                [
                    {
                        "name": "finance",
                        "id": "01j8zq",
                        "url": "https://01j8zq-mcp-server.ai-agent.inference.cloud.ru/mcp",
                        "allowed_tools": ["loan_schedule_annuity"],
                    },
                    {
                        "name": "legacy",
                        "id": "01j8zr",
                        "url": "https://legacy.example.com/sse",
                        "allowed_tools": ["ping"],
                    },
                ]
            )
        }
        toolsets = build_mcp_toolsets(env)
        self.assertEqual(len(toolsets), 2)
        self.assertIsInstance(toolsets[0]._connection_params, StreamableHTTPConnectionParams)
        self.assertEqual(toolsets[0].tool_filter, ["loan_schedule_annuity"])
        self.assertEqual(toolsets[0]._connection_params.timeout, 30.0)
        self.assertEqual(toolsets[0]._connection_params.sse_read_timeout, 300.0)
        self.assertIsInstance(toolsets[1]._connection_params, SseConnectionParams)

    def test_empty_allowed_tools_exposes_no_toolset(self):
        env = {
            "MCP_SERVERS_JSON": json.dumps(
                [
                    {
                        "name": "disabled-tools-server",
                        "id": "srv-1",
                        "url": "https://srv-1-mcp-server.ai-agent.inference.cloud.ru/mcp",
                        "allowed_tools": [],
                    }
                ]
            )
        }
        self.assertEqual(build_mcp_toolsets(env), [])

    def test_omitted_allowed_tools_allows_all_for_local_runs(self):
        env = {
            "MCP_SERVERS_JSON": json.dumps(
                [
                    {
                        "name": "local-finance",
                        "id": "local-finance",
                        "url": "http://localhost:8000/mcp",
                    }
                ]
            )
        }
        toolsets = build_mcp_toolsets(env)
        self.assertEqual(len(toolsets), 1)
        self.assertIsNone(toolsets[0].tool_filter)

    def test_api_key_auth_and_common_headers(self):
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

    def test_missing_api_key_fails_fast(self):
        env = {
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
            )
        }
        with self.assertRaisesRegex(ValueError, "MCP_01J8_ZR_API_KEY"):
            build_mcp_toolsets(env)

    def test_token_auth_iam_exchange_caching_and_redirect_refusal(self):
        _MockIAMHandler.requests_log = []
        _MockIAMHandler.mode = "ok"
        server = HTTPServer(("127.0.0.1", 0), _MockIAMHandler)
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

            # Два вызова подряд используют закэшированный токен (ровно 1 POST в IAM)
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

            # Проверка отказа следовать 302 редиректу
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


if __name__ == "__main__":
    unittest.main()

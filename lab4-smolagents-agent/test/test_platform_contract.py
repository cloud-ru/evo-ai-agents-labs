"""Unit-тесты платформенного контракта MCP, LLM и OTel для lab4-smolagents-agent."""

from __future__ import annotations

import json
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src")))

from agent import (  # noqa: E402
    PlatformSmolMCPTool,
    build_litellm_model_kwargs,
    resolve_litellm_model,
)
from mcp_config import (  # noqa: E402
    ConfiguredMCPServer,
    DiscoveredMCPTool,
    MCPServerDeclaration,
    build_mcp_servers,
    sanitize_python_tool_name,
)
from start_a2a import resolve_agent_url  # noqa: E402
from telemetry import setup_telemetry  # noqa: E402


class PlatformContractTests(unittest.TestCase):
    def test_smol_tool_adapter_and_python_name_sanitization(self) -> None:
        self.assertEqual(sanitize_python_tool_name("web-search.v1"), "web_search_v1")
        self.assertEqual(sanitize_python_tool_name("from"), "tool_from")
        self.assertEqual(sanitize_python_tool_name("final_answer"), "tool_final_answer")

        decl = MCPServerDeclaration(
            name="fin",
            id="fin",
            normalized_id="FIN",
            url="http://localhost:8000/mcp",
            auth_type=None,
            allowed_tools=["loan-annuity"],
        )
        srv = ConfiguredMCPServer(
            declaration=decl,
            timeout=30.0,
            sse_read_timeout=300.0,
            common_headers={},
            auth_header_fn=None,
        )
        disc = DiscoveredMCPTool(
            server=srv,
            exposed_name="loan-annuity",
            remote_name="loan-annuity",
            description="Loan calculator",
            input_schema={
                "type": "object",
                "properties": {
                    "principal": {"type": "number", "description": "Amount"},
                    "months": {"type": "integer", "description": "Term"},
                    "note": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                },
                "required": ["principal", "months"],
            },
        )
        tool = PlatformSmolMCPTool(disc, sanitize_python_tool_name(disc.exposed_name))
        self.assertEqual(tool.name, "loan_annuity")
        self.assertIn("principal", tool.inputs)
        self.assertTrue(tool.inputs["note"].get("nullable"))

    def test_litellm_kwargs_and_mcp_fail_closed(self) -> None:
        self.assertEqual(
            resolve_litellm_model("GigaChat/GigaChat-4-37B-A3"),
            "hosted_vllm/GigaChat/GigaChat-4-37B-A3",
        )
        kwargs = build_litellm_model_kwargs(
            {
                "LLM_MODEL": "qwen3-8-flash-next2",
                "LLM_API_BASE": "https://example.com/v1",
                "LLM_API_KEY": "ml-key",
                "LLM_AUTH_SCHEME": "Api-Key",
                "ENTITY_ID": "ent-1",
            }
        )
        self.assertEqual(kwargs["model_id"], "hosted_vllm/qwen3-8-flash-next2")
        self.assertEqual(
            kwargs["extra_headers"],
            {"X-Internal-Entity-ID": "ent-1", "Authorization": "Api-Key ml-key"},
        )

        raw_empty = json.dumps(
            [{"name": "fin", "id": "fin", "url": "https://example.com/mcp"}]
        )
        self.assertEqual(build_mcp_servers({"MCP_SERVERS_JSON": raw_empty}), [])
        self.assertIsNone(setup_telemetry({"ENABLE_OTEL": "false"}))
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(resolve_agent_url(8000), "http://localhost:8000")


if __name__ == "__main__":
    unittest.main()

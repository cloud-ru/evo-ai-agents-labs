"""Unit-тесты платформенного контракта MCP, LLM, задач и OTel для lab5-crewai-agent."""

from __future__ import annotations

import json
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src")))

from agents import (  # noqa: E402
    PlatformCrewLLM,
    PlatformCrewMCPTool,
    build_crewai_llm_kwargs,
    create_crew_agents,
    resolve_litellm_model,
)
from mcp_config import (  # noqa: E402
    ConfiguredMCPServer,
    MCPServerDeclaration,
    build_mcp_servers,
    json_schema_to_pydantic_model,
)
from start_a2a import resolve_agent_url  # noqa: E402
from tasks import create_tasks  # noqa: E402
from telemetry import setup_telemetry  # noqa: E402


class PlatformContractTests(unittest.TestCase):
    def test_crewai_llm_tasks_and_mcp_tool(self) -> None:
        self.assertEqual(
            resolve_litellm_model("Qwen/Qwen3-Coder-480B-A35B-Instruct"),
            "hosted_vllm/Qwen/Qwen3-Coder-480B-A35B-Instruct",
        )
        llm_kwargs = build_crewai_llm_kwargs(
            {
                "LLM_MODEL": "qwen3-8-flash-next2",
                "LLM_API_BASE": "http://127.0.0.1:9999/v1",
                "LLM_API_KEY": "ml-key",
                "LLM_AUTH_SCHEME": "Api-Key",
                "ENTITY_ID": "ent-crew",
            }
        )
        self.assertTrue(llm_kwargs["is_litellm"])
        self.assertEqual(
            llm_kwargs["extra_headers"],
            {"X-Internal-Entity-ID": "ent-crew", "Authorization": "Api-Key ml-key"},
        )
        llm = PlatformCrewLLM(**llm_kwargs)
        self.assertTrue(llm.supports_function_calling())
        agents = create_crew_agents(llm, [], "Тестовый системный промпт")
        tasks = create_tasks(agents)
        self.assertEqual(len(tasks), 2)
        self.assertIn("{query}", tasks[0].description)
        self.assertIn("{query}", tasks[1].description)

        decl = MCPServerDeclaration(
            name="fin",
            id="fin",
            normalized_id="FIN",
            url="http://localhost:8000/mcp",
            auth_type=None,
            allowed_tools=["loan_schedule_annuity"],
        )
        srv = ConfiguredMCPServer(
            declaration=decl,
            timeout=30.0,
            sse_read_timeout=300.0,
            common_headers={},
            auth_header_fn=None,
        )
        args_cls = json_schema_to_pydantic_model(
            "loan_schedule_annuity",
            {
                "type": "object",
                "properties": {"principal": {"type": "number"}},
                "required": ["principal"],
            },
        )
        tool = PlatformCrewMCPTool(
            name="loan_schedule_annuity",
            description="Calc",
            args_schema=args_cls,
            mcp_server=srv,
            remote_tool_name="loan_schedule_annuity",
        )
        self.assertEqual(tool.name, "loan_schedule_annuity")

    def test_mcp_fail_closed_and_otel_disabled(self) -> None:
        raw_empty = json.dumps(
            [{"name": "fin", "id": "fin", "url": "https://example.com/mcp"}]
        )
        self.assertEqual(build_mcp_servers({"MCP_SERVERS_JSON": raw_empty}), [])
        self.assertIsNone(setup_telemetry({"ENABLE_OTEL": "false"}))
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(resolve_agent_url(8000), "http://localhost:8000")


if __name__ == "__main__":
    unittest.main()

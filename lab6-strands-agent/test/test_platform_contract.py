"""Unit-тесты платформенного контракта MCP, LLM, /tmp/tools и OTel для lab6-strands-agent."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src")))

from agent import (  # noqa: E402
    StrandsPlatformAgent,
    build_strands_litellm_kwargs,
    prepare_runtime_tools_dir,
    resolve_litellm_model,
)
from mcp_config import build_mcp_servers  # noqa: E402
from start_a2a import resolve_agent_url  # noqa: E402
from telemetry import setup_telemetry  # noqa: E402


class PlatformContractTests(unittest.TestCase):
    def test_strands_litellm_kwargs_and_runtime_tools_dir(self) -> None:
        self.assertEqual(
            resolve_litellm_model("GigaChat/GigaChat-4-37B-A3"),
            "hosted_vllm/GigaChat/GigaChat-4-37B-A3",
        )
        cfg = build_strands_litellm_kwargs(
            {
                "LLM_MODEL": "qwen3-8-flash-next2",
                "LLM_API_BASE": "https://example.com/v1",
                "LLM_API_KEY": "ml-key",
                "LLM_AUTH_SCHEME": "Api-Key",
                "ENTITY_ID": "ent-strands",
                "LLM_TEMPERATURE": "0.1",
                "LLM_MAX_TOKENS": "256",
            }
        )
        self.assertEqual(cfg["model_id"], "hosted_vllm/qwen3-8-flash-next2")
        self.assertEqual(cfg["params"], {"temperature": 0.1, "max_tokens": 256})
        self.assertEqual(
            cfg["client_args"]["extra_headers"],
            {"X-Internal-Entity-ID": "ent-strands", "Authorization": "Api-Key ml-key"},
        )

        target = prepare_runtime_tools_dir(Path("/tmp/strands-test-tools"))
        self.assertTrue(target.is_dir())

        platform_agent = StrandsPlatformAgent(
            {
                "LLM_MODEL": "qwen3-8-flash-next2",
                "LLM_API_BASE": "http://127.0.0.1:9999/v1",
                "LLM_API_KEY": "test-key",
            }
        )
        session_agent = platform_agent.create_session_agent()
        self.assertTrue(hasattr(session_agent, "invoke_async"))

    def test_mcp_fail_closed_and_url_fallback(self) -> None:
        raw_empty = json.dumps(
            [{"name": "fin", "id": "fin", "url": "https://example.com/mcp"}]
        )
        self.assertEqual(build_mcp_servers({"MCP_SERVERS_JSON": raw_empty}), [])
        self.assertIsNone(setup_telemetry({"ENABLE_OTEL": "false"}))
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(resolve_agent_url(8000), "http://localhost:8000")


if __name__ == "__main__":
    unittest.main()

"""Unit-тесты импорта всех модулей и конфигурации lab8-telegram-bot-for-agents."""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from config.config import Config  # noqa: E402
import main  # noqa: E402
from src.handlers import common  # noqa: E402
from src.services.agent_connector import AgentConnector  # noqa: E402


class TelegramBotTests(unittest.TestCase):
    def test_imports_and_optional_config_fields(self) -> None:
        cfg = Config(TELEGRAM_BOT_TOKEN="123456:TEST_TOKEN")
        self.assertEqual(cfg.TELEGRAM_BOT_TOKEN, "123456:TEST_TOKEN")
        self.assertIsNone(cfg.TELEGRAM_BOT_USERNAME)
        self.assertIsNone(cfg.PUBLIC_URL)
        self.assertIsNotNone(main.router)
        self.assertIsNotNone(common.router)

    def test_agent_connector_payload(self) -> None:
        conn = AgentConnector("http://localhost:8000")
        self.assertEqual(conn.agent_url, "http://localhost:8000/")
        payload = conn._create_payload("Привет")
        self.assertEqual(payload["jsonrpc"], "2.0")
        self.assertEqual(payload["method"], "message/send")

    def test_markdown_formatting_pipeline(self) -> None:
        import asyncio
        import telegramify_markdown

        boxes = asyncio.run(
            telegramify_markdown.telegramify(
                content="# Заголовок\nОтвет **агента**",
                latex_escape=True,
                max_message_length=4090,
                render_mermaid=False,
            )
        )
        self.assertGreaterEqual(len(boxes), 1)
        self.assertTrue(boxes[0].text)


if __name__ == "__main__":
    unittest.main()

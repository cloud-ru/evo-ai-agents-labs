"""Unit-тесты конфигурации, парсинга MATTERMOST_URL и импортов модулей lab7."""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import bot  # noqa: E402, F401
from config import Config, parse_mattermost_driver_options  # noqa: E402
import telemetry  # noqa: E402


class MattermostBotTests(unittest.TestCase):
    def test_parse_mattermost_driver_options(self) -> None:
        opts_https = parse_mattermost_driver_options(
            "https://mm.cloud.example.com", "tok-1"
        )
        self.assertEqual(
            opts_https,
            {
                "url": "mm.cloud.example.com",
                "token": "tok-1",
                "scheme": "https",
                "port": 443,
            },
        )

        opts_custom = parse_mattermost_driver_options(
            "http://localhost:8065/chat", "tok-2"
        )
        self.assertEqual(
            opts_custom,
            {
                "url": "localhost",
                "token": "tok-2",
                "scheme": "http",
                "port": 8065,
                "basepath": "/chat/api/v4",
            },
        )

    def test_optional_otel_and_a2a_token(self) -> None:
        cfg = Config(
            {
                "MATTERMOST_URL": "https://mm.example.com",
                "MATTERMOST_TOKEN": "mm-secret",
                "A2A_BASE_URL": "http://localhost:8000",
            }
        )
        self.assertTrue(cfg.validate())
        self.assertIsNone(cfg.A2A_TOKEN)
        self.assertIsNone(cfg.OTEL_EXPORTER_OTLP_ENDPOINT)
        tracer = telemetry.setup_telemetry()
        self.assertIsNotNone(tracer)


if __name__ == "__main__":
    unittest.main()

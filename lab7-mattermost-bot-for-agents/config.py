"""Конфигурация Mattermost A2A бота из переменных окружения."""

from __future__ import annotations

import logging
import os
from typing import Any, Mapping, Optional
from urllib.parse import urlparse

from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)


def parse_mattermost_driver_options(raw_url: str, token: str) -> dict[str, Any]:
    """Преобразует MATTERMOST_URL (полный URL или host[:port]) в параметры mattermostdriver.Driver."""
    cleaned = (raw_url or "").strip()
    if not cleaned:
        raise ValueError("MATTERMOST_URL must be a non-empty string")

    candidate = cleaned if "://" in cleaned else f"https://{cleaned}"
    parsed = urlparse(candidate)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"Invalid MATTERMOST_URL: {raw_url!r}")

    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    options: dict[str, Any] = {
        "url": parsed.hostname,
        "token": token,
        "scheme": parsed.scheme,
        "port": port,
    }
    subpath = parsed.path.strip("/")
    if subpath:
        options["basepath"] = f"/{subpath}/api/v4"
    return options


class Config:
    """Класс для хранения конфигурации бота."""

    MATTERMOST_URL: str
    MATTERMOST_TOKEN: str
    MATTERMOST_BOT_USERNAME: Optional[str]

    A2A_BASE_URL: str
    A2A_TOKEN: Optional[str]

    OTEL_EXPORTER_OTLP_ENDPOINT: Optional[str]
    OTEL_ENDPOINT_API_KEY: Optional[str]
    OTEL_AUTH_SCHEME: str
    OTEL_SERVICE_NAME: str

    LOG_LEVEL: str

    def __init__(self, environ: Optional[Mapping[str, str]] = None) -> None:
        env = os.environ if environ is None else environ

        self.MATTERMOST_URL = (env.get("MATTERMOST_URL") or "").strip()
        self.MATTERMOST_TOKEN = (env.get("MATTERMOST_TOKEN") or "").strip()
        self.MATTERMOST_BOT_USERNAME = (
            env.get("MATTERMOST_BOT_USERNAME") or ""
        ).strip() or None

        self.A2A_BASE_URL = (env.get("A2A_BASE_URL") or "").strip()
        self.A2A_TOKEN = (env.get("A2A_TOKEN") or "").strip() or None

        raw_otel = (
            env.get("OTEL_EXPORTER_OTLP_ENDPOINT")
            or env.get("OTEL_ENDPOINT")
            or ""
        ).strip()
        self.OTEL_EXPORTER_OTLP_ENDPOINT = raw_otel or None
        self.OTEL_ENDPOINT_API_KEY = (
            env.get("OTEL_ENDPOINT_API_KEY") or env.get("OTEL_API_KEY") or ""
        ).strip() or None
        self.OTEL_AUTH_SCHEME = (
            env.get("OTEL_AUTH_SCHEME") or "Bearer"
        ).strip() or "Bearer"
        self.OTEL_SERVICE_NAME = (
            env.get("OTEL_SERVICE_NAME") or "mattermost-a2a-bot"
        ).strip() or "mattermost-a2a-bot"

        log_level = (env.get("LOG_LEVEL") or "INFO").strip().upper()
        self.LOG_LEVEL = log_level
        logging.basicConfig(
            level=getattr(logging, log_level, logging.INFO),
            format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        )

    def validate(self) -> bool:
        """Проверяет корректность обязательных параметров перед стартом бота."""
        try:
            assert self.MATTERMOST_URL, "MATTERMOST_URL не установлен"
            assert self.MATTERMOST_TOKEN, "MATTERMOST_TOKEN не установлен"
            assert self.A2A_BASE_URL, "A2A_BASE_URL не установлен"
            parse_mattermost_driver_options(self.MATTERMOST_URL, self.MATTERMOST_TOKEN)
            return True
        except (AssertionError, ValueError) as exc:
            logger.error("Ошибка валидации конфигурации: %s", exc)
            return False


config = Config()

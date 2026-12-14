from functools import lru_cache
from typing import Optional

from dotenv import find_dotenv
from pydantic_settings import BaseSettings


class _Settings(BaseSettings):
    class Config:
        env_file_encoding = "utf-8"
        extra = "allow"


class Config(_Settings):
    TELEGRAM_BOT_TOKEN: str = ""
    TELEGRAM_BOT_USERNAME: Optional[str] = None
    PUBLIC_URL: Optional[str] = None
    HANDLE_MESSAGE_EDITS: bool = True
    HANDLE_MESSAGE_DELETES: bool = False
    EDIT_RESPONSE_TIMEOUT: int = 30


@lru_cache()
def get_config(env_file: str = ".env") -> Config:
    return Config(_env_file=find_dotenv(env_file))  # type: ignore[call-arg]


config: Config = get_config()

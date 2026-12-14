"""Конфигурация и авторизация MCP-серверов по контракту платформы Cloud.ru AI Agents."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import ipaddress
import json
import logging
import os
import threading
import time
from typing import Any, Callable, Mapping, Optional
import urllib.error
import urllib.request
from urllib.parse import urlparse

from google.adk.tools.mcp_tool import (
    McpToolset,
    StreamableHTTPConnectionParams,
)

logger = logging.getLogger(__name__)

DEFAULT_IAM_TOKEN_URL = "https://iam.api.cloud.ru/api/v1/auth/token"
DEFAULT_MCP_TIMEOUT = 30.0
DEFAULT_MCP_SSE_READ_TIMEOUT = 300.0
DEFAULT_TOKEN_LIFETIME_SECONDS = 300.0
TOKEN_REFRESH_MARGIN_SECONDS = 60.0
MAX_TOKEN_RESPONSE_BYTES = 64 * 1024
SUPPORTED_AUTH_TYPES = frozenset({"api_key", "token"})
AUTH_SCHEMES = {"bearer": "Bearer", "api-key": "Api-Key"}
RESERVED_MCP_HEADERS = frozenset(
    {
        "accept",
        "content-type",
        "mcp-method",
        "mcp-name",
        "mcp-protocol-version",
        "mcp-session-id",
    }
)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Запрещает редиректы при обмене сервисного ключа на IAM-токен."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        return None


def _open_no_redirect(request: urllib.request.Request, *, timeout: float):
    """Выполняет HTTP-запрос без следования редиректам (учитывая текущие env-настройки прокси)."""
    return urllib.request.build_opener(_NoRedirectHandler()).open(
        request, timeout=timeout
    )


def normalize_mcp_id(server_id: str) -> str:
    """Нормализует ID MCP-сервера для имени переменной MCP_{ID}_* (как в knative_builder)."""
    return "".join(
        ch if ("A" <= ch <= "Z" or "0" <= ch <= "9" or ch == "_") else "_"
        for ch in server_id.strip().upper()
    )


def ensure_header_safe(value: str, label: str) -> str:
    """Проверяет, что строка непустая и не содержит управляющих символов заголовков."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string")
    cleaned = value.strip()
    if any(ch in cleaned for ch in ("\r", "\n", "\x00")):
        raise ValueError(f"{label} contains invalid control characters")
    return cleaned


def normalize_auth_scheme(value: str) -> str:
    """Валидирует схему авторизации (Bearer или Api-Key) без вывода секретов."""
    if not isinstance(value, str) or value.strip().lower() not in AUTH_SCHEMES:
        raise ValueError("Auth scheme must be Bearer or Api-Key")
    return AUTH_SCHEMES[value.strip().lower()]


def _is_loopback_host(hostname: Optional[str]) -> bool:
    if not hostname:
        return False
    if hostname == "localhost":
        return True
    try:
        return ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        return False


def resolve_iam_token_url(environ: Mapping[str, str]) -> str:
    """Определяет URL обмена ключа сервисного аккаунта на IAM-токен."""
    public_endpoint = (environ.get("IAM_PUBLIC_API_ENDPOINT") or "").strip().rstrip("/")
    if public_endpoint:
        parsed_base = urlparse(public_endpoint)
        if (
            not parsed_base.hostname
            or parsed_base.params
            or parsed_base.query
            or parsed_base.fragment
        ):
            raise ValueError("Invalid IAM_PUBLIC_API_ENDPOINT")
        base = public_endpoint.removesuffix("/api/v1")
        token_url = f"{base}/api/v1/auth/token"
    else:
        token_url = (environ.get("IAM_TOKEN_URL") or "").strip() or DEFAULT_IAM_TOKEN_URL

    parsed = urlparse(token_url)
    if not parsed.scheme or not parsed.hostname:
        raise ValueError("IAM token URL is malformed")
    if parsed.username or parsed.password:
        raise ValueError("IAM token URL must not contain userinfo")
    if parsed.scheme != "https" and not (
        parsed.scheme == "http" and _is_loopback_host(parsed.hostname)
    ):
        raise ValueError("IAM token URL must use https (http is allowed only for loopback)")
    return token_url


class ServiceAccountTokenProvider:
    """Обменивает key_id/key_secret сервисного аккаунта на Bearer-токен с кэшированием."""

    def __init__(
        self,
        key_id: str,
        key_secret: str,
        *,
        token_url: str = DEFAULT_IAM_TOKEN_URL,
        timeout: float = DEFAULT_MCP_TIMEOUT,
    ) -> None:
        self._key_id = ensure_header_safe(key_id, "service account key_id")
        self._key_secret = ensure_header_safe(key_secret, "service account key_secret")
        self._token_url = token_url
        self._timeout = timeout
        self._lock = threading.Lock()
        self._cached_token: Optional[str] = None
        self._expires_at: float = 0.0

    def get_authorization_header(self) -> str:
        now = time.monotonic()
        if self._cached_token and now < self._expires_at:
            return f"Bearer {self._cached_token}"

        with self._lock:
            now = time.monotonic()
            if self._cached_token and now < self._expires_at:
                return f"Bearer {self._cached_token}"

            token, lifetime = self._exchange_token()
            self._cached_token = token
            self._expires_at = time.monotonic() + lifetime
            return f"Bearer {token}"

    def _exchange_token(self) -> tuple[str, float]:
        body = json.dumps(
            {"keyId": self._key_id, "secret": self._key_secret}
        ).encode("utf-8")
        request = urllib.request.Request(
            self._token_url,
            data=body,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method="POST",
        )
        try:
            with _open_no_redirect(request, timeout=self._timeout) as response:
                raw = response.read(MAX_TOKEN_RESPONSE_BYTES + 1)
                if len(raw) > MAX_TOKEN_RESPONSE_BYTES:
                    raise ConnectionError("IAM token response exceeded size limit")
                payload = json.loads(raw.decode("utf-8"))
        except urllib.error.HTTPError as err:
            status = err.code
            err.close()
            raise ConnectionError(
                f"IAM credential exchange failed with HTTP status {status}"
            ) from None
        except (urllib.error.URLError, TimeoutError, OSError):
            raise ConnectionError("IAM credential exchange endpoint is unreachable") from None
        except (ValueError, UnicodeDecodeError):
            raise ConnectionError("IAM credential exchange returned invalid JSON") from None

        if not isinstance(payload, dict):
            raise ConnectionError("IAM credential exchange returned unexpected JSON type")

        access_token = payload.get("access_token")
        if not isinstance(access_token, str) or not access_token.strip():
            raise ConnectionError("IAM credential exchange returned no access_token")

        safe_token = ensure_header_safe(access_token, "IAM access_token")
        expires_in = payload.get("expires_in")
        lifetime = DEFAULT_TOKEN_LIFETIME_SECONDS
        if isinstance(expires_in, (int, float)) and not isinstance(expires_in, bool):
            lifetime = max(0.0, float(expires_in) - TOKEN_REFRESH_MARGIN_SECONDS)
        return safe_token, lifetime


@dataclass(frozen=True)
class MCPServerDeclaration:
    """Объявление одного MCP-сервера из MCP_SERVERS_JSON."""

    name: str
    id: str
    normalized_id: str
    url: str
    auth_type: Optional[str]
    allowed_tools: list[str]


class PlatformMcpToolset(McpToolset):
    """McpToolset, вызывающий header_provider даже если readonly_context=None."""

    async def get_tools(self, readonly_context: Any = None):  # noqa: ANN401
        if self._header_provider and readonly_context is None:
            headers = self._header_provider(None)
            session = await self._mcp_session_manager.create_session(headers=headers)
            timeout_in_seconds = getattr(self._connection_params, "timeout", None)
            try:
                tools_response = await asyncio.wait_for(
                    session.list_tools(), timeout=timeout_in_seconds
                )
            except Exception as exc:
                raise ConnectionError("Failed to get tools from MCP server.") from exc

            from google.adk.tools.mcp_tool.mcp_tool import MCPTool

            tools = []
            for tool in tools_response.tools:
                mcp_tool = MCPTool(
                    mcp_tool=tool,
                    mcp_session_manager=self._mcp_session_manager,
                    auth_scheme=self._auth_scheme,
                    auth_credential=self._auth_credential,
                    require_confirmation=self._require_confirmation,
                    header_provider=self._header_provider,
                )
                if self._is_tool_selected(mcp_tool, readonly_context):
                    tools.append(mcp_tool)
            return tools

        return await super().get_tools(readonly_context=readonly_context)


def parse_mcp_servers_json(raw_json: Optional[str]) -> list[MCPServerDeclaration]:
    """Разбирает и валидирует переменную окружения MCP_SERVERS_JSON (fail-closed по allowed_tools)."""
    if raw_json is None or not raw_json.strip():
        return []

    try:
        parsed = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        raise ValueError("MCP_SERVERS_JSON contains invalid JSON") from exc

    if not isinstance(parsed, list):
        raise ValueError("MCP_SERVERS_JSON must be a JSON array")

    declarations: list[MCPServerDeclaration] = []
    seen_names: set[str] = set()
    seen_normalized_ids: dict[str, str] = {}

    for idx, item in enumerate(parsed):
        if not isinstance(item, dict):
            raise ValueError(f"MCP_SERVERS_JSON[{idx}] must be a JSON object")

        for field_name in ("name", "id", "url"):
            val = item.get(field_name)
            if not isinstance(val, str) or not val.strip():
                raise ValueError(
                    f"MCP_SERVERS_JSON[{idx}].{field_name} must be a non-empty string"
                )

        name = item["name"].strip()
        server_id = item["id"].strip()
        url = item["url"].strip()

        parsed_url = urlparse(url)
        if parsed_url.scheme not in ("http", "https") or not parsed_url.netloc:
            raise ValueError(f"MCP_SERVERS_JSON[{idx}].url is invalid: {url!r}")

        if name in seen_names:
            raise ValueError(f"Duplicate MCP server name in MCP_SERVERS_JSON: {name!r}")
        seen_names.add(name)

        norm_id = normalize_mcp_id(server_id)
        if norm_id in seen_normalized_ids and seen_normalized_ids[norm_id] != server_id:
            raise ValueError(
                f"Colliding MCP server IDs after normalization: "
                f"{seen_normalized_ids[norm_id]!r} and {server_id!r} -> {norm_id!r}"
            )
        seen_normalized_ids[norm_id] = server_id

        auth_type: Optional[str] = None
        if "auth_type" in item:
            raw_auth = item["auth_type"]
            if not isinstance(raw_auth, str) or not raw_auth.strip():
                raise ValueError(
                    f"MCP_SERVERS_JSON[{idx}].auth_type must be one of {sorted(SUPPORTED_AUTH_TYPES)}"
                )
            auth_type = raw_auth.strip()
            if auth_type not in SUPPORTED_AUTH_TYPES:
                raise ValueError(
                    f"MCP_SERVERS_JSON[{idx}].auth_type={auth_type!r} is unsupported; "
                    f"expected one of {sorted(SUPPORTED_AUTH_TYPES)}"
                )

        # Fail-closed по контракту платформы: отсутствующий allowed_tools эквивалентен []
        cleaned_tools: list[str] = []
        if "allowed_tools" in item:
            raw_tools = item["allowed_tools"]
            if not isinstance(raw_tools, list):
                raise ValueError(
                    f"MCP_SERVERS_JSON[{idx}].allowed_tools must be a JSON array of strings"
                )
            for t_idx, tool_name in enumerate(raw_tools):
                if not isinstance(tool_name, str) or not tool_name.strip():
                    raise ValueError(
                        f"MCP_SERVERS_JSON[{idx}].allowed_tools[{t_idx}] must be a non-empty string"
                    )
                cleaned_tools.append(tool_name.strip())

        declarations.append(
            MCPServerDeclaration(
                name=name,
                id=server_id,
                normalized_id=norm_id,
                url=url,
                auth_type=auth_type,
                allowed_tools=cleaned_tools,
            )
        )

    return declarations


def _parse_common_mcp_headers(environ: Mapping[str, str]) -> dict[str, str]:
    headers: dict[str, str] = {}
    entity_id = (environ.get("ENTITY_ID") or "").strip()
    if entity_id:
        headers["X-Internal-Entity-ID"] = ensure_header_safe(entity_id, "ENTITY_ID")

    raw_headers = (environ.get("MCP_HEADERS_JSON") or "").strip()
    if raw_headers:
        try:
            parsed = json.loads(raw_headers)
        except json.JSONDecodeError as exc:
            raise ValueError("MCP_HEADERS_JSON contains invalid JSON") from exc
        if not isinstance(parsed, dict):
            raise ValueError("MCP_HEADERS_JSON must be a JSON object")
        for key, value in parsed.items():
            if not isinstance(key, str) or not isinstance(value, str):
                raise ValueError("MCP_HEADERS_JSON keys and values must be strings")
            safe_key = ensure_header_safe(key, "MCP header name")
            if safe_key.lower() in RESERVED_MCP_HEADERS:
                raise ValueError(
                    f"MCP_HEADERS_JSON cannot override reserved transport header {safe_key!r}"
                )
            headers[safe_key] = ensure_header_safe(value, f"MCP header {safe_key}")

    return headers


def _parse_positive_float(
    environ: Mapping[str, str], var_name: str, default: float
) -> float:
    raw = (environ.get(var_name) or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"{var_name} must be a positive number") from exc
    if value <= 0:
        raise ValueError(f"{var_name} must be positive")
    return value


def _build_auth_header_fn(
    declaration: MCPServerDeclaration,
    environ: Mapping[str, str],
    timeout: float,
) -> Optional[Callable[[], str]]:
    if not declaration.auth_type:
        return None

    prefix = f"MCP_{declaration.normalized_id}_"
    if declaration.auth_type == "api_key":
        var_name = f"{prefix}API_KEY"
        raw_key = (environ.get(var_name) or "").strip()
        if not raw_key:
            raise ValueError(f"{var_name} is required for MCP server {declaration.name!r}")
        safe_key = ensure_header_safe(raw_key, var_name)
        return lambda: f"Api-Key {safe_key}"

    if declaration.auth_type == "token":
        key_id_var = f"{prefix}SERVICE_ACCOUNT_KEY_ID"
        key_secret_var = f"{prefix}SERVICE_ACCOUNT_KEY_SECRET"
        key_id = (environ.get(key_id_var) or "").strip()
        key_secret = (environ.get(key_secret_var) or "").strip()
        if not key_id:
            raise ValueError(
                f"{key_id_var} is required for MCP server {declaration.name!r}"
            )
        if not key_secret:
            raise ValueError(
                f"{key_secret_var} is required for MCP server {declaration.name!r}"
            )
        token_url = resolve_iam_token_url(environ)
        provider = ServiceAccountTokenProvider(
            key_id=key_id,
            key_secret=key_secret,
            token_url=token_url,
            timeout=timeout,
        )
        return provider.get_authorization_header

    raise ValueError(f"Unsupported auth_type: {declaration.auth_type!r}")


def build_mcp_toolsets(
    environ: Optional[Mapping[str, str]] = None,
) -> list[McpToolset]:
    """Создаёт список McpToolset из платформенных переменных окружения (MCP_SERVERS_JSON и MCP_{ID}_*)."""
    env = os.environ if environ is None else environ
    declarations = parse_mcp_servers_json(env.get("MCP_SERVERS_JSON"))
    if not declarations:
        return []

    common_headers = _parse_common_mcp_headers(env)
    timeout = _parse_positive_float(env, "MCP_TIMEOUT", DEFAULT_MCP_TIMEOUT)
    sse_read_timeout = _parse_positive_float(
        env, "MCP_SSE_READ_TIMEOUT", DEFAULT_MCP_SSE_READ_TIMEOUT
    )

    toolsets: list[McpToolset] = []
    for decl in declarations:
        # Валидируем credentials сразу на старте даже при пустом allowed_tools (как в core-agent).
        auth_fn = _build_auth_header_fn(decl, env, timeout=timeout)

        if not decl.allowed_tools:
            logger.info(
                "MCP server %r (%s) has no allowed_tools; exposing no tools",
                decl.name,
                decl.url,
            )
            continue

        base_headers = dict(common_headers)
        if decl.auth_type == "api_key" and auth_fn is not None:
            base_headers["Authorization"] = auth_fn()

        def _make_header_provider(
            static_headers: dict[str, str],
            dynamic_auth: Optional[Callable[[], str]],
        ) -> Callable[[Any], dict[str, str]]:
            def _provider(_readonly_context: Any = None) -> dict[str, str]:
                hdrs = dict(static_headers)
                if dynamic_auth is not None:
                    hdrs["Authorization"] = dynamic_auth()
                return hdrs

            return _provider

        header_provider = (
            _make_header_provider(dict(common_headers), auth_fn)
            if (common_headers or auth_fn is not None)
            else None
        )

        connection_params = StreamableHTTPConnectionParams(
            url=decl.url,
            headers=base_headers or None,
            timeout=timeout,
            sse_read_timeout=sse_read_timeout,
        )

        toolsets.append(
            PlatformMcpToolset(
                connection_params=connection_params,
                tool_filter=decl.allowed_tools,
                header_provider=header_provider,
            )
        )
        logger.info(
            "Configured MCP toolset %r (%s, auth_type=%s, allowed_tools=%d)",
            decl.name,
            decl.url,
            decl.auth_type or "none",
            len(decl.allowed_tools),
        )

    return toolsets

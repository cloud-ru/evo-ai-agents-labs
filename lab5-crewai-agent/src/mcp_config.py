"""Конфигурация, авторизация и Streamable HTTP клиент MCP по контракту Cloud.ru AI Agents."""

from __future__ import annotations

import asyncio
import concurrent.futures
from contextlib import asynccontextmanager
from dataclasses import dataclass
import ipaddress
import json
import keyword
import logging
import os
import re
import threading
import time
from typing import Any, Callable, Mapping, Optional
import urllib.error
import urllib.request
from urllib.parse import urlparse

import httpx
from mcp import ClientSession
from pydantic import BaseModel, ConfigDict, Field, create_model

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


@dataclass(frozen=True)
class ConfiguredMCPServer:
    """Провалидированная конфигурация подключения к MCP-серверу."""

    declaration: MCPServerDeclaration
    timeout: float
    sse_read_timeout: float
    common_headers: dict[str, str]
    auth_header_fn: Optional[Callable[[], str]]

    def build_headers(self) -> dict[str, str]:
        headers = dict(self.common_headers)
        if self.auth_header_fn is not None:
            headers["Authorization"] = self.auth_header_fn()
        return headers


@dataclass(frozen=True)
class DiscoveredMCPTool:
    """Инструмент, полученный через MCP tools/list и прошедший фильтр allowed_tools."""

    server: ConfiguredMCPServer
    exposed_name: str
    remote_name: str
    description: str
    input_schema: dict[str, Any]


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


def build_mcp_servers(
    environ: Optional[Mapping[str, str]] = None,
) -> list[ConfiguredMCPServer]:
    """Валидирует MCP_SERVERS_JSON и MCP_{ID}_* и возвращает список активных серверов."""
    env = os.environ if environ is None else environ
    declarations = parse_mcp_servers_json(env.get("MCP_SERVERS_JSON"))
    if not declarations:
        return []

    common_headers = _parse_common_mcp_headers(env)
    timeout = _parse_positive_float(env, "MCP_TIMEOUT", DEFAULT_MCP_TIMEOUT)
    sse_read_timeout = _parse_positive_float(
        env, "MCP_SSE_READ_TIMEOUT", DEFAULT_MCP_SSE_READ_TIMEOUT
    )

    servers: list[ConfiguredMCPServer] = []
    for decl in declarations:
        auth_fn = _build_auth_header_fn(decl, env, timeout=timeout)
        if not decl.allowed_tools:
            logger.info(
                "MCP server %r (%s) has no allowed_tools; exposing no tools",
                decl.name,
                decl.url,
            )
            continue

        servers.append(
            ConfiguredMCPServer(
                declaration=decl,
                timeout=timeout,
                sse_read_timeout=sse_read_timeout,
                common_headers=dict(common_headers),
                auth_header_fn=auth_fn,
            )
        )
        logger.info(
            "Configured MCP server %r (%s, auth_type=%s, allowed_tools=%d)",
            decl.name,
            decl.url,
            decl.auth_type or "none",
            len(decl.allowed_tools),
        )

    return servers


@asynccontextmanager
async def _open_mcp_stream(
    url: str,
    headers: dict[str, str],
    timeout: float,
    sse_read_timeout: float,
):
    import mcp.client.streamable_http as sh

    if hasattr(sh, "streamable_http_client"):
        http_timeout = httpx.Timeout(timeout, read=sse_read_timeout)
        async with httpx.AsyncClient(
            headers=headers or None,
            timeout=http_timeout,
            follow_redirects=True,
        ) as http_client:
            async with sh.streamable_http_client(
                url,
                http_client=http_client,
            ) as transport:
                yield transport[0], transport[1]
    else:
        async with sh.streamablehttp_client(
            url=url,
            headers=headers or None,
            timeout=timeout,
            sse_read_timeout=sse_read_timeout,
        ) as transport:
            yield transport[0], transport[1]


def _run_coro_sync(coro_factory: Callable[[], Any]) -> Any:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro_factory())

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(lambda: asyncio.run(coro_factory()))
        return future.result()


async def discover_mcp_tools_async(
    servers: list[ConfiguredMCPServer],
) -> list[DiscoveredMCPTool]:
    """Подключается к MCP-серверам по Streamable HTTP, вызывает tools/list и фильтрует по allowed_tools."""
    discovered: list[DiscoveredMCPTool] = []
    seen_exposed_names: set[str] = set()

    for server in servers:
        allowed_set = set(server.declaration.allowed_tools)
        headers = server.build_headers()
        async with _open_mcp_stream(
            url=server.declaration.url,
            headers=headers,
            timeout=server.timeout,
            sse_read_timeout=server.sse_read_timeout,
        ) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await asyncio.wait_for(session.initialize(), timeout=server.timeout)
                tools_result = await asyncio.wait_for(
                    session.list_tools(), timeout=server.timeout
                )

        for tool in tools_result.tools:
            if tool.name not in allowed_set:
                continue
            exposed_name = tool.name
            if exposed_name in seen_exposed_names:
                prefix = re.sub(r"[^A-Za-z0-9_]", "_", server.declaration.name).strip("_") or "mcp"
                exposed_name = f"{prefix}__{tool.name}"
            seen_exposed_names.add(exposed_name)

            raw_schema = getattr(tool, "inputSchema", None)
            schema = dict(raw_schema) if isinstance(raw_schema, Mapping) else {"type": "object", "properties": {}}
            discovered.append(
                DiscoveredMCPTool(
                    server=server,
                    exposed_name=exposed_name,
                    remote_name=tool.name,
                    description=(tool.description or f"MCP tool {tool.name}").strip(),
                    input_schema=schema,
                )
            )

    return discovered


def discover_mcp_tools_sync(
    servers: list[ConfiguredMCPServer],
) -> list[DiscoveredMCPTool]:
    return _run_coro_sync(lambda: discover_mcp_tools_async(servers))


def format_call_tool_result(result: Any) -> tuple[str, bool]:
    """Форматирует ответ MCP CallToolResult в текст и флаг is_error."""
    is_error = bool(getattr(result, "isError", False))
    chunks: list[str] = []
    for item in getattr(result, "content", None) or []:
        text = getattr(item, "text", None)
        if isinstance(text, str):
            chunks.append(text)
        elif hasattr(item, "model_dump"):
            chunks.append(json.dumps(item.model_dump(), ensure_ascii=False))
        else:
            chunks.append(str(item))

    structured = getattr(result, "structuredContent", None)
    if not chunks and structured is not None:
        chunks.append(json.dumps(structured, ensure_ascii=False))

    text_out = "\n".join(chunks).strip() or ("MCP tool returned an empty error" if is_error else "")
    return text_out, is_error


async def call_mcp_tool_async(
    server: ConfiguredMCPServer,
    tool_name: str,
    arguments: Optional[Mapping[str, Any]] = None,
) -> tuple[str, bool]:
    """Вызывает инструмент на MCP-сервере по протоколу Streamable HTTP."""
    headers = server.build_headers()
    clean_args = {k: v for k, v in (arguments or {}).items() if v is not None}
    async with _open_mcp_stream(
        url=server.declaration.url,
        headers=headers,
        timeout=server.timeout,
        sse_read_timeout=server.sse_read_timeout,
    ) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await asyncio.wait_for(session.initialize(), timeout=server.timeout)
            result = await asyncio.wait_for(
                session.call_tool(tool_name, clean_args),
                timeout=server.sse_read_timeout,
            )
    return format_call_tool_result(result)


def call_mcp_tool_sync(
    server: ConfiguredMCPServer,
    tool_name: str,
    arguments: Optional[Mapping[str, Any]] = None,
) -> tuple[str, bool]:
    return _run_coro_sync(lambda: call_mcp_tool_async(server, tool_name, arguments))


def _extract_json_type(prop_schema: Mapping[str, Any]) -> tuple[str, bool]:
    raw_type = prop_schema.get("type")
    nullable = False
    if isinstance(raw_type, list):
        non_null = [t for t in raw_type if t != "null"]
        nullable = "null" in raw_type
        raw_type = non_null[0] if non_null else "any"

    if not raw_type:
        for union_key in ("anyOf", "oneOf"):
            variants = prop_schema.get(union_key)
            if isinstance(variants, list):
                non_null_variants = [
                    v for v in variants if isinstance(v, Mapping) and v.get("type") != "null"
                ]
                if any(isinstance(v, Mapping) and v.get("type") == "null" for v in variants):
                    nullable = True
                if non_null_variants:
                    raw_type = non_null_variants[0].get("type", "any")
                    break

    return (str(raw_type) if raw_type else "any"), nullable


def json_schema_to_pydantic_model(
    tool_name: str,
    schema: Optional[Mapping[str, Any]],
) -> type[BaseModel]:
    """Строит Pydantic-модель аргументов инструмента по его MCP JSON Schema."""
    type_map: dict[str, Any] = {
        "string": str,
        "integer": int,
        "number": float,
        "boolean": bool,
        "array": list[Any],
        "object": dict[str, Any],
    }
    props = schema.get("properties") if isinstance(schema, Mapping) else None
    required_raw = schema.get("required") if isinstance(schema, Mapping) else None
    required_set = set(required_raw) if isinstance(required_raw, list) else set()

    fields: dict[str, Any] = {}
    if isinstance(props, Mapping):
        for prop_name, prop_def in props.items():
            if not isinstance(prop_name, str) or not prop_name or prop_name.startswith("_"):
                continue
            prop_map = prop_def if isinstance(prop_def, Mapping) else {}
            json_type, is_nullable = _extract_json_type(prop_map)
            py_type = type_map.get(json_type, Any)
            desc = str(prop_map.get("description") or "").strip() or None

            if prop_name in required_set and not is_nullable and "default" not in prop_map:
                fields[prop_name] = (py_type, Field(..., description=desc))
            else:
                opt_type = Optional[py_type] if py_type is not Any else Any
                default_val = prop_map.get("default", None)
                fields[prop_name] = (opt_type, Field(default=default_val, description=desc))

    safe_cls_name = re.sub(r"[^A-Za-z0-9_]", "_", tool_name).strip("_") or "MCPTool"
    return create_model(
        f"{safe_cls_name}_Args",
        __config__=ConfigDict(extra="allow"),
        **fields,
    )


def sanitize_python_tool_name(raw_name: str) -> str:
    """Приводит имя MCP-инструмента к валидному Python-идентификатору (для CodeAgent)."""
    cleaned = re.sub(r"[^A-Za-z0-9_]", "_", (raw_name or "").strip())
    if not cleaned:
        return "mcp_tool"
    if cleaned[0].isdigit() or keyword.iskeyword(cleaned) or cleaned == "final_answer":
        return f"tool_{cleaned}"
    return cleaned


def json_schema_to_smolagents_inputs(
    schema: Optional[Mapping[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Преобразует MCP inputSchema в словарь inputs формата smolagents.Tool."""
    allowed = {"string", "boolean", "integer", "number", "array", "object", "any"}
    props = schema.get("properties") if isinstance(schema, Mapping) else None
    required_raw = schema.get("required") if isinstance(schema, Mapping) else None
    required_set = set(required_raw) if isinstance(required_raw, list) else set()

    inputs: dict[str, dict[str, Any]] = {}
    if isinstance(props, Mapping):
        for prop_name, prop_def in props.items():
            if not isinstance(prop_name, str) or not prop_name:
                continue
            prop_map = prop_def if isinstance(prop_def, Mapping) else {}
            json_type, is_nullable = _extract_json_type(prop_map)
            smol_type = json_type if json_type in allowed else "any"
            desc = str(prop_map.get("description") or f"Parameter {prop_name}").strip()
            spec: dict[str, Any] = {
                "type": smol_type,
                "description": desc,
            }
            if prop_name not in required_set or is_nullable or "default" in prop_map:
                spec["nullable"] = True
            inputs[prop_name] = spec

    return inputs

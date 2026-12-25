"""HTTP access shared by the feasibility checks and the ingestion pipeline.

Error messages never contain URLs or credentials. TLS verification is always
on; CA_BUNDLE_FILE only changes which trust store is used.
"""

from __future__ import annotations

import http.client
import json
import os
import socket
import ssl
import urllib.error
import urllib.request
from typing import Any, Callable
from urllib.parse import urlencode

from src.config import redact

# OpenWeather pollution history has been seen taking 40s to answer (HTTP 504).
TIMEOUT_SECONDS = 60

# (url, headers, timeout) -> (status, body)
Transport = Callable[[str, dict, float], "tuple[int, bytes]"]


class SourceError(Exception):
    """A request failed. Messages never contain URLs or credentials."""

    kind = "error"

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class AuthError(SourceError):
    kind = "invalid_credentials"


class RateLimitError(SourceError):
    kind = "rate_limited"


class ApiTimeout(SourceError):
    kind = "timeout"


class NetworkError(SourceError):
    kind = "network"


class HttpError(SourceError):
    kind = "http_error"


class ResponseFormatError(SourceError):
    kind = "invalid_format"


class MissingFieldError(SourceError):
    kind = "missing_field"


def tls_context() -> ssl.SSLContext:
    """Verifying TLS context. CA_BUNDLE_FILE replaces the system trust store.

    Python on Windows can reject a valid site ("certificate has expired") when
    the Windows store holds stale intermediates. Verification is never disabled.
    """
    bundle = os.environ.get("CA_BUNDLE_FILE")
    if not bundle:
        return ssl.create_default_context()
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_verify_locations(cafile=bundle)
    return context


def urllib_transport(url: str, headers: dict, timeout: float) -> tuple[int, bytes]:
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(
            request, timeout=timeout, context=tls_context()
        ) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def _provider_message(body: bytes) -> str:
    try:
        payload = json.loads(body)
        message = payload.get("message") or payload.get("data") or payload.get("detail")
        message = message or payload.get("reason")
    except (ValueError, AttributeError):
        return ""
    return str(message)[:200] if message else ""


def fetch_json(
    url: str,
    params: dict,
    *,
    headers: dict | None = None,
    secrets: tuple[str, ...] = (),
    transport: Transport = urllib_transport,
    timeout: float = TIMEOUT_SECONDS,
) -> Any:
    full_url = f"{url}?{urlencode(params)}"
    headers = {"User-Agent": "AgentWeather-feasibility/0.1", **(headers or {})}
    # "from None" everywhere: chained exceptions could carry the URL.
    try:
        status, body = transport(full_url, headers, timeout)
    except (TimeoutError, socket.timeout):
        raise ApiTimeout(f"no response within {timeout:g}s") from None
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, (TimeoutError, socket.timeout)):
            raise ApiTimeout(f"no response within {timeout:g}s") from None
        raise NetworkError(redact(f"connection failed: {exc.reason}", secrets)) from None
    except (OSError, http.client.HTTPException) as exc:
        raise NetworkError(f"connection failed: {type(exc).__name__}") from None

    if status != 200:
        message = redact(_provider_message(body), secrets)
        text = f"HTTP {status}" + (f": {message}" if message else "")
        if status in (401, 403):
            raise AuthError(text, status)
        if status == 429:
            raise RateLimitError(text, status)
        raise HttpError(text, status)

    try:
        return json.loads(body)
    except ValueError:
        raise ResponseFormatError("response is not valid JSON") from None

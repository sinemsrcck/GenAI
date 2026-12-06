"""Shared synchronous client for explicitly configured Chat Completions endpoints."""

import errno
import http.client
import json
import os
import time
from dataclasses import dataclass, field
from threading import TIMEOUT_MAX
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class LLMError(Exception):
    """The common error type for callers of the shared client."""


class LLMConfigurationError(LLMError):
    """Required configuration is absent or invalid."""


class LLMRequestError(LLMError):
    """The request or response could not be used."""


@dataclass(frozen=True)
class _Settings:
    url: str
    model: str
    api_key: str = field(repr=False)
    timeout: float
    max_retries: int


def _required(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise LLMConfigurationError(f"Set {name} in the environment.")
    return value


def _load_settings() -> _Settings:
    url = _required("LLM_API_URL")
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError:
        raise LLMConfigurationError("LLM_API_URL must be a valid HTTPS endpoint.") from None
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or (port is not None and port == 0)
        or not parsed.path.strip("/")
        or "?" in url
        or "#" in url
        or any(char.isspace() or ord(char) < 32 or ord(char) >= 127 for char in url)
    ):
        raise LLMConfigurationError(
            "LLM_API_URL must be a full HTTPS endpoint without credentials, query, or fragment."
        )

    model = _required("LLM_MODEL")
    api_key = _required("LLM_API_KEY")
    if any(ord(char) < 33 or ord(char) > 126 for char in api_key):
        raise LLMConfigurationError("LLM_API_KEY must contain printable ASCII without whitespace.")

    try:
        timeout = float(os.getenv("LLM_TIMEOUT_SECONDS", "30"))
    except ValueError:
        timeout = 0
    if not 0 < timeout < TIMEOUT_MAX:
        raise LLMConfigurationError("LLM_TIMEOUT_SECONDS must be positive and within the platform timeout range.")

    try:
        max_retries = int(os.getenv("LLM_MAX_RETRIES", "2"))
    except ValueError:
        max_retries = -1
    if not 0 <= max_retries <= 5:
        raise LLMConfigurationError("LLM_MAX_RETRIES must be an integer from 0 to 5.")

    return _Settings(url, model, api_key, timeout, max_retries)


class _NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # A redirect must not forward the Authorization header to another host.
        return None


_RETRYABLE_HTTP = frozenset({408, 429, 500, 502, 503, 504})
_RETRYABLE_ERRNOS = frozenset({
    errno.EAGAIN,
    errno.ECONNABORTED,
    errno.ECONNREFUSED,
    errno.ECONNRESET,
    errno.EPIPE,
    errno.ETIMEDOUT,
})


def _network_failure(exc: OSError | URLError) -> tuple[str, bool]:
    reason = exc.reason if isinstance(exc, URLError) else exc
    if isinstance(reason, TimeoutError):
        return "LLM request timed out.", True
    if isinstance(reason, OSError) and reason.errno in _RETRYABLE_ERRNOS:
        return "LLM connection was interrupted.", True
    return "LLM connection failed. Check the endpoint, network access, and TLS configuration.", False


def _response_text(body: bytes) -> str:
    try:
        content = json.loads(body)["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError, RecursionError):
        raise LLMRequestError("LLM returned an invalid Chat Completions response.") from None
    if not isinstance(content, str) or not content.strip():
        raise LLMRequestError("LLM returned no usable text.")
    return content


def llm(prompt: str) -> str:
    """Send one prompt and return the model's raw text.

    Configuration is read on each call. Timeout applies to socket operations,
    and LLM_MAX_RETRIES counts additional attempts after the first request.
    """
    if not isinstance(prompt, str) or not prompt.strip():
        raise LLMRequestError("LLM prompt must be a non-empty string.")

    settings = _load_settings()
    body = json.dumps({
        "model": settings.model,
        "messages": [{"role": "user", "content": prompt}],
    }).encode("utf-8")
    request = Request(
        settings.url,
        data=body,
        headers={
            "Authorization": f"Bearer {settings.api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    opener = build_opener(_NoRedirects())
    for attempt in range(settings.max_retries + 1):
        try:
            with opener.open(request, timeout=settings.timeout) as response:
                return _response_text(response.read())
        except HTTPError as exc:
            message = f"LLM endpoint returned HTTP {exc.code}."
            retryable = exc.code in _RETRYABLE_HTTP
            exc.close()
        except (http.client.RemoteDisconnected, http.client.IncompleteRead):
            message, retryable = "LLM connection ended before the response was complete.", True
        except OSError as exc:
            message, retryable = _network_failure(exc)
        except (http.client.HTTPException, ValueError):
            message, retryable = "LLM request failed. Check the endpoint configuration.", False

        if not retryable:
            raise LLMRequestError(message)
        if attempt == settings.max_retries:
            raise LLMRequestError(f"{message} Attempts: {attempt + 1}.")
        time.sleep(min(0.5 * 2**attempt, 4.0))

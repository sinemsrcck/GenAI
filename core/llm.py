"""Shared synchronous client for explicitly configured Chat Completions endpoints."""

import errno
import http.client
import json
import logging
import os
import re
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from email.utils import parsedate_to_datetime
from threading import Lock, TIMEOUT_MAX
from typing import Callable, Iterator
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


_logger = logging.getLogger(__name__)


class LLMError(Exception):
    """The common error type for callers of the shared client."""


class LLMConfigurationError(LLMError):
    """Required configuration is absent or invalid."""


class LLMRequestError(LLMError):
    """The request or response could not be used."""


class LLMTruncatedResponseError(LLMRequestError):
    """The model reached its output token limit."""


class LLMIncompleteResponseError(LLMRequestError):
    """The provider ended the response without a normal completion."""


_text_mode: ContextVar[bool] = ContextVar("llm_text_mode", default=False)
_request_lock = Lock()
_last_request_start: float | None = None


@contextmanager
def text_mode() -> Iterator[None]:
    """Disable JSON response formatting for calls in this context."""
    token = _text_mode.set(True)
    try:
        yield
    finally:
        _text_mode.reset(token)


@dataclass
class _Budget:
    deadline: float
    blocked: bool = False
    on_retry: Callable[[str, int, float], None] | None = None


_budget: ContextVar[_Budget | None] = ContextVar("llm_budget", default=None)


@contextmanager
def project_budget(
    deadline: float, *, on_retry: Callable[[str, int, float], None] | None = None
) -> Iterator[_Budget]:
    """Share a monotonic deadline with LLM calls made during one project stage."""
    budget = _Budget(deadline, on_retry=on_retry)
    token = _budget.set(budget)
    try:
        yield budget
    finally:
        _budget.reset(token)


def _remaining_time(wait: float = 0) -> float:
    budget = _budget.get()
    if budget is None:
        return float("inf")
    remaining = budget.deadline - time.monotonic()
    if remaining <= wait:
        budget.blocked = True
        raise LLMRequestError("Project time budget reached.")
    return remaining


@dataclass(frozen=True)
class _Settings:
    url: str
    model: str
    api_key: str = field(repr=False)
    timeout: float
    max_retries: int
    min_interval: float


def _required(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise LLMConfigurationError(f"Set {name} in the environment.")
    return value


def _load_endpoint(prefix: str) -> tuple[str, str, str]:
    url_name = f"{prefix}_API_URL"
    url = _required(url_name)
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError:
        raise LLMConfigurationError(f"{url_name} must be a valid HTTPS endpoint.") from None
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
            f"{url_name} must be a full HTTPS endpoint without credentials, query, or fragment."
        )

    model = _required(f"{prefix}_MODEL")
    api_key = _required(f"{prefix}_API_KEY")
    if any(ord(char) < 33 or ord(char) > 126 for char in api_key):
        raise LLMConfigurationError(f"{prefix}_API_KEY must contain printable ASCII without whitespace.")

    return url, model, api_key


def _load_settings() -> _Settings:
    url, model, api_key = _load_endpoint("LLM")

    try:
        timeout = float(os.getenv("LLM_TIMEOUT_SECONDS", "120"))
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

    try:
        interval = float(os.getenv("LLM_MIN_INTERVAL_SECONDS", "").strip() or "0")
    except ValueError:
        interval = -1
    if not 0 <= interval < TIMEOUT_MAX:
        raise LLMConfigurationError(
            "LLM_MIN_INTERVAL_SECONDS must be non-negative and within the platform timeout range."
        )

    return _Settings(url, model, api_key, timeout, max_retries, interval)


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


def _json_mode() -> bool:
    return not _text_mode.get() and os.getenv("LLM_JSON_MODE", "").strip().lower() in {"1", "true", "yes"}


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON key.")
    return result


def _unwrap_single_object(text: str) -> str:
    """JSON mode only: some models wrap the object in a one-item list ([{...}]).

    Every agent expects a single JSON object, so return that object instead.
    Anything else is returned unchanged for the agent to validate.
    """
    try:
        data = json.loads(text, object_pairs_hook=_unique_object)
    except (ValueError, RecursionError):
        return text
    if isinstance(data, list) and len(data) == 1 and isinstance(data[0], dict):
        return json.dumps(data[0], ensure_ascii=False)
    # Seen with gpt-oss: [{"files": [first file]}, {second file}, {third file}].
    # Put the stray file objects back into "files".
    if (
        isinstance(data, list) and data
        and isinstance(data[0], dict) and isinstance(data[0].get("files"), list)
        and all(isinstance(item, dict) and "path" in item and "content" in item for item in data[1:])
    ):
        merged = dict(data[0])
        merged["files"] = list(data[0]["files"]) + list(data[1:])
        return json.dumps(merged, ensure_ascii=False)
    return text


_MAX_RETRY_AFTER = 60.0
_SERVICE_UNAVAILABLE_BACKOFF = (30.0, 45.0, 60.0)


def _retry_after_seconds(headers, *, allow_date: bool = False) -> float | None:
    header = (headers or {}).get("Retry-After", "")
    try:
        value = float(header)
    except (TypeError, ValueError):
        if not allow_date:
            return None
        try:
            date = parsedate_to_datetime(header)
            if date.tzinfo is None:
                return None
            value = max(0.0, date.timestamp() - time.time())
        except (TypeError, ValueError, OverflowError, OSError):
            return None
    if value != value or value < 0:  # NaN or negative
        return None
    return min(value, _MAX_RETRY_AFTER)


def _wait_hint_seconds(detail: str) -> float:
    """'Please try again in 6.5s' / '850ms' / '1m2.5s' -> seconds (default 20, max 60)."""
    m = re.search(r"try again in\s+(?:(\d+)m)?(\d+(?:\.\d+)?)(ms|s)", detail or "")
    if not m:
        return 20.0
    seconds = float(m.group(2)) / (1000 if m.group(3) == "ms" else 1) + 60 * float(m.group(1) or 0)
    return min(seconds + 1.0, _MAX_RETRY_AFTER)


def _error_detail(exc: HTTPError) -> tuple[str, str]:
    """Provider's error code and short message (e.g. which rate limit was hit), never the request."""
    try:
        data = json.loads(exc.read(2_000_000))
        error = data.get("error", {}) if isinstance(data, dict) else {}
        if not isinstance(error, dict):
            return "", ""
        code, detail = str(error.get("code") or ""), str(error.get("message") or "")
    except Exception:
        return "", ""
    return code, " ".join(detail.split())


def _response_text(body: bytes) -> str:
    try:
        choice = json.loads(body)["choices"][0]
        finish_reason = choice.get("finish_reason")
    except (ValueError, KeyError, IndexError, TypeError, AttributeError, RecursionError):
        raise LLMRequestError("LLM returned an invalid Chat Completions response.") from None
    reason = finish_reason.lower() if isinstance(finish_reason, str) else finish_reason
    if reason in ("length", "max_tokens"):
        raise LLMTruncatedResponseError("LLM output was cut off at the token limit.")
    if reason not in (None, "stop"):
        raise LLMIncompleteResponseError("LLM did not finish the response normally.")
    try:
        content = choice["message"]["content"]
    except (KeyError, TypeError):
        raise LLMRequestError("LLM returned an invalid Chat Completions response.") from None
    if not isinstance(content, str) or not content.strip():
        raise LLMRequestError("LLM returned no usable text.")
    return content


def _wait_for_request_slot(interval: float, not_before: float) -> float:
    """Reserve a request start without holding the lock during sleeps or I/O."""
    global _last_request_start
    while True:
        with _request_lock:
            now = time.monotonic()
            earliest = not_before
            if _last_request_start is not None:
                earliest = max(earliest, _last_request_start + interval)
            delay = earliest - now
            if delay <= 0:
                remaining = _remaining_time()
                _last_request_start = now
                return remaining
        _remaining_time(delay)
        time.sleep(delay)


class _FallbackEligible(LLMRequestError):
    def __init__(self, message: str, wait: float | None):
        super().__init__(message)
        self.wait = wait or 0.0


def llm(prompt: str) -> str:
    """Send a prompt using the primary provider and an optional one-shot fallback."""
    if not isinstance(prompt, str) or not prompt.strip():
        raise LLMRequestError("LLM prompt must be a non-empty string.")

    primary = _load_settings()
    fallback = None
    if any(os.getenv(f"LLM_FALLBACK_{suffix}", "").strip() for suffix in ("API_URL", "MODEL", "API_KEY")):
        url, model, api_key = _load_endpoint("LLM_FALLBACK")
        fallback = replace(primary, url=url, model=model, api_key=api_key, max_retries=0)

    json_mode = _json_mode()
    try:
        return _request(primary, prompt, json_mode, allow_fallback=fallback is not None)
    except _FallbackEligible as original:
        # Honor the final rate-limit delay before switching. The shared pacing
        # gate combines this delay with the configured minimum request interval.
        try:
            _remaining_time(original.wait)
            host = urlsplit(fallback.url).hostname
            model_label = fallback.model if re.fullmatch(r"[A-Za-z0-9_.:/-]{1,128}", fallback.model) else "[redacted]"
            for secret in (primary.api_key, fallback.api_key):
                host = host.replace(secret, "[redacted]")
                model_label = model_label.replace(secret, "[redacted]")
            _logger.info("LLM fallback: host=%s model=%s.", host, model_label)
            return _request(fallback, prompt, json_mode, initial_wait=original.wait)
        except LLMRequestError as failure:
            # Client request errors contain only fixed messages and numeric status.
            _logger.warning("LLM fallback failed: %s", failure)
        raise original from None


def _request(settings: _Settings, prompt: str, json_mode: bool, *,
             allow_fallback: bool = False, initial_wait: float = 0) -> str:
    payload = {
        "model": settings.model,
        "messages": [{"role": "user", "content": prompt}],
    }
    # Opt-in: ask the provider for a guaranteed-valid JSON object (OpenAI-compatible
    # JSON mode). Every agent expects a JSON object, so this avoids broken escapes in code.
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    body = json.dumps(payload).encode("utf-8")
    request = Request(
        settings.url,
        data=body,
        headers={
            "Authorization": f"Bearer {settings.api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            # Some providers (e.g. Groq behind Cloudflare) reject Python's default
            # "Python-urllib" User-Agent with HTTP 403 (error 1010).
            "User-Agent": "DevCrewAI/1.0",
        },
        method="POST",
    )
    opener = build_opener(_NoRedirects())
    not_before = 0.0
    if initial_wait:
        _remaining_time(initial_wait)
        if settings.min_interval:
            not_before = time.monotonic() + initial_wait
        else:
            time.sleep(initial_wait)
    for attempt in range(settings.max_retries + 1):
        retry_after = None
        unavailable = False
        eligible = False
        try:
            remaining = (_wait_for_request_slot(settings.min_interval, not_before)
                         if settings.min_interval else _remaining_time())
            timeout = min(settings.timeout, remaining)
            with opener.open(request, timeout=timeout) as response:
                text = _response_text(response.read())
            _remaining_time()
            return _unwrap_single_object(text) if json_mode else text
        except HTTPError as exc:
            message = f"LLM endpoint returned HTTP {exc.code}."
            retryable = exc.code in _RETRYABLE_HTTP
            eligible = exc.code in (429, 503)
            category = {
                400: "Invalid request.",
                401: "Authentication failed.",
                403: "Access forbidden.",
                404: "Endpoint or model unavailable.",
                413: "Request exceeds the provider size limit. Reduce the input before retrying.",
                422: "Request could not be processed.",
                429: "Rate limit exceeded.",
            }.get(exc.code)
            unavailable = exc.code == 503
            if exc.code == 429 or unavailable:
                retry_after = _retry_after_seconds(exc.headers, allow_date=unavailable)
            if exc.code in (400, 422, 429):
                code, detail = _error_detail(exc)
                if exc.code == 429 and retry_after is None:
                    retry_after = _wait_hint_seconds(detail)
                # Groq JSON mode: the model produced invalid JSON this time; a new attempt usually works.
                if exc.code in (400, 422) and code == "json_validate_failed":
                    category = "Provider could not generate valid JSON."
                    retryable = True
            if category:
                message = f"{message} {category}"
            exc.close()
        except (http.client.RemoteDisconnected, http.client.IncompleteRead):
            message, retryable = "LLM connection ended before the response was complete.", True
        except OSError as exc:
            message, retryable = _network_failure(exc)
            eligible = isinstance(exc.reason if isinstance(exc, URLError) else exc, TimeoutError)
        except (http.client.HTTPException, ValueError):
            message, retryable = "LLM request failed. Check the endpoint configuration.", False

        _remaining_time()
        if not retryable:
            raise LLMRequestError(message)
        if attempt == settings.max_retries:
            exhausted = f"{message} Attempts: {attempt + 1}."
            if allow_fallback and eligible:
                raise _FallbackEligible(exhausted, retry_after)
            raise LLMRequestError(exhausted)
        if unavailable:
            backoff = _SERVICE_UNAVAILABLE_BACKOFF[min(attempt, len(_SERVICE_UNAVAILABLE_BACKOFF) - 1)]
            delay = max(backoff, retry_after or 0.0)
        else:
            delay = retry_after if retry_after is not None else min(0.5 * 2**attempt, 4.0)
        _remaining_time(delay)
        next_attempt = attempt + 2
        _logger.info("LLM retry: %s Attempt %d, waiting %g seconds.", message, next_attempt, delay)
        budget = _budget.get()
        if budget is not None and budget.on_retry is not None:
            budget.on_retry(message, next_attempt, delay)
        _remaining_time(delay)
        if settings.min_interval:
            not_before = time.monotonic() + delay
        else:
            time.sleep(delay)

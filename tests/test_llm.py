import io
import json
import runpy
from unittest.mock import MagicMock, Mock
from urllib.error import HTTPError, URLError

import pytest

import core.llm as client


@pytest.fixture(autouse=True)
def settings(monkeypatch):
    monkeypatch.setenv("LLM_API_URL", "https://example.invalid/v1/chat/completions")
    monkeypatch.setenv("LLM_MODEL", "example-model")
    monkeypatch.setenv("LLM_API_KEY", "fake-key")
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "4.5")
    monkeypatch.setenv("LLM_MAX_RETRIES", "2")
    monkeypatch.delenv("LLM_JSON_MODE", raising=False)


@pytest.fixture
def transport(monkeypatch):
    opener = Mock()
    factory = Mock(return_value=opener)
    sleep = Mock()
    monkeypatch.setattr(client, "build_opener", factory)
    monkeypatch.setattr(client.time, "sleep", sleep)
    return opener, factory, sleep


def response(body):
    result = MagicMock()
    result.__enter__.return_value.read.return_value = body
    return result


def text_response(text="model reply"):
    return response(json.dumps({"choices": [{"message": {"content": text}}]}).encode())


def http_error(status, headers=None, body=b"private prompt in upstream response"):
    return HTTPError(
        "https://example.invalid/v1/chat/completions",
        status,
        "fake-key in upstream error",
        headers or {},
        io.BytesIO(body),
    )


def test_returns_raw_text_and_sends_configured_model(transport):
    opener, _, sleep = transport
    opener.open.return_value = text_response("  model reply\n")

    assert client.llm("example prompt") == "  model reply\n"

    request, = opener.open.call_args.args
    assert opener.open.call_args.kwargs == {"timeout": 4.5}
    assert request.get_method() == "POST"
    assert request.get_header("Authorization") == "Bearer fake-key"
    assert json.loads(request.data) == {
        "model": "example-model",
        "messages": [{"role": "user", "content": "example prompt"}],
    }
    sleep.assert_not_called()


@pytest.mark.parametrize("timeout", [TimeoutError("private prompt"), URLError(TimeoutError())])
def test_retries_timeout_then_returns_text(transport, timeout):
    opener, _, sleep = transport
    opener.open.side_effect = [timeout, text_response()]

    assert client.llm("prompt") == "model reply"
    assert opener.open.call_count == 2
    sleep.assert_called_once_with(0.5)


@pytest.mark.parametrize("status", [408, 429, 500, 502, 503, 504])
def test_retries_transient_http_error(transport, status):
    opener, _, sleep = transport
    error = http_error(status)
    opener.open.side_effect = [error, text_response()]

    assert client.llm("prompt") == "model reply"
    assert error.fp.closed
    sleep.assert_called_once_with(20.0 if status == 429 else 0.5)


def test_retry_limit_counts_additional_attempts(transport):
    opener, _, sleep = transport
    opener.open.side_effect = [http_error(503) for _ in range(3)]

    with pytest.raises(client.LLMRequestError, match=r"HTTP 503\. Attempts: 3") as exc:
        client.llm("private prompt")

    assert str(exc.value) == "LLM endpoint returned HTTP 503. Attempts: 3."
    assert opener.open.call_count == 3
    assert [call.args for call in sleep.call_args_list] == [(0.5,), (1.0,)]


def test_zero_retries_exposes_safe_timeout_error(transport, monkeypatch):
    opener, _, sleep = transport
    monkeypatch.setenv("LLM_MAX_RETRIES", "0")
    opener.open.side_effect = TimeoutError("private prompt")

    with pytest.raises(client.LLMRequestError, match=r"timed out\. Attempts: 1"):
        client.llm("private prompt")
    opener.open.assert_called_once()
    sleep.assert_not_called()


@pytest.mark.parametrize("status,suffix", [
    (307, ""),
    (400, " Invalid request."),
    (401, " Authentication failed."),
    (403, " Access forbidden."),
    (404, " Endpoint or model unavailable."),
])
def test_permanent_http_error_has_no_retry_or_sensitive_details(transport, status, suffix):
    opener, _, sleep = transport
    opener.open.side_effect = http_error(status)

    with pytest.raises(client.LLMRequestError) as exc:
        client.llm("private prompt")

    assert str(exc.value) == f"LLM endpoint returned HTTP {status}.{suffix}"
    opener.open.assert_called_once()
    sleep.assert_not_called()


@pytest.mark.parametrize("name,value", [
    ("LLM_API_URL", "http://example.invalid/v1/chat/completions"),
    ("LLM_API_URL", "https://secret@example.invalid/v1/chat/completions"),
    ("LLM_API_URL", "https://example.invalid:invalid/v1/chat/completions"),
    ("LLM_MODEL", " "),
    ("LLM_TIMEOUT_SECONDS", "NaN"),
    ("LLM_TIMEOUT_SECONDS", "1e100"),
    ("LLM_TIMEOUT_SECONDS", "0"),
    ("LLM_MAX_RETRIES", "6"),
    ("LLM_API_KEY", "injected\nheader"),
])
def test_invalid_settings_fail_before_transport(monkeypatch, transport, name, value):
    _, factory, _ = transport
    monkeypatch.setenv(name, value)

    with pytest.raises(client.LLMConfigurationError, match=name):
        client.llm("prompt")
    factory.assert_not_called()


def test_missing_api_key_fails_before_transport(monkeypatch, transport):
    _, factory, _ = transport
    monkeypatch.delenv("LLM_API_KEY")

    with pytest.raises(client.LLMConfigurationError, match="LLM_API_KEY"):
        client.llm("prompt")
    factory.assert_not_called()


@pytest.mark.parametrize("body", [b"upstream secret", b'{"choices":[]}', b'{"choices":[{"message":{"content":null}}]}'])
def test_invalid_response_is_safe_and_is_not_retried(transport, body):
    opener, _, sleep = transport
    opener.open.return_value = response(body)

    with pytest.raises(client.LLMRequestError, match="LLM returned") as exc:
        client.llm("prompt")

    assert "upstream secret" not in str(exc.value)
    opener.open.assert_called_once()
    sleep.assert_not_called()


def test_import_requires_no_config_or_transport(monkeypatch):
    for name in ("LLM_API_URL", "LLM_MODEL", "LLM_API_KEY"):
        monkeypatch.delenv(name)
    build_opener = Mock(side_effect=AssertionError("import opened a transport"))
    monkeypatch.setattr("urllib.request.build_opener", build_opener)

    assert callable(runpy.run_path(client.__file__)["llm"])
    build_opener.assert_not_called()


@pytest.mark.parametrize("raw,expected", [
    ('[{"ready":true}]', '{"ready": true}'),
    ('[{"files":[]},{"path":"index.html","content":"OK"}]',
     '{"files": [{"path": "index.html", "content": "OK"}]}'),
    ('[{"id":"first","id":"second"}]', None),
    ('[{"files":[]},{"path":"index.html","path":"app.js","content":"OK"}]', None),
    ('[{"nested":{"id":1,"id":2}}]', None),
])
def test_json_mode_payload_and_safe_normalization(monkeypatch, transport, raw, expected):
    monkeypatch.setenv("LLM_JSON_MODE", "1")
    opener, _, _ = transport
    opener.open.return_value = text_response(raw)

    assert client.llm("Return JSON") == (raw if expected is None else expected)
    request, = opener.open.call_args.args
    assert json.loads(request.data)["response_format"] == {"type": "json_object"}
    assert request.get_header("User-agent") == "DevCrewAI/1.0"


def test_json_mode_off_preserves_arrays(transport):
    opener, _, _ = transport
    raw = '[{"ready":true}]'
    opener.open.return_value = text_response(raw)

    assert client.llm("Return JSON") == raw
    assert "response_format" not in json.loads(opener.open.call_args.args[0].data)


def test_groq_validation_failure_retries_without_disclosing_detail(transport):
    opener, _, sleep = transport
    body = b'{"error":{"code":"json_validate_failed","message":"private prompt and fake-key"}}'
    opener.open.side_effect = [http_error(400, body=body) for _ in range(3)]

    with pytest.raises(client.LLMRequestError) as error:
        client.llm("private prompt")

    assert str(error.value) == (
        "LLM endpoint returned HTTP 400. Provider could not generate valid JSON. Attempts: 3."
    )
    assert opener.open.call_count == 3
    assert [call.args for call in sleep.call_args_list] == [(0.5,), (1.0,)]


@pytest.mark.parametrize("headers,wait", [({"Retry-After": "2"}, 2), ({}, 1.85)])
def test_rate_limit_uses_internal_retry_hint(transport, headers, wait):
    opener, _, sleep = transport
    body = b'{"error":{"message":"Please try again in 850ms. private prompt"}}'
    opener.open.side_effect = [http_error(429, headers=headers, body=body), text_response()]

    assert client.llm("private prompt") == "model reply"
    sleep.assert_called_once_with(wait)


def test_oversized_backoff_does_not_sleep_or_retry(monkeypatch, transport):
    opener, _, sleep = transport
    opener.open.side_effect = http_error(429, headers={"Retry-After": "50"})
    monkeypatch.setattr(client.time, "monotonic", lambda: 10.0)

    with client.project_budget(12.0), pytest.raises(client.LLMRequestError, match="time budget"):
        client.llm("prompt")

    opener.open.assert_called_once()
    assert opener.open.call_args.kwargs["timeout"] == 2.0
    sleep.assert_not_called()


def test_rechecks_budget_after_sleep_before_retry(monkeypatch, transport):
    opener, _, sleep = transport
    opener.open.side_effect = http_error(503)
    clock = Mock(side_effect=[10.0, 10.0, 10.0, 10.0, 12.0])
    monkeypatch.setattr(client.time, "monotonic", clock)

    with client.project_budget(12.0), pytest.raises(client.LLMRequestError, match="time budget"):
        client.llm("prompt")

    opener.open.assert_called_once()
    sleep.assert_called_once_with(0.5)


def test_retry_log_uses_safe_reason_and_next_attempt(transport, caplog):
    opener, _, sleep = transport
    body = b'{"error":{"message":"private prompt and fake-key"}}'
    opener.open.side_effect = [
        http_error(429, headers={"Retry-After": "2"}, body=body),
        text_response(),
    ]

    with caplog.at_level("INFO", logger="core.llm"):
        assert client.llm("private prompt") == "model reply"

    assert caplog.messages == [
        "LLM retry: LLM endpoint returned HTTP 429. Rate limit exceeded. Attempt 2, waiting 2 seconds."
    ]
    sleep.assert_called_once_with(2)

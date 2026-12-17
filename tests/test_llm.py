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
    for suffix in ("API_URL", "MODEL", "API_KEY"):
        monkeypatch.delenv(f"LLM_FALLBACK_{suffix}", raising=False)
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "4.5")
    monkeypatch.setenv("LLM_MAX_RETRIES", "2")
    monkeypatch.delenv("LLM_JSON_MODE", raising=False)
    monkeypatch.delenv("LLM_MIN_INTERVAL_SECONDS", raising=False)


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
    sleep.assert_called_once_with({429: 20.0, 503: 30.0}.get(status, 0.5))


def test_retry_limit_counts_additional_attempts(transport):
    opener, _, sleep = transport
    opener.open.side_effect = [http_error(503) for _ in range(3)]

    with pytest.raises(client.LLMRequestError, match=r"HTTP 503\. Attempts: 3") as exc:
        client.llm("private prompt")

    assert str(exc.value) == "LLM endpoint returned HTTP 503. Attempts: 3."
    assert opener.open.call_count == 3
    assert [call.args for call in sleep.call_args_list] == [(30.0,), (45.0,)]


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


def test_timeout_defaults_to_120_seconds_when_unset(monkeypatch):
    monkeypatch.delenv("LLM_TIMEOUT_SECONDS", raising=False)

    assert client._load_settings().timeout == 120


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
    clock = Mock(side_effect=[10.0, 10.0, 10.0, 10.0, 41.0])
    monkeypatch.setattr(client.time, "monotonic", clock)

    with client.project_budget(41.0), pytest.raises(client.LLMRequestError, match="time budget"):
        client.llm("prompt")

    opener.open.assert_called_once()
    sleep.assert_called_once_with(30.0)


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


def test_text_mode_nested_exception_and_context_isolation(monkeypatch, transport):
    from contextvars import copy_context

    monkeypatch.setenv("LLM_JSON_MODE", "1")
    opener, _, _ = transport
    opener.open.return_value = text_response('[{"ok":true}]')
    outside = copy_context()

    with client.text_mode():
        assert client.llm("raw") == '[{"ok":true}]'
        with pytest.raises(ValueError):
            with client.text_mode():
                assert client.llm("nested") == '[{"ok":true}]'
                raise ValueError()
        assert client.llm("restored outer") == '[{"ok":true}]'
        assert outside.run(client.llm, "independent context") == '{"ok": true}'
    assert client.llm("restored JSON") == '{"ok": true}'

    formats = [json.loads(call.args[0].data).get("response_format") for call in opener.open.call_args_list]
    assert formats == [None, None, None, {"type": "json_object"}, {"type": "json_object"}]


@pytest.mark.parametrize("reason,error", [
    ("length", client.LLMTruncatedResponseError),
    ("MAX_TOKENS", client.LLMTruncatedResponseError),
    ("content_filter", client.LLMIncompleteResponseError),
    ("tool_calls", client.LLMIncompleteResponseError),
])
def test_finish_reason_errors_never_retry_or_leak(transport, reason, error):
    opener, _, sleep = transport
    opener.open.return_value = response(json.dumps({"choices": [{
        "finish_reason": reason, "message": {"content": "private partial output"},
    }]}).encode())

    with pytest.raises(error) as exc:
        client.llm("prompt")
    assert "private" not in str(exc.value)
    opener.open.assert_called_once()
    sleep.assert_not_called()


@pytest.mark.parametrize("content", ["", "done"])
def test_stop_checks_content(transport, content):
    opener, _, _ = transport
    opener.open.return_value = response(json.dumps({"choices": [{
        "finish_reason": "stop", "message": {"content": content},
    }]}).encode())
    if content:
        assert client.llm("prompt") == content
    else:
        with pytest.raises(client.LLMRequestError, match="no usable text"):
            client.llm("prompt")


def test_oversized_request_does_not_retry_even_with_json_error_code(transport):
    opener, _, sleep = transport
    opener.open.side_effect = http_error(
        413, headers={"Retry-After": "1"},
        body=b'{"error":{"code":"json_validate_failed","message":"private provider output"}}',
    )
    with pytest.raises(client.LLMRequestError, match="HTTP 413.*size limit") as exc:
        client.llm("prompt")
    assert "private" not in str(exc.value)
    opener.open.assert_called_once()
    sleep.assert_not_called()


@pytest.mark.parametrize("value", ["-1", "nan", "inf", "1e100", "oops"])
def test_invalid_request_interval_is_rejected(monkeypatch, transport, value):
    monkeypatch.setenv("LLM_MIN_INTERVAL_SECONDS", value)
    with pytest.raises(client.LLMConfigurationError, match="LLM_MIN_INTERVAL_SECONDS"):
        client.llm("prompt")
    transport[1].assert_not_called()


@pytest.mark.parametrize("retry_after,expected_wait", [(2, 12), (15, 15)])
def test_pacing_combines_retry_after_and_interval(monkeypatch, transport, retry_after, expected_wait):
    opener, _, sleep = transport
    monkeypatch.setenv("LLM_MIN_INTERVAL_SECONDS", "12")
    monkeypatch.setattr(client, "_last_request_start", None)
    now = [100.0]
    monkeypatch.setattr(client.time, "monotonic", lambda: now[0])
    sleep.side_effect = lambda seconds: now.__setitem__(0, now[0] + seconds)
    opener.open.side_effect = [
        http_error(429, headers={"Retry-After": str(retry_after)}),
        text_response(),
        text_response(),
    ]
    assert client.llm("first") == "model reply"
    assert client.llm("second") == "model reply"
    assert [call.args for call in sleep.call_args_list] == [(expected_wait,), (12,)]


def test_pacing_refuses_wait_beyond_project_deadline(monkeypatch, transport):
    opener, _, sleep = transport
    monkeypatch.setenv("LLM_MIN_INTERVAL_SECONDS", "12")
    monkeypatch.setattr(client, "_last_request_start", 100.0)
    monkeypatch.setattr(client.time, "monotonic", lambda: 101.0)

    with client.project_budget(105), pytest.raises(client.LLMRequestError, match="time budget"):
        client.llm("prompt")
    opener.open.assert_not_called()
    sleep.assert_not_called()


def test_file_generator_uses_text_mode_with_real_client(monkeypatch, transport):
    from agents.file_generation import _call

    monkeypatch.setenv("LLM_JSON_MODE", "1")
    opener, _, _ = transport
    opener.open.return_value = text_response("<h1>App</h1>")

    assert _call(client.llm, "Generate index.html") == "<h1>App</h1>"
    assert "response_format" not in json.loads(opener.open.call_args.args[0].data)


def test_file_generator_preserves_truncation_cause_without_multiplying_retries(transport):
    from agents.file_generation import FileGenerationError, generate_file

    opener, _, sleep = transport
    opener.open.return_value = response(
        b'{"choices":[{"finish_reason":"length","message":{"content":"partial"}}]}'
    )

    file_llm = Mock(wraps=client.llm)
    with pytest.raises(FileGenerationError) as error:
        generate_file(file_llm, "Generate index.html", "index.html")
    assert isinstance(error.value.__cause__, client.LLMTruncatedResponseError)
    # The file layer may retry once; each of its calls must issue exactly one request.
    assert 1 <= file_llm.call_count <= 2
    assert opener.open.call_count == file_llm.call_count
    sleep.assert_not_called()


@pytest.fixture
def fallback_config(monkeypatch):
    monkeypatch.setenv("LLM_FALLBACK_API_URL", "https://backup.invalid/v1/chat/completions")
    monkeypatch.setenv("LLM_FALLBACK_MODEL", "backup-model")
    monkeypatch.setenv("LLM_FALLBACK_API_KEY", "backup-key")


@pytest.mark.parametrize("initial_error", [False, True])
def test_primary_success_does_not_use_fallback(transport, fallback_config, initial_error):
    opener, _, _ = transport
    opener.open.side_effect = ([http_error(503)] if initial_error else []) + [text_response()]
    assert client.llm("prompt") == "model reply"
    assert opener.open.call_count == 1 + initial_error
    assert all(call.args[0].host == "example.invalid" for call in opener.open.call_args_list)


@pytest.mark.parametrize("status", [503, 429, None])
def test_fallback_after_primary_retry_exhaustion(transport, fallback_config, status, caplog):
    opener, _, sleep = transport
    def failure():
        return TimeoutError("private timeout") if status is None else http_error(status, {"Retry-After": "2"})
    opener.open.side_effect = [failure(), failure(), failure(), text_response(), text_response()]
    with caplog.at_level("INFO", logger="core.llm"):
        assert client.llm("private prompt") == "model reply"
        assert client.llm("next") == "model reply"
    requests = [call.args[0] for call in opener.open.call_args_list]
    assert [request.host for request in requests] == ["example.invalid"] * 3 + ["backup.invalid", "example.invalid"]
    assert requests[3].get_header("Authorization") == "Bearer backup-key"
    assert all(requests[i].get_header("Authorization") == "Bearer fake-key" for i in (0, 1, 2, 4))
    assert json.loads(requests[3].data)["model"] == "backup-model"
    assert "backup.invalid model=backup-model" in caplog.text
    assert not any(word in caplog.text for word in ("private", "backup-key", "fake-key"))
    assert [call.args[0] for call in sleep.call_args_list] == {429: [2, 2, 2], 503: [30, 45, 2], None: [0.5, 1.0]}[status]


@pytest.mark.parametrize("status", [400, 401, 403, 413])
def test_permanent_primary_failure_skips_fallback(transport, fallback_config, status):
    opener, _, _ = transport
    opener.open.side_effect = http_error(status)
    with pytest.raises(client.LLMRequestError, match=f"HTTP {status}"):
        client.llm("prompt")
    opener.open.assert_called_once()


@pytest.mark.parametrize("failure", [413, None])
def test_fallback_failure_preserves_primary_error(transport, fallback_config, monkeypatch, caplog, failure):
    opener, _, _ = transport
    monkeypatch.setenv("LLM_MAX_RETRIES", "0")
    opener.open.side_effect = [http_error(503), http_error(413) if failure else TimeoutError("secret")]
    with pytest.raises(client.LLMRequestError, match=r"HTTP 503\. Attempts: 1\."):
        client.llm("prompt")
    assert opener.open.call_count == 2
    assert ("HTTP 413" if failure else "timed out") in caplog.text
    assert "secret" not in caplog.text


@pytest.mark.parametrize("mode,raw", [("0", False), ("1", False), ("1", True)])
def test_fallback_preserves_json_context(monkeypatch, transport, fallback_config, mode, raw):
    from contextlib import nullcontext

    opener, _, _ = transport
    monkeypatch.setenv("LLM_MAX_RETRIES", "0")
    monkeypatch.setenv("LLM_JSON_MODE", mode)
    opener.open.side_effect = [http_error(503), text_response('[{"ok":true}]')]
    with client.text_mode() if raw else nullcontext():
        assert client.llm("prompt") == ('{"ok": true}' if mode == "1" and not raw else '[{"ok":true}]')
    for call in opener.open.call_args_list:
        assert ("response_format" in json.loads(call.args[0].data)) == (mode == "1" and not raw)


def test_truncated_primary_never_falls_back(transport, fallback_config):
    opener, _, _ = transport
    opener.open.return_value = response(b'{"choices":[{"finish_reason":"length"}]}')
    with pytest.raises(client.LLMTruncatedResponseError):
        client.llm("prompt")
    opener.open.assert_called_once()


@pytest.mark.parametrize("deadline,called", [(105, False), (120, True)])
def test_fallback_shares_pacing_retry_after_and_budget(monkeypatch, transport, fallback_config, deadline, called):
    opener, _, sleep = transport
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "30")
    monkeypatch.setenv("LLM_MAX_RETRIES", "0")
    monkeypatch.setenv("LLM_MIN_INTERVAL_SECONDS", "12")
    monkeypatch.setattr(client, "_last_request_start", None)
    now = [100.0]
    monkeypatch.setattr(client.time, "monotonic", lambda: now[0])
    sleep.side_effect = lambda seconds: now.__setitem__(0, now[0] + seconds)
    opener.open.side_effect = [http_error(429, {"Retry-After": "8"}), text_response()]
    with client.project_budget(deadline) as budget:
        if called:
            assert client.llm("prompt") == "model reply"
            sleep.assert_called_once_with(12)
            assert opener.open.call_args.kwargs["timeout"] == 8
        else:
            with pytest.raises(client.LLMRequestError, match="HTTP 429"):
                client.llm("prompt")
            assert budget.blocked
            sleep.assert_not_called()
    assert opener.open.call_count == (2 if called else 1)


@pytest.mark.parametrize("setting,value,field", [
    ("MODEL", "", "LLM_FALLBACK_MODEL"),
    ("API_URL", "http://backup.invalid/v1/chat/completions", "LLM_FALLBACK_API_URL"),
    ("API_KEY", "key with whitespace", "LLM_FALLBACK_API_KEY"),
])
def test_invalid_fallback_settings_do_not_make_a_request(monkeypatch, transport, fallback_config, setting, value, field):
    monkeypatch.setenv(f"LLM_FALLBACK_{setting}", value)
    with pytest.raises(client.LLMConfigurationError, match=field) as error:
        client.llm("prompt")
    assert not value or value not in str(error.value)
    transport[1].assert_not_called()


@pytest.mark.parametrize("retries,expected", [(3, [30, 45, 60]), (5, [30, 45, 60, 60, 60])])
def test_503_backoff_increases_then_caps(monkeypatch, transport, retries, expected):
    opener, _, sleep = transport
    monkeypatch.setenv("LLM_MAX_RETRIES", str(retries))
    opener.open.side_effect = [http_error(503) for _ in expected] + [text_response()]
    assert client.llm("prompt") == "model reply"
    assert [call.args[0] for call in sleep.call_args_list] == expected


@pytest.mark.parametrize("header,expected", [("2", 30), ("45", 45), ("120", 60), ("bad", 30),
                                            ("Thu, 01 Jan 1970 00:17:20 GMT", 40)])
def test_503_respects_retry_after(monkeypatch, transport, header, expected):
    opener, _, sleep = transport
    monkeypatch.setattr(client.time, "time", lambda: 1000)
    opener.open.side_effect = [http_error(503, {"Retry-After": header}), text_response()]
    assert client.llm("prompt") == "model reply"
    sleep.assert_called_once_with(expected)


@pytest.mark.parametrize("deadline,interval,expected", [(129, 12, None), (130, 12, None), (131, 12, 30), (150, 40, 40)])
def test_503_wait_shares_pacing_and_deadline(monkeypatch, transport, deadline, interval, expected):
    opener, _, sleep = transport
    now = [100.0]
    monkeypatch.setattr(client.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(client, "_last_request_start", None)
    monkeypatch.setenv("LLM_MIN_INTERVAL_SECONDS", str(interval))
    sleep.side_effect = lambda delay: now.__setitem__(0, now[0] + delay)
    opener.open.side_effect = [http_error(503), text_response()]
    with client.project_budget(deadline):
        if expected is None:
            with pytest.raises(client.LLMRequestError, match="time budget"):
                client.llm("prompt")
            opener.open.assert_called_once()
            sleep.assert_not_called()
        else:
            assert client.llm("prompt") == "model reply"
            sleep.assert_called_once_with(expected)

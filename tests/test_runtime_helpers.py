from types import SimpleNamespace

import pytest

from dify_plugin.entities.model.message import (
    AssistantPromptMessage,
    DocumentPromptMessageContent,
    ImagePromptMessageContent,
    TextPromptMessageContent,
    UserPromptMessage,
)

from strategies.retries import (
    compute_retry_delay,
    extract_retry_after,
    is_retryable_error,
)
from strategies.streaming import (
    ThinkTagFilter,
    extract_text_content,
    extract_tool_result_text,
    sanitize_history_messages,
)


def test_extract_text_content_string_and_blocks():
    assert extract_text_content("plain") == "plain"
    assert extract_text_content(None) == ""
    content = [
        "a",
        {"type": "text", "data": "b"},
        {"type": "image", "data": "ignored"},
        SimpleNamespace(type="text", data="c"),
        SimpleNamespace(type="image", data="ignored"),
    ]
    assert extract_text_content(content) == "abc"


def test_extract_tool_result_prefers_text_then_json():
    assert extract_tool_result_text(SimpleNamespace(text="result")) == "result"
    assert extract_tool_result_text(SimpleNamespace(json_object={"a": 1})) == '{"a": 1}'
    assert extract_tool_result_text("raw") == "raw"
    assert "text=" in extract_tool_result_text(SimpleNamespace(text=None, value="fallback"))


def test_sanitize_history_keeps_only_textual_content():
    document = DocumentPromptMessageContent(
        format="pdf",
        base64_data="JVBERi0=",
        url="https://example.invalid/doc.pdf",
        mime_type="application/pdf",
        filename="doc.pdf",
    )
    image = ImagePromptMessageContent(
        format="png",
        base64_data="iVBORw0KGgo=",
        url="https://example.invalid/image.png",
        mime_type="image/png",
        filename="image.png",
    )
    history = [
        UserPromptMessage(
            content=[TextPromptMessageContent(data="See attached"), document]
        ),
        AssistantPromptMessage(content="Got it"),
        UserPromptMessage(content=[document]),
        UserPromptMessage(
            content=[image, TextPromptMessageContent(data="What is shown?")]
        ),
        UserPromptMessage(content="plain text"),
    ]

    cleaned = sanitize_history_messages(history)

    assert [message.content for message in cleaned] == [
        "See attached",
        "Got it",
        "What is shown?",
        "plain text",
    ]
    assert all(isinstance(message.content, str) for message in cleaned)
    assert isinstance(history[0].content, list)
    assert len(history[0].content) == 2


def test_think_filter_disabled_removes_blocks():
    stream_filter = ThinkTagFilter(show_reasoning=False)
    visible = "".join(
        stream_filter.feed(chunk)
        for chunk in ["before<think>", "secret", "</think>after", "<think>two</think>end"]
    )
    visible += stream_filter.flush()
    assert visible == "beforeafterend"


def test_think_filter_disabled_handles_every_split():
    raw = "x<think>hidden</think>visible<think>also hidden</think>!"
    for split in range(1, len(raw)):
        stream_filter = ThinkTagFilter(show_reasoning=False)
        visible = stream_filter.feed(raw[:split]) + stream_filter.feed(raw[split:]) + stream_filter.flush()
        assert visible == "xvisible!"

    stream_filter = ThinkTagFilter(show_reasoning=False)
    visible = "".join(stream_filter.feed(char) for char in raw) + stream_filter.flush()
    assert visible == "xvisible!"


def test_think_filter_partial_tag_and_unclosed_block():
    stream_filter = ThinkTagFilter(show_reasoning=False)
    assert stream_filter.feed("hello <thi") == "hello "
    assert stream_filter.flush() == "<thi"

    stream_filter = ThinkTagFilter(show_reasoning=False)
    assert stream_filter.feed("answer<think>unfinished") == "answer"
    assert stream_filter.flush() == ""


def test_think_filter_enabled_passes_everything_through():
    stream_filter = ThinkTagFilter(show_reasoning=True)
    parts = ["<think>", "secret", "</think>", "answer"]
    assert "".join(stream_filter.feed(part) for part in parts) == "".join(parts)
    assert stream_filter.flush() == ""


@pytest.mark.parametrize(
    "exc",
    [
        Exception("Rate Limit Error: 429 Too Many Requests"),
        Exception("HTTP 503 Service Unavailable"),
        Exception("Bad Gateway"),
        Exception("The request timed out"),
        TimeoutError("read timed out"),
        ConnectionResetError("connection reset"),
        type("InvokeRateLimitError", (Exception,), {})("limited"),
    ],
)
def test_retryable_errors(exc):
    assert is_retryable_error(exc) is True


@pytest.mark.parametrize(
    "exc",
    [
        Exception("401 Unauthorized: incorrect api key"),
        Exception("HTTP 400 Bad Request: maximum context length exceeded"),
        Exception("429 Too Many Requests: insufficient_quota"),
        PermissionError("forbidden"),
        ValueError("invalid model name"),
        type("InvokeBadRequestError", (Exception,), {})("bad request"),
    ],
)
def test_non_retryable_errors(exc):
    assert is_retryable_error(exc) is False


def test_status_attributes_and_retry_after():
    class ResponseError(Exception):
        status_code = 429
        retry_after = 2.5

    assert is_retryable_error(ResponseError("limited")) is True
    assert extract_retry_after(ResponseError("limited")) == 2.5
    assert extract_retry_after(SimpleNamespace(headers={"Retry-After": "3"})) == 3.0
    assert extract_retry_after(Exception("Retry-After: 4")) == 4.0


def test_compute_retry_delay_exponential_and_capped():
    assert compute_retry_delay(1000, 0, rng=lambda low, high: 1.0) == 1.0
    assert compute_retry_delay(1000, 1, rng=lambda low, high: 1.0) == 2.0
    assert compute_retry_delay(1000, 2, rng=lambda low, high: 1.0) == 4.0
    assert compute_retry_delay(30000, 3, rng=lambda low, high: 1.0) == 30.0

    class ErrorWithRetryAfter(Exception):
        retry_after = 5

    assert compute_retry_delay(1000, 0, ErrorWithRetryAfter(), rng=lambda low, high: 1.0) == 5.0

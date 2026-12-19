import email.utils
import random
import re
import time
from typing import Any, Callable, Optional


RETRYABLE_STATUS_CODES = frozenset({408, 429, 502, 503, 504})
NON_RETRYABLE_STATUS_CODES = frozenset({400, 401, 403, 404, 405, 409, 413, 422})

RETRYABLE_ERROR_NAMES = frozenset({
    "InvokeRateLimitError",
    "InvokeServerUnavailableError",
    "InvokeConnectionError",
    "RateLimitError",
    "APITimeoutError",
    "APIConnectionError",
    "InternalServerError",
    "ServiceUnavailableError",
    "TimeoutError",
    "ConnectionError",
    "ConnectionResetError",
    "ConnectionAbortedError",
    "TimeoutException",
    "ConnectTimeout",
    "ReadTimeout",
    "RemoteProtocolError",
})
NON_RETRYABLE_ERROR_NAMES = frozenset({
    "InvokeAuthorizationError",
    "InvokeBadRequestError",
    "CredentialsValidateFailedError",
    "AuthenticationError",
    "PermissionDeniedError",
    "BadRequestError",
})

NON_RETRYABLE_MARKERS = (
    "invalid api key",
    "incorrect api key",
    "unauthorized",
    "forbidden",
    "authentication failed",
    "permission denied",
    "insufficient_quota",
    "insufficient quota",
    "quota exceeded",
    "billing hard limit",
    "context_length_exceeded",
    "context length exceeded",
    "maximum context length",
    "context window",
    "content policy",
    "content_filter",
    "invalid_request_error",
    "model not found",
)

RETRYABLE_MARKERS = (
    "rate limit",
    "rate_limit",
    "too many requests",
    "server unavailable",
    "service unavailable",
    "bad gateway",
    "gateway timeout",
    "timed out",
    "timeout",
    "temporarily unavailable",
    "overloaded",
    "try again later",
    "connection reset",
    "connection aborted",
    "connection refused",
    "connection error",
    "remote protocol error",
    "broken pipe",
    "reset by peer",
)

STATUS_CODE_PATTERN = re.compile(r"(?<!\d)(408|429|502|503|504)(?!\d)")
RETRY_AFTER_PATTERN = re.compile(r"retry-after\s*[:=]\s*(\d+(?:\.\d+)?)", re.IGNORECASE)

MAX_RETRY_DELAY_SECONDS = 30.0
MAX_TOTAL_RETRY_WAIT_SECONDS = 60.0


def _exception_chain(exc: BaseException):
    seen = set()
    current: Optional[BaseException] = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        yield current
        current = current.__cause__ or current.__context__


def _status_codes(exc: BaseException) -> set[int]:
    codes = set()
    for error in _exception_chain(exc):
        for attr in ("status_code", "status", "code"):
            raw = getattr(error, attr, None)
            if isinstance(raw, int):
                codes.add(raw)
            elif isinstance(raw, str):
                match = re.fullmatch(r"(?:http[ =/._-]*)?(\d{3})", raw.strip(), re.IGNORECASE)
                if match:
                    codes.add(int(match.group(1)))
        text = str(error)
        codes.update(int(value) for value in STATUS_CODE_PATTERN.findall(text))
        for marker in ("http 429", "status 429", "error 429", "429 too many requests"):
            if marker in text.lower():
                codes.add(429)
        for code in NON_RETRYABLE_STATUS_CODES:
            if re.search(rf"(?:http|status|error)[ =/._-]*{code}\b", text.lower()):
                codes.add(code)
    return codes


def is_retryable_error(exc: BaseException) -> bool:
    names = {type(error).__name__ for error in _exception_chain(exc)}
    if names & NON_RETRYABLE_ERROR_NAMES:
        return False

    codes = _status_codes(exc)
    if codes & NON_RETRYABLE_STATUS_CODES:
        return False

    text = " ".join(str(error) for error in _exception_chain(exc)).lower()
    if any(marker in text for marker in NON_RETRYABLE_MARKERS):
        return False

    if isinstance(exc, (TimeoutError, ConnectionError)):
        return True
    if names & RETRYABLE_ERROR_NAMES:
        return True
    if codes & RETRYABLE_STATUS_CODES:
        return True
    return any(marker in text for marker in RETRYABLE_MARKERS)


def extract_retry_after(exc: BaseException, now: Optional[float] = None) -> Optional[float]:
    now = time.time() if now is None else now
    for error in _exception_chain(exc):
        candidates = [getattr(error, "retry_after", None)]
        headers = getattr(error, "headers", None)
        if headers is not None and hasattr(headers, "get"):
            candidates.append(headers.get("retry-after") or headers.get("Retry-After"))
        response = getattr(error, "response", None)
        response_headers = getattr(response, "headers", None)
        if response_headers is not None and hasattr(response_headers, "get"):
            candidates.append(response_headers.get("retry-after") or response_headers.get("Retry-After"))

        for value in candidates:
            if value is None:
                continue
            if isinstance(value, (int, float)):
                return max(0.0, float(value))
            raw = str(value).strip()
            try:
                return max(0.0, float(raw))
            except ValueError:
                try:
                    parsed = email.utils.parsedate_to_datetime(raw)
                    return max(0.0, parsed.timestamp() - now)
                except (TypeError, ValueError, OverflowError):
                    pass

        match = RETRY_AFTER_PATTERN.search(str(error))
        if match:
            return float(match.group(1))
    return None


def compute_retry_delay(
    interval_ms: int,
    retry_index: int,
    exc: Optional[BaseException] = None,
    rng: Callable[[float, float], float] = random.uniform,
) -> float:
    retry_after = extract_retry_after(exc) if exc is not None else None
    if retry_after is not None:
        return min(max(retry_after, 0.0), MAX_RETRY_DELAY_SECONDS)

    base = max(interval_ms, 0) / 1000.0
    delay = base * (2 ** retry_index)
    if delay:
        delay *= rng(0.8, 1.2)
    return min(delay, MAX_RETRY_DELAY_SECONDS)

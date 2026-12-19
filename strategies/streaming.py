import copy
import json
from typing import Any


def extract_text_content(content: Any) -> str:
    """Extract plain text from a string or a list of text content blocks."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""

    parts = []
    for block in content:
        if isinstance(block, str):
            parts.append(block)
            continue

        if isinstance(block, dict):
            if block.get("type") in (None, "text"):
                value = block.get("data", block.get("text", ""))
                if isinstance(value, str):
                    parts.append(value)
            continue

        if getattr(block, "type", None) == "text":
            value = getattr(block, "data", None)
            if value is None:
                value = getattr(block, "text", "")
            if isinstance(value, str):
                parts.append(value)
    return "".join(parts)


def extract_tool_result_text(message: Any) -> str:
    """Convert a tool result payload to text suitable for the LLM."""
    if isinstance(message, str):
        return message

    text = getattr(message, "text", None)
    if isinstance(text, str):
        return text

    json_object = getattr(message, "json_object", None)
    if json_object is not None:
        return json.dumps(json_object, ensure_ascii=False)

    return str(message)


def sanitize_history_messages(messages: Any) -> list:
    """Keep only textual content from chat history messages.

    Dify may attach document, image, audio or video blocks to historical
    messages. Some model providers cannot serialize those blocks when the
    agent replays the history, so non-text parts are removed.
    """
    cleaned = []
    for message in messages or []:
        content = extract_text_content(getattr(message, "content", None))
        has_tool_calls = bool(getattr(message, "tool_calls", None))
        if not content.strip() and not has_tool_calls:
            continue
        if hasattr(message, "model_copy"):
            cleaned.append(message.model_copy(update={"content": content}))
        else:
            cloned = copy.copy(message)
            cloned.content = content
            cleaned.append(cloned)
    return cleaned


class ThinkTagFilter:
    """Strip streamed <think> blocks while preserving tags split across chunks."""

    OPEN_TAG = "<think>"
    CLOSE_TAG = "</think>"

    def __init__(self, show_reasoning: bool = False):
        self.show_reasoning = show_reasoning
        self._buffer = ""
        self._inside_think = False

    @staticmethod
    def _partial_tag_suffix(text: str, tag: str) -> int:
        lower = text.lower()
        max_len = min(len(text), len(tag) - 1)
        for length in range(max_len, 0, -1):
            if lower.endswith(tag[:length]):
                return length
        return 0

    def feed(self, text: str) -> str:
        if self.show_reasoning or not text:
            return text

        self._buffer += text
        visible_parts = []

        while self._buffer:
            lower = self._buffer.lower()
            if self._inside_think:
                end = lower.find(self.CLOSE_TAG)
                if end == -1:
                    keep = min(len(self._buffer), len(self.CLOSE_TAG) - 1)
                    self._buffer = self._buffer[-keep:] if keep else ""
                    break
                self._buffer = self._buffer[end + len(self.CLOSE_TAG):]
                self._inside_think = False
                continue

            start = lower.find(self.OPEN_TAG)
            if start != -1:
                if start:
                    visible_parts.append(self._buffer[:start])
                self._buffer = self._buffer[start + len(self.OPEN_TAG):]
                self._inside_think = True
                continue

            keep = self._partial_tag_suffix(self._buffer, self.OPEN_TAG)
            emit_len = len(self._buffer) - keep
            if emit_len:
                visible_parts.append(self._buffer[:emit_len])
                self._buffer = self._buffer[emit_len:]
            break

        return "".join(visible_parts)

    def flush(self) -> str:
        if self.show_reasoning:
            return ""
        remainder = self._buffer
        self._buffer = ""
        if self._inside_think:
            self._inside_think = False
            return ""
        return remainder

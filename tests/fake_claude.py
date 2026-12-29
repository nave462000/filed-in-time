"""A stand-in for the Claude API that gives prepared replies, built from the SDK's own types."""

from __future__ import annotations

import copy
import json
from collections.abc import Iterator
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any, cast

from anthropic import Anthropic
from anthropic.types.beta import BetaMessage


def claim(text: str, url: str = "https://garden.example/about") -> dict[str, Any]:
    return {"claim": text, "date": "2026-10", "url": url, "quote": f"{text} on the page"}


ANSWER: dict[str, Any] = {
    "name": "Example Garden Club",
    "same_group": "yes",
    "same_group_evidence": [claim("Same town")],
    "activity": "active",
    "activity_evidence": [claim("Met")],
    "contact": {
        "kind": "email",
        "value": "hello@garden.example",
        "reaches": "the club",
        "confidence": "high",
        "evidence": claim("Contact"),
    },
    "summary": "Found it.",
}
NOT_FOUND: dict[str, Any] = {
    "name": None,
    "same_group": "no page found",
    "same_group_evidence": [],
    "activity": "unknown",
    "activity_evidence": [],
    "contact": None,
    "summary": "Nothing about this group.",
}


def message(stop_reason: str, text: str, container: str | None = None) -> BetaMessage:
    """A reply that used 1,000 tokens of output and one search: 3 cents."""
    return BetaMessage.model_validate(
        {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": "claude-opus-5-6",
            "content": [{"type": "text", "text": text, "citations": None}],
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "container": {"id": container, "expires_at": "2026-12-30T00:00:00Z", "skills": None}
            if container
            else None,
            "usage": {
                "input_tokens": 0,
                "output_tokens": 1_000,
                "server_tool_use": {"web_search_requests": 1, "web_fetch_requests": 0},
            },
        }
    )


def final(answer: dict[str, Any]) -> BetaMessage:
    return message("end_turn", json.dumps(answer))


class FakeClaude:
    """Gives its replies in order. A reply that's an exception is raised."""

    def __init__(self, *replies: BetaMessage | Exception) -> None:
        self.requests: list[dict[str, Any]] = []
        self._replies = list(replies)
        messages = SimpleNamespace(stream=self._stream)
        self.client = cast(Anthropic, SimpleNamespace(beta=SimpleNamespace(messages=messages)))

    @contextmanager
    def _stream(self, **request: Any) -> Iterator[Any]:
        self.requests.append(copy.deepcopy(request))
        reply = self._replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        yield SimpleNamespace(get_final_message=lambda: reply, request_id="req_1")

"""One bounded call to Claude that must answer in a fixed format, and what it cost."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, Literal, NamedTuple

if TYPE_CHECKING:
    from anthropic import Anthropic
    from anthropic.types.beta import BetaMessage, BetaToolUnionParam, BetaUsage

MODEL = "claude-opus-5-6"


class Reply(NamedTuple):
    """What came back from one call."""

    answer: dict[str, Any] | None
    """The answer, or None if the call didn't end with a usable one."""
    stop_reason: str
    cost: float
    usage: dict[str, int]
    request_id: str


def ask(
    client: Anthropic,
    instructions: str,
    question: str,
    answer_format: dict[str, Any],
    *,
    effort: Literal["low", "medium"],
    max_tokens: int,
    tools: Sequence[BetaToolUnionParam] = (),
    max_resumes: int = 0,
) -> Reply:
    """Ask one question. `max_resumes` is how often to pick up a turn that paused for its tools."""
    messages: list[Any] = [{"role": "user", "content": question}]
    container: str | None = None
    usage: dict[str, int] = {}
    for _ in range(max_resumes + 1):
        with client.beta.messages.stream(
            model=MODEL,
            max_tokens=max_tokens,
            system=instructions,
            messages=messages,
            tools=list(tools),
            output_config={
                "effort": effort,
                "format": {"type": "json_schema", "schema": answer_format},
            },
            # Each search or page view sends the conversation again, so caching it pays off.
            cache_control={"type": "ephemeral"} if tools else None,
            # If a safety check declines the request, another Claude model answers it instead.
            fallbacks="default",
            betas=["server-side-fallback-2026-07-01"],
            container=container,
        ) as stream:
            message = stream.get_final_message()
            request_id = stream.request_id
        for name, count in _count(message.usage).items():
            usage[name] = usage.get(name, 0) + count
        if message.stop_reason != "pause_turn":
            break
        messages.append({"role": "assistant", "content": message.content})
        container = message.container.id if message.container else container
    return Reply(
        answer=_answer(message),
        stop_reason=str(message.stop_reason),
        cost=cost(usage),
        usage=usage,
        request_id=request_id or "",
    )


def _answer(message: BetaMessage) -> dict[str, Any] | None:
    if message.stop_reason != "end_turn":
        return None
    texts = [block.text for block in message.content if block.type == "text"]
    try:
        answer = json.loads(texts[-1])
    except (IndexError, json.JSONDecodeError):
        return None
    return answer if isinstance(answer, dict) else None


# US dollars, from https://platform.claude.com/docs/en/about-claude/pricing on December 29, 2026.
_PER_MILLION_TOKENS = {
    "input_tokens": 4.00,
    "cache_creation_input_tokens": 5.00,
    "cache_read_input_tokens": 0.20,
    "output_tokens": 20.00,
}
_PER_SEARCH = 0.01


def _count(usage: BetaUsage) -> dict[str, int]:
    counts = {name: getattr(usage, name) or 0 for name in _PER_MILLION_TOKENS}
    tools = usage.server_tool_use
    counts["searches"] = tools.web_search_requests if tools else 0
    counts["pages"] = tools.web_fetch_requests if tools else 0
    return counts


def cost(usage: dict[str, int]) -> float:
    """What the tokens and searches of a call cost, in dollars."""
    tokens = sum(
        usage.get(name, 0) * price / 1_000_000 for name, price in _PER_MILLION_TOKENS.items()
    )
    return tokens + usage.get("searches", 0) * _PER_SEARCH


def may_have_cost(error: BaseException) -> bool:
    """Whether a call that failed may still be billed, because it broke off partway."""
    import anthropic

    if isinstance(error, anthropic.APIStatusError):
        return error.status_code < 400  # An error in the middle of a reply that had started.
    return isinstance(error, anthropic.APIConnectionError)

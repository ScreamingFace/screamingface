"""Decode and classify one AI Gateway chat-completions choice."""

from __future__ import annotations

from dataclasses import dataclass

from screamingface_engine.model_outcomes import ModelOutcome
from screamingface_engine.world.errors import RunnerRequestError


@dataclass(frozen=True, slots=True)
class Choice:
    """One chat-completions choice reduced to what the Runner consumes."""

    content: str | None
    tool_calls: list[dict] | None
    finish_reason: str | None
    refusal: str | None
    # WHY captured: reasoning models can finish a turn with ALL text in the reasoning
    # channel and `content: null`. Distinguishing that from a truly empty message is what
    # separates "the model wrote no answer" from "the gateway sent garbage" (OME-1126).
    has_reasoning: bool = False
    # FEATURE (OME-2160): the reasoning text itself, so a chat turn can return its Final Step's
    # reasoning to the caller. None when the reply carried no non-blank reasoning string.
    # INVARIANT: message content — never logged, never put in a trace span or a run event.
    reasoning: str | None = None


def parse_choice(data: dict) -> Choice:
    """Pull the first choice out of a chat-completions response."""
    try:
        choice = data["choices"][0]
        message = choice["message"]
        content = message.get("content")
        tool_calls = message.get("tool_calls")
        finish_reason = choice.get("finish_reason")
        refusal = message.get("refusal")
        reasoning = _reasoning_of(message)
    except (KeyError, IndexError, TypeError) as exc:
        raise RunnerRequestError(
            "malformed aigateway response", code="aigateway_bad_response", permanent=True
        ) from exc
    return Choice(
        content=content,
        tool_calls=tool_calls,
        finish_reason=finish_reason if isinstance(finish_reason, str) else None,
        refusal=refusal if isinstance(refusal, str) and refusal.strip() else None,
        has_reasoning=reasoning is not None,
        reasoning=reasoning,
    )


_REASONING_KEYS = ("reasoning_content", "reasoning")
"""The reply fields that can hold reasoning text, in the order they are read."""


def _reasoning_of(message: dict) -> str | None:
    """The first reasoning field that holds text, or None.

    WHY each field in turn, not the first one present: a provider can send a blank or non-text
    `reasoning_content` beside a real `reasoning`; taking the first present value would lose the
    text and, when `content` is null, turn a reasoning-only reply (`model_empty_content`) into a
    malformed one (`aigateway_bad_response`).
    """
    for key in _REASONING_KEYS:
        text: str | None = _reasoning_text(message.get(key))
        if text is not None:
            return text
    return None


def _reasoning_text(raw: object) -> str | None:
    """The reasoning string of a reply, or None when it is absent, blank or not a string."""
    return raw if isinstance(raw, str) and raw.strip() else None


def raise_if_unusable(choice: Choice, *, max_tokens: object | None = None) -> None:
    """Reject a refusal, a token-exhausted empty turn, or a choice carrying neither
    answer nor tool call.

    `max_tokens` is the budget the REQUEST asked for (when it set one) so the
    token-cap message can name the exact number to raise instead of a vague hint.
    """
    # INVARIANT: refusal precedes emptiness because content-filter turns normally carry null text.
    if choice.finish_reason == "content_filter" or choice.refusal is not None:
        raise RunnerRequestError(
            "provider refused the request",
            code="provider_refusal",
            permanent=True,
            outcome=ModelOutcome(choice.finish_reason, choice.refusal),
        )
    # INVARIANT: token exhaustion precedes the malformed fallback — an all-reasoning
    # `length` turn carries no text by construction, and labeling it a gateway fault
    # sends the reader debugging the wrong component. Truncated-but-present text is
    # NOT rejected here: a partial answer may still be usable downstream.
    if (
        choice.finish_reason == "length"
        and not choice.tool_calls
        and not (choice.content or "").strip()
    ):
        budget = f"max_tokens={max_tokens}" if max_tokens is not None else "its max_tokens budget"
        raise RunnerRequestError(
            f"model ran out of tokens before completing an answer (finish_reason=length; "
            f"{budget} was fully consumed — for reasoning models thinking counts against it). "
            "Raise max_tokens on this call.",
            code="model_token_cap",
            permanent=True,
            outcome=ModelOutcome(choice.finish_reason, choice.refusal),
        )
    # INVARIANT: a complete turn whose only text sits in the reasoning channel is the
    # MODEL's behavior, never a gateway fault — a live run misfiled exactly this shape as
    # `aigateway_bad_response` and sent the operator debugging a healthy gateway
    # (OME-1126). The message is written sanitizer-safe (no path-like tokens, under the
    # 200-char public cap) so `public_error` publishes it verbatim.
    if not choice.tool_calls and choice.content is None and choice.has_reasoning:
        raise RunnerRequestError(
            "model returned no message content — its reply carried only reasoning text "
            f"(finish_reason={choice.finish_reason}). The model, not the gateway, "
            "produced an empty answer.",
            code="model_empty_content",
            permanent=True,
            outcome=ModelOutcome(choice.finish_reason, choice.refusal),
        )
    if not choice.tool_calls and choice.content is None:
        raise RunnerRequestError(
            "malformed aigateway response", code="aigateway_bad_response", permanent=True
        )

"""Versioned SDK defaults for Candidate answer and synthesis policy."""

from __future__ import annotations

from collections.abc import Mapping

DEFAULT_ANSWER_PROMPT = (
    "Answer the request accurately and completely. "
    "Follow every instruction and formatting constraint in the request."
)
DEFAULT_SYNTHESIS_PROMPT = (
    "Produce the final answer to the original request. "
    "Synthesize the strongest supported answer from the panel responses, and follow every "
    "instruction and formatting constraint in the original request."
)
# A27 (spec D17.3): the prompt of a query model that has none.
DEFAULT_QUERY_PROMPT = "Write one short search query for the request. Reply with the query only."


def role_default_prompt(role: str | None) -> str:
    """The prompt that the compiler gives a model call of this role when it has none.

    WHY one function: the compiler writes the prompt, and the URL4 reader removes it again when
    it builds the recipe. The two must agree for each role.
    """

    if role == "query":
        return DEFAULT_QUERY_PROMPT
    return DEFAULT_SYNTHESIS_PROMPT if role == "synthesis" else DEFAULT_ANSWER_PROMPT


def resolved_params(
    overrides: Mapping[str, str | int | float | bool],
) -> tuple[tuple[str, str], ...]:
    """Encode only Candidate parameters the researcher explicitly selected."""

    return tuple((name, _scalar(value)) for name, value in overrides.items())


def _scalar(value: str | int | float | bool) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


__all__: list[str] = []

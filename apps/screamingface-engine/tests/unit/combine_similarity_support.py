"""Test-only builders for a similarity vote through the combine endpoint (OME-2183, unit 1).

Role: the spec, the SIMILARITY_RESULT text and the combine context that the similarity tests share,
so that each test file states only its own scenario.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from combine_support import context_text, vote_spec

from screamingface_engine.combine.similarity import SIMILARITY_RESULT_SCHEMA, text_digest
from screamingface_engine.combine.similarity_spec import SIMILARITY_SPEC_SCHEMA

SIMILARITY_MODEL = "google/gemini-embedding-001"


def step(op_id: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"op": op_id, "args": {} if args is None else args}


def similarity_spec(member_count: int = 3, **overrides: Any) -> dict[str, Any]:
    """A similarity vote over the whole text of each member (whole, identity), threshold 0.85."""
    spec = vote_spec(
        member_count,
        reducer="similarity_vote",
        extract=step("whole@1"),
        normalize=step("identity@1"),
        reduce=step("similarity_mode@1", {"threshold": 0.85}),
        select=step("first_holder@1"),
    )
    spec.update(overrides)
    return spec


def similarity_result(
    texts: Sequence[str], matrix: Sequence[Sequence[float]], members: Sequence[str] | None = None
) -> str:
    """One SIMILARITY_RESULT text over ``texts`` (the voter values, in author order)."""
    ids = [f"member_{index}" for index in range(1, len(texts) + 1)] if members is None else members
    return json.dumps(
        {
            "schema": SIMILARITY_RESULT_SCHEMA,
            "model": "text-embedding-3-small",
            "dimensions": 1536,
            "members": list(ids),
            "digests": [text_digest(text) for text in texts],
            "matrix": [list(row) for row in matrix],
            "usage": {"input_tokens": 12, "cost_usd": "0"},
        }
    )


def similarity_context(outputs: Sequence[str], similarity: str | None) -> str:
    """The combine context of these member outputs, with the similarity text when there is one."""
    body = json.loads(context_text(list(outputs)))
    if similarity is not None:
        body["similarity"] = similarity
    return json.dumps(body)


def similarity_intent(member_count: int = 3, **overrides: Any) -> str:
    """One SIMILARITY_SPEC text over member_1..member_n (whole, identity)."""
    spec = {
        "schema": SIMILARITY_SPEC_SCHEMA,
        "model": SIMILARITY_MODEL,
        "members": [f"member_{index}" for index in range(1, member_count + 1)],
        "extract": step("whole@1"),
        "normalize": step("identity@1"),
    }
    spec.update(overrides)
    return json.dumps(spec)

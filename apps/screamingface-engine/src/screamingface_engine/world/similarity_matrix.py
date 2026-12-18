"""The pure similarity arithmetic of the similarity vote (OME-2183, units 3 and 4).

FEATURE: OME-2183 unit 3. The distinct texts, the cosine matrix, the cost rule and the
SIMILARITY_RESULT text that the similarity route uses (PRD similarity-call section 2.1 steps 2, 3
and 5, section 4; contracts C2 and C4; plan P1 and P12).
INVARIANT: pure. The module imports only the standard library and the combine similarity leaf. It
does no I/O and no logging. Each pair of distinct texts is computed one time and mirrored, so the
matrix is symmetric and the same vectors give the same bytes (SC-19).
WHY math.fsum: it gives each sum with one exact rounding, so the value does not depend on the order
of the terms.
"""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from decimal import Decimal, localcontext

from screamingface_engine.combine.similarity import SIMILARITY_RESULT_SCHEMA, text_digest

MAX_DISTINCT_TEXTS = 16  # contracts C2 Size

__all__ = [
    "MAX_DISTINCT_TEXTS",
    "call_cost",
    "cosine",
    "distinct_texts",
    "result_text",
    "similarity_rows",
]


def distinct_texts(values: Sequence[str]) -> tuple[str, ...]:
    """The distinct texts that are not empty, in first-appearance order."""
    seen: dict[str, None] = {}
    for value in values:
        if value != "":
            seen.setdefault(value, None)
    return tuple(seen)


def cosine(first: Sequence[float], second: Sequence[float]) -> float:
    dot = math.fsum(a * b for a, b in zip(first, second, strict=True))
    norm = math.sqrt(math.fsum(a * a for a in first)) * math.sqrt(math.fsum(b * b for b in second))
    # INVARIANT: the adapter refuses such a vector first; this is the arithmetic's own guard.
    if not (norm > 0.0 and math.isfinite(norm)):
        raise ValueError("a vector has no direction")
    value = dot / norm
    # WHY + 0.0: it turns -0.0 into 0.0, so a cell never shows a negative zero.
    return min(1.0, max(-1.0, value)) + 0.0


def similarity_rows(
    values: Sequence[str], texts: Sequence[str], vectors: Sequence[Sequence[float]]
) -> tuple[tuple[float, ...], ...]:
    """The square matrix of the voter values; vectors[k] belongs to texts[k]."""
    if len(texts) >= 2 and len(vectors) != len(texts):
        raise ValueError("one vector for each distinct text")
    index = {text: position for position, text in enumerate(texts)}
    # WHY a cache keyed by the sorted index pair: each unordered pair is computed one time, and
    # both cells of the pair read the same float.
    computed: dict[tuple[int, int], float] = {}
    rows: list[tuple[float, ...]] = []
    for first in values:
        row: list[float] = []
        for second in values:
            row.append(_pair(first, second, index, vectors, computed))
        rows.append(tuple(row))
    return tuple(rows)


def _pair(
    first: str,
    second: str,
    index: dict[str, int],
    vectors: Sequence[Sequence[float]],
    computed: dict[tuple[int, int], float],
) -> float:
    if first == second:
        return 1.0
    if first == "" or second == "":
        return 0.0
    key = (index[first], index[second])
    key = (min(key), max(key))
    if key not in computed:
        computed[key] = cosine(vectors[key[0]], vectors[key[1]])
    return computed[key]


def call_cost(
    reply_cost: Decimal | None, prompt_tokens: int | None, price: Decimal | None
) -> Decimal | None:
    """The cost of one embedding call: the first source present (P1, P12).

    The sources are the reply cost, then the estimate from the prompt tokens and the price per
    million tokens, then zero. None means the call has a price but no token count, which the
    caller reports as embedding_bad_response.
    """
    if reply_cost is not None:
        return reply_cost
    if price is None:
        return Decimal(0)
    return _estimate(prompt_tokens, price)


def _estimate(prompt_tokens: int | None, price: Decimal) -> Decimal | None:
    if prompt_tokens is None:
        return None
    # WHY exact decimal arithmetic with no rounding: the estimate is written as an exact value.
    with localcontext() as context:
        context.prec = 200
        return (Decimal(prompt_tokens) * price).scaleb(-6)


def result_text(
    *,
    model: str,
    dimensions: int | None,
    members: Sequence[str],
    values: Sequence[str],
    rows: Sequence[Sequence[float]],
    input_tokens: int | None,
    cost_usd: str,
) -> str:
    """The SIMILARITY_RESULT text of one step (contracts C4). The key order is the contract."""
    body = {
        "schema": SIMILARITY_RESULT_SCHEMA,
        "model": model,
        "dimensions": dimensions,
        "members": list(members),
        "digests": [text_digest(value) for value in values],
        "matrix": [list(row) for row in rows],
        "usage": {"input_tokens": input_tokens, "cost_usd": cost_usd},
    }
    return json.dumps(body, ensure_ascii=False, separators=(",", ":"), allow_nan=False)

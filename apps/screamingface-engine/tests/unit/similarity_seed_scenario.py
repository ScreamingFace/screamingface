"""Test-only scenario for the hash seed check of similarity_mode@1 (OME-2183, OP-15).

Role: `test_combine_similarity_mode.py` runs `scenario()` in a fresh interpreter for each seed and
compares the output. The scenario has two ties of score 2, so creation order is what must hold.
"""

from __future__ import annotations

import dataclasses

from combine_golden_support import combine_input, member_readings

from screamingface_engine.combine.operators.similarity import similarity_mode
from screamingface_engine.combine.ports import SimilarityMatrix

_MEMBERS = tuple(f"member_{number}" for number in range(1, 6))
_ROWS = (
    (1.0, 0.1, 0.9, 0.2, 0.3),
    (0.1, 1.0, 0.1, 0.3, 0.92),
    (0.9, 0.1, 1.0, 0.2, 0.3),
    (0.2, 0.3, 0.2, 1.0, 0.4),
    (0.3, 0.92, 0.3, 0.4, 1.0),
)


def scenario() -> str:
    """The tally of a five-voter similarity vote, as a repr of (value, score, holders) rows."""
    readings = member_readings(["C", "A", "C", "B", "A"])
    matrix = SimilarityMatrix("m", 3, _MEMBERS, _ROWS)
    combined = dataclasses.replace(combine_input(readings), similarity=matrix)
    tally = similarity_mode(combined, {"threshold": 0.85}).tally or ()
    return repr([(row.value, str(row.score), row.holders) for row in tally])

"""The similarity evidence the SDK decodes is the evidence the Engine writes (OME-2183, P4).

FEATURE: ``data/combine_contract/similarity_evidence_cases.json`` holds the canonical JSON of the
evidence the real combine core writes for two similarity_vote scenarios: the OP-S1 vote (three
voters, 0.93 / 0.41 / 0.38, threshold 0.85) and the same vote with one failed member.
STORY: as a maintainer, I change the similarity record on one side and a test on the other side
fails, instead of the SDK decoder drifting from the Engine silently.
INVARIANT defended: this is a CONTRACT FIXTURE. The expected bytes are whatever the Engine writes
today, and the file pins them; the hand-computed min and mean of the OP-S1 record are checked on
the file too (OP-22, OP-23, OP-24).
A NEW file, not ``evidence_cases.json`` (plan P4): the shared 26-case file and its count pins stay
untouched. A deliberate change is made by running this file as a script (``write_fixture()``) and
reviewing the diff. A missing fixture file FAILS here; it is never skipped.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest
from combine_similarity_support import similarity_context as _context
from combine_similarity_support import similarity_result as _result
from combine_similarity_support import similarity_spec as _spec
from combine_support import run, spec_text
from test_combine_evidence_contract_fixture import canonical_evidence

from screamingface_engine.combine.builtins import BUILTIN_OPERATORS
from screamingface_engine.combine.endpoint import CombineOutcome
from screamingface_engine.combine.evidence import CombineEvidence

FIXTURE = Path(__file__).parent / "data" / "combine_contract" / "similarity_evidence_cases.json"

_TEXTS = ("Paris", "It is Paris", "Lyon")
_MATRIX = [[1.0, 0.93, 0.41], [0.93, 1.0, 0.38], [0.41, 0.38, 1.0]]


def _run(spec: dict[str, Any], outputs: Sequence[str], similarity: str) -> CombineOutcome:
    return run(spec_text(spec), _context(outputs, similarity), registry=BUILTIN_OPERATORS)


def _three_voters() -> CombineEvidence:
    return _run(_spec(), _TEXTS, _result(_TEXTS, _MATRIX)).evidence


def _one_failed_member() -> CombineEvidence:
    texts = ("Paris", "It is Paris")
    return _run(_spec(), (*texts, ""), _result(texts, [[1.0, 0.93], [0.93, 1.0]])).evidence


SCENARIOS: dict[str, Callable[[], CombineEvidence]] = {
    "similarity_vote": _three_voters,
    "similarity_vote_failed_member": _one_failed_member,
}


def write_fixture() -> None:
    """Regenerate ``similarity_evidence_cases.json`` from the real core (run as a script)."""
    cases = {name: json.loads(canonical_evidence(build())) for name, build in SCENARIOS.items()}
    FIXTURE.write_text(json.dumps(cases, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _fixture() -> dict[str, Any]:
    assert FIXTURE.is_file(), f"missing contract fixture {FIXTURE}; run write_fixture()"
    loaded = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_the_engine_similarity_evidence_is_the_fixture_byte_for_byte(name: str) -> None:
    pinned = _fixture()[name]

    assert canonical_evidence(SCENARIOS[name]()) == json.dumps(
        pinned, ensure_ascii=False, separators=(",", ":")
    )


def test_the_similarity_fixture_holds_exactly_the_scenarios() -> None:
    assert list(_fixture()) == list(SCENARIOS)


def test_the_similarity_fixture_holds_only_similarity_votes() -> None:
    # WHY: the shared fixture test adds the reducers of this file to its own. A case of another
    # reducer here could hide a scenario that is missing in the shared file.
    assert {case["reducer"] for case in _fixture().values()} == {"similarity_vote"}


def test_the_similarity_fixture_holds_the_hand_computed_summary() -> None:
    cases = _fixture()
    vote = cases["similarity_vote"]

    assert vote["reducer"] == "similarity_vote"
    assert vote["similarity"]["min"] == 0.38
    assert vote["similarity"]["mean"] == 0.5733333333333334

    failed = cases["similarity_vote_failed_member"]
    # WHY: a pair with a failed member counts 0, so the three asked members give (0.93 + 0 + 0) / 3.
    assert failed["similarity"]["min"] == 0.0
    assert failed["similarity"]["mean"] == 0.31


if __name__ == "__main__":
    write_fixture()

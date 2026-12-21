"""The prepared root GET's static scan: the inputs its admission holds, read as its run reads them.

FEATURE: Unit 6 prepared Router inputs (C14). Before the admission transaction the App reads a
marked ``q`` once, with no I/O, through the same two reads the run makes before it schedules.
INVARIANT: one carrier report per admission scan, shared by both reads.
INVARIANT: the sources are the run's own: its question, then each definition reference by binding;
a ``q`` the run's reads refuse is refused.
INVARIANT: a marked ``q`` is never downgraded: one the run would refuse, url4 cannot read within its
depth, or that names no prepared input is refused, never admitted as an ordinary run.
"""

from __future__ import annotations

import hashlib

import pytest
from router_block_support import QUESTION
from router_support import ROUTER, fixed_definition
from test_prepared_marker import MARKED, QUESTION_CALL
from test_router_prepared_executor import _DEFINITION_REF, _body, _inline, _prepared

from screamingface_engine.router_definition import canonical
from screamingface_engine.world import gateway_endpoints
from screamingface_engine.world.errors import RunnerRequestError
from screamingface_engine.world.gateway_endpoints import prepared_get_sources
from screamingface_engine.world.router_definition_set import DefinitionSet, prepared_references
from screamingface_engine.world.router_prepared_input import SourceBinding
from url4.core.errors import ResolutionError

# WHY digests of the bytes themselves: the expected inputs never come from the scan under test.
_QUESTION = SourceBinding("question", "question", hashlib.sha256(QUESTION.encode()).hexdigest())
_DEFINITION = SourceBinding(
    ROUTER, "definition", hashlib.sha256(canonical(fixed_definition())).hexdigest()
)

SOURCES = {
    "sole prepared root": (_prepared(_body()), (_QUESTION,)),
    "definition by reference": (_inline(_body(_DEFINITION_REF)), (_DEFINITION,)),
    "both": (_prepared(_body(_DEFINITION_REF)), (_QUESTION, _DEFINITION)),
}


def _declarations(q: str) -> DefinitionSet:
    declarations = gateway_endpoints.run_declarations(q, "expression")
    assert declarations is not None
    return declarations


@pytest.fixture
def reports(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every carrier report the scans below build, by the expression each was built for."""
    built: list[str] = []
    inspect = vars(gateway_endpoints)["inspect_execution_carriers"]

    def counted(expression: str, **options: object) -> object:
        built.append(expression)
        return inspect(expression, **options)

    monkeypatch.setitem(vars(gateway_endpoints), "inspect_execution_carriers", counted)
    return built


@pytest.mark.parametrize(("q", "sources"), SOURCES.values(), ids=SOURCES.keys())
def test_a_prepared_root_holds_the_inputs_its_run_reads(
    q: str, sources: tuple[SourceBinding, ...]
) -> None:
    declarations = _declarations(q)
    plan = gateway_endpoints.prepared_question_plan(q, "expression", declarations, served=True)
    references = prepared_references(declarations)
    run_reads = [("question", plan.digest)] if plan is not None else []
    run_reads += [(name, ref.removeprefix("sha256:")) for name, ref in references.items()]

    assert prepared_get_sources(q) == sources
    assert [(source.binding, source.sha256) for source in sources] == run_reads


@pytest.mark.parametrize(("q", "sources"), SOURCES.values(), ids=SOURCES.keys())
def test_the_admission_scan_builds_one_report_where_the_run_builds_two(
    reports: list[str], q: str, sources: tuple[SourceBinding, ...]
) -> None:
    assert prepared_get_sources(q) == sources
    assert reports == [q]

    declarations = gateway_endpoints.run_declarations(q, "expression")
    gateway_endpoints.prepared_question_plan(q, "expression", declarations, served=True)
    assert reports == [q, q, q]


def _run_refuses(q: str) -> bool:
    """Whether the run's own reads, before it schedules anything, refuse ``q``."""
    try:
        declarations = gateway_endpoints.run_declarations(q, "expression")
        gateway_endpoints.prepared_question_plan(q, "expression", declarations, served=True)
    except ResolutionError:
        return True
    return False


@pytest.mark.parametrize("q", MARKED.values(), ids=MARKED.keys())
def test_a_marked_root_is_held_or_refused_never_ordinary(q: str) -> None:
    refused_by_run = _run_refuses(q)
    try:
        sources = prepared_get_sources(q)
    except RunnerRequestError as refused:
        assert (refused.code, refused.permanent) == ("invalid_request", True)
        assert str(refused) == "the prepared root is not one its run can read"
    else:
        assert sources
        assert not refused_by_run
        assert q in {root for root, _ in SOURCES.values()}


REFUSED = {
    "no prepared input": MARKED["question route in a list"],
    "unparseable": MARKED["unparseable root"],
    "a definition claim with no reference": MARKED["broken definition claim"],
    "a question call that is not the root": MARKED["question call in an answer intent"],
    "an unterminated quote after the root": QUESTION_CALL + " /x()!'",
    "sources too deep for url4 to read": "{a: " * 4000 + QUESTION_CALL + "}" * 4000,
}


@pytest.mark.parametrize("q", REFUSED.values(), ids=REFUSED.keys())
def test_a_root_its_run_cannot_read_is_refused(q: str) -> None:
    with pytest.raises(RunnerRequestError, match="not one its run can read") as refused:
        prepared_get_sources(q)
    assert (refused.value.code, refused.value.permanent) == ("invalid_request", True)


# A Run's Candidate start reads its Router definitions by reference, never a prepared question.
def test_a_candidate_start_holds_its_definitions_only(reports: list[str]) -> None:
    q, sources = SOURCES["definition by reference"]

    assert prepared_get_sources(q, question=False) == sources == (_DEFINITION,)
    assert reports == [q]


RUN_REFUSED = {
    "sole prepared root": SOURCES["sole prepared root"][0],
    "question and definition": SOURCES["both"][0],
    "a question call in an answer intent": MARKED["question call in an answer intent"],
    **REFUSED,
}


@pytest.mark.parametrize("q", RUN_REFUSED.values(), ids=RUN_REFUSED.keys())
def test_a_candidate_start_with_a_question_or_no_definition_is_refused(q: str) -> None:
    with pytest.raises(RunnerRequestError, match="not one its run can read") as refused:
        prepared_get_sources(q, question=False)
    assert (refused.value.code, refused.value.permanent) == ("invalid_request", True)

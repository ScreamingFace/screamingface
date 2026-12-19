"""What the run's static scan refuses, and what it leaves alone, through the real executor.

FEATURE: Router Recipe extension, Unit 6 prepared inputs. A run
whose text only mentions the question route runs as it always did; a run that calls the route in
any shape but the sole prepared root, or that claims a broken definition reference, is refused
before its authority opens, its question is read or any node runs.
STORY: as an SDK caller, a question that quotes the internal route still gets its answer; as an
Engine operator, a smuggled question call or a broken reference costs nothing and reads nothing.
"""

from __future__ import annotations

import pytest
from router_ref_support import reference, transport
from router_support import fixed_definition, router_gateway
from test_router_prepared_executor import (
    _body,
    _execute,
    _prepared,
    _stored,
)
from test_router_prepared_root import _VARIANTS
from test_router_prepared_run import _Opener

from screamingface_engine.world.router_spec import DEFINITION_INVALID, MAX_SPEC_BYTES
from screamingface_engine.world.router_steps import ROUTER_ANSWER_ROUTE, ROUTER_QUESTION_ROUTE
from url4.core.errors import ResolutionError
from url4.wire.subrequest import quote_prompt as quote


def _asked(question: str) -> str:
    """The inline Router answer over the C13 block, for ``question``."""
    return f"{ROUTER_ANSWER_ROUTE}({{input: {quote(question)}}})!{quote(_body())}"


@pytest.mark.asyncio
@pytest.mark.parametrize("served", [True, False], ids=["served", "unserved"])
async def test_a_question_quoting_the_route_answers_like_any_other_question(served: bool) -> None:
    plain_gateway, quoting_gateway = router_gateway(), router_gateway()
    opener = _Opener(_stored()) if served else None

    plain = await _execute(plain_gateway, _asked("Refer to the question route in the manual"))
    quoting = await _execute(
        quoting_gateway, _asked(f"See {ROUTER_QUESTION_ROUTE} in the manual"), opener
    )

    # INVARIANT: prose is no call; the ordinary inline run is unchanged.
    assert quoting.document()["status"] == plain.document()["status"] == "answered"
    assert quoting_gateway.calls() == plain_gateway.calls() != []
    assert quoting.summary is not None and quoting.summary.outcome == "succeeded"
    assert opener is None or (opener.entered, opener.authority.authorized) == (0, [])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "variant", ["question-interpolated-route", "question-bound-intent", "question-dynamic-intent"]
)
async def test_a_question_call_the_text_never_spells_is_refused_before_anything_runs(
    variant: str,
) -> None:
    gateway, opener = router_gateway(), _Opener(_stored())

    run = await _execute(gateway, _VARIANTS[variant], opener)

    assert isinstance(run.error, ResolutionError)
    assert (run.error.code, run.error.permanent) == ("endpoint_not_found", True)
    assert run.frames == [] and gateway.calls() == []
    assert run.summary is not None and run.summary.error_code == "endpoint_not_found"
    assert (opener.entered, opener.authority.reads) == (0, [])


_CLAIM = transport(reference(fixed_definition()))
_CLAIM_WITH_D = transport({**reference(fixed_definition()), "definition": fixed_definition()})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "claim",
    [
        pytest.param(_CLAIM[:-1] + ',"router":"router_1"}', id="duplicate-key"),
        pytest.param("{" + " " * MAX_SPEC_BYTES + _CLAIM_WITH_D[1:], id="oversize-with-definition"),
    ],
)
async def test_a_broken_claimed_reference_beside_a_prepared_question_reads_nothing(
    claim: str,
) -> None:
    gateway, opener = router_gateway(), _Opener(_stored())

    run = await _execute(gateway, _prepared(_body(claim)), opener)

    # INVARIANT: refused at the scan, before the authority, a read or any node.
    assert isinstance(run.error, ResolutionError)
    assert (run.error.code, run.error.permanent) == (DEFINITION_INVALID, True)
    assert run.frames == [] and gateway.calls() == []
    assert run.summary is not None and run.summary.error_code == DEFINITION_INVALID
    assert (opener.entered, opener.authority.authorized, opener.authority.reads) == (0, [], [])

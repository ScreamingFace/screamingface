"""Which terminal errors keep a failed Router's record on a Case: only the JOIN's own (C11, C13).

FEATURE: Router Recipe extension, C11 stored-result evidence on the Benchmark path.
INVARIANT: a failed Case takes a Router's operations only when the Candidate's terminal error is
the very error that Router's JOIN raised. An `;optional` Router that failed and was absorbed, then
a later call that ends the Candidate, with the Router's code or another, leaves today's v1 Case.
INVARIANT (O2): the terminal error wins; evidence that cannot be attributed is dropped, so the
Case is stored exactly as it is with no carrier.
INVARIANT (O7): a Router that failed with provider_refusal raises no model outcome; its Case keeps
today's candidate_contract_error and gains the Router's record, as every other JOIN failure does.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Any

import pytest
from router_block_support import world
from router_subset_support import expected_gb_gd, fixture, gateway
from router_vote_support import gb_gateway
from routing_support import CHAT_PATH, MODELS, PUBLIC, chat_answer
from test_router_failed_case_evidence import _benchmark_candidate, _owners, _stored

from screamingface_engine.benchmarks import invocation
from screamingface_engine.benchmarks.contract import CANDIDATE_RESULT_SCHEMA_V2, OperationOutput
from screamingface_engine.benchmarks.failed_router_operations import FailedRouterOperations
from url4.core.errors import ResolutionError
from url4.peer.server import Request, Url4Node

_GB = _benchmark_candidate(fixture("router_subset_gb_numeric_two"))
_GD = _benchmark_candidate(fixture("router_subset_gd_default"))
_TAIL = "!'')!'$router_1'"
_LATER = "/evidence/later"
_ROUTER_OPS = {"op_router_1", "op_selector_1"}
# Today's ending of a refusal that carries no model outcome (O7 keeps it).
_CONTRACT = (
    "candidate",
    "candidate_contract_error",
    "provider refusal carried no terminal outcome",
)

type World = Callable[[], AbstractAsyncContextManager[Url4Node]]


def _absorbed(block: str, later: str) -> str:
    """``block`` with its Router `;optional`, then a call to ``later`` that ends the Candidate."""
    assert block.endswith(_TAIL) and block.count(_TAIL) == 1
    return block.removesuffix(_TAIL) + f"!'';optional, later:0.0:{later}('$router_1')!'')!'$later'"


def _gd_failed() -> Any:
    """GD-default-failed's upstream: the default model, and any later call to it, answers 403."""
    injection = expected_gb_gd("GD-default-failed")["injection"]
    return gateway(injection["selector_reply"], {}, injection["default"])


def _refusing(model: str) -> Any:
    """GD-default-failed's upstream, except that ``model`` refuses as a provider does."""
    refused = {
        "message": {"role": "assistant", "content": None, "refusal": "safety policy"},
        "finish_reason": "content_filter",
    }
    upstream = _gd_failed()
    upstream.script[(CHAT_PATH, model)] = lambda _r: {**chat_answer(model), "choices": [refused]}
    return upstream


@asynccontextmanager
async def _with_later(upstream: Any, code: str) -> AsyncIterator[Url4Node]:
    async with world(upstream) as node:

        @node.endpoint(_LATER)
        def later(_request: Request) -> str:
            raise ResolutionError("the later call failed", code=code, permanent=True)

        yield node


def _payload(
    make: World, expression: str, carrier: FailedRouterOperations | None, attempts: int = 1
) -> dict[str, Any]:
    text = asyncio.run(_stored(make(), expression, attempts=attempts, carrier=carrier))
    return json.loads(text)


def _carried_and_today(
    make: World, expression: str, attempts: int = 1
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The stored payload with the run's carrier, and with none bound (today's result)."""
    return (
        _payload(make, expression, {}, attempts),
        _payload(make, expression, None, attempts),
    )


@pytest.mark.parametrize("attempts", [1, 2])
def test_a_later_call_failing_with_the_routers_code_keeps_no_router_record(attempts: int) -> None:
    # The counterexample: an `;optional` Router fails at its default with 403 and is absorbed; a
    # later call to the same model fails with 403 too and ends the Candidate. Equal codes, but the
    # terminal error is the later call's, not the one the Router's JOIN raised.
    carried, today = _carried_and_today(
        lambda: world(_gd_failed()), _absorbed(_GD, f"/{PUBLIC}"), attempts
    )

    assert carried == today
    assert carried["schema"] != CANDIDATE_RESULT_SCHEMA_V2
    for owner in _owners(carried["cases"][0], attempts):
        assert owner.get("operations") is None
        [failure] = owner["failures"]
        assert (failure["stage"], failure["code"]) == ("candidate", "aigateway_http_403")
        # WHY the message: the later call's own, not "the Router router_1 failed at default".
        assert failure["message"] == "aigateway request failed with status 403"


@pytest.mark.parametrize("code", ["quorum_not_met", "fail_closed"])
def test_a_later_error_after_an_absorbed_router_failure_keeps_no_router_record(code: str) -> None:
    # The GB floor fails with quorum_not_met and is absorbed; a later endpoint ends the Candidate
    # with that same code or another one. Neither is the error the Router's JOIN raised.
    carried, today = _carried_and_today(
        lambda: _with_later(gb_gateway("GB-floor"), code), _absorbed(_GB, _LATER)
    )

    assert carried == today
    [case] = carried["cases"]
    assert case.get("operations") is None
    assert [(f["stage"], f["code"], f["message"]) for f in case["failures"]] == [
        ("candidate", code, "the later call failed")
    ]


def test_an_attribution_error_leaves_the_terminal_error_and_no_evidence(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # O2: the Router's own error still ends the Case; the evidence that broke is dropped, logged
    # by its type alone (an attribution error can quote model text).
    def make() -> AbstractAsyncContextManager[Url4Node]:
        return world(gb_gateway("GB-floor"))

    today = _payload(make, _GB, None)

    def broken(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("attribution broke on 'model text'")

    monkeypatch.setattr(invocation, "attribute_operation_outputs", broken)
    with caplog.at_level(logging.WARNING, logger=invocation.__name__):
        carried = _payload(make, _GB, {})

    assert carried == today
    [case] = carried["cases"]
    assert [(f["stage"], f["code"]) for f in case["failures"]] == [("candidate", "quorum_not_met")]
    dropped = [r.getMessage() for r in caplog.records if r.name == invocation.__name__]
    assert dropped == ["failed Router evidence dropped: RuntimeError"]


@pytest.mark.parametrize("attempts", [1, 2])
@pytest.mark.parametrize(
    ("refuser", "phase", "refused_op"),
    [
        # WHY op_model_4: a refusal is a reply, so the default call it paid for is attributed.
        pytest.param(PUBLIC, "default", "op_model_4", id="default-refuses"),
        pytest.param(MODELS["general"], "classify", "op_selector_1", id="selector-refuses"),
    ],
)
def test_a_router_that_refused_keeps_its_record_and_todays_failure(
    refuser: str, phase: str, refused_op: str, attempts: int
) -> None:
    # The refusal exit: JOIN raises provider_refusal with no model outcome, so the Candidate
    # ends as today's candidate_contract_error; the Router's own error still notes its record.
    carried, today = _carried_and_today(lambda: world(_refusing(refuser)), _GD, attempts)

    assert (carried["schema"], today["schema"] == CANDIDATE_RESULT_SCHEMA_V2) == (
        CANDIDATE_RESULT_SCHEMA_V2,
        False,
    )
    pairs = zip(_owners(carried["cases"][0], attempts), _owners(today["cases"][0], attempts))
    for owner, before in pairs:
        assert before.get("operations") is None
        assert {**owner, "operations": None} == {**before, "operations": None}
        assert [(f["stage"], f["code"], f["message"]) for f in owner["failures"]] == [_CONTRACT]
        operations = {
            op.operation_id: op
            for op in (OperationOutput.model_validate(item) for item in owner["operations"])
        }
        assert operations.keys() == _ROUTER_OPS | {refused_op}
        refused = operations[refused_op]
        assert (refused.output, refused.finish_reason) == ("", "content_filter")
        record = operations["op_router_1"].router
        assert record is not None and record.failure is not None
        assert (record.status, record.failure.phase, record.failure.code) == (
            "failed",
            phase,
            "provider_refusal",
        )

"""A Router's LlmSelector route is checked before the run but is not one of the Candidate's models.

FEATURE: sf.Router, root ``select="one"`` slice (Unit 6, decision 2A). The classifier call is bound,
so it stays out of ``Candidate.models`` (the answer models a seed is stamped onto), while its
parameter assignment keeps it in the details and access preflight, which runs before any run.
STORY: as a benchmark author, a Router whose classifier route the Engine cannot describe fails
before anything is spent, with an error that points at the deployment and not at my route.
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any, NoReturn

import httpx
import pytest
from _model_parameter_fixtures import DETAILS, SUMMARY
from _run_transport import ScriptedRun
from url4 import RelExpr, expr, render, src, text

import screamingface as sf
from screamingface._evaluation.candidate import compile_candidate

SELECTOR = "provider/selector"
_BENCHMARK = {
    "schema": "screamingface.benchmark.v1",
    "id": "fixture",
    "title": "Fixture",
    "description": "Fixture Benchmark.",
    "revision": "fixture-revision",
    "case_count": 1,
    "url4": render(
        expr(
            src(
                RelExpr(path="/candidate", context="question", intent=text("$candidate")),
                name="answer",
                weight=0.0,
            ),
            intent=text("$answer"),
        )
    ),
}
# WHY (C12): a Router evaluation reads the Engine capabilities before this preflight; the fake
# Engine advertises the Router ID, so each test still reaches the preflight it is about.
_CAPABILITIES = {
    "object": "engine_capabilities",
    "contract": "engine-capabilities-v1",
    "capabilities": ["router-v1"],
}


class _Transport(ScriptedRun):
    called = False

    def run(self, candidate: object, on_event: object) -> NoReturn:
        self.called = True
        raise RuntimeError("execution reached")


def _details(model: str) -> dict[str, object]:
    value = copy.deepcopy(DETAILS)
    provider, upstream = model.split("/", 1)
    value["model"] = {"id": model, "gateway_provider": provider, "upstream_id": upstream}
    return value


def _summary(model: str) -> dict[str, object]:
    return {
        **SUMMARY,
        "id": model,
        "owned_by": model.split("/", 1)[0],
        "parameter_contract_url": f"/v1/model-parameters?model={model}",
    }


def _engine(
    fetched: list[str], listed: tuple[str, ...], missing: str | None = None
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        response = httpx.Response(404)
        if request.url.path == "/v1/benchmarks/fixture":
            response = httpx.Response(200, json=_BENCHMARK)
        elif request.url.path == "/v1/capabilities":
            response = httpx.Response(200, json=_CAPABILITIES)
        elif request.url.path == "/v1/models":
            response = httpx.Response(
                200, json={"object": "list", "data": [_summary(m) for m in listed]}
            )
        elif request.url.path == "/v1/model-parameters":
            model = request.url.params["model"]
            fetched.append(model)
            # A bare 404, as a proxy without the route answers: no JSON detail at all.
            if model != missing:
                response = httpx.Response(200, json=_details(model))
        return response

    return httpx.MockTransport(handler)


def _router(selector_route: str = SELECTOR) -> Any:
    return sf.Router(
        classifier=sf.LLMClassifier(selector_route, labels=["general", "code"]),
        policy=sf.RoutingPolicy(match="exact"),
        select="one",
        candidates={"general": {"model": "provider/general"}, "code": {"model": "provider/code"}},
    )


def _evaluate(router: Any, engine: httpx.MockTransport, transport: _Transport) -> Callable[[], Any]:
    client = sf.Client(
        engine_url="https://engine.example", http_transport=engine, run_transport=transport
    )

    def evaluate() -> Any:
        with client:
            return client.evaluate(router, benchmark="fixture")

    return evaluate


def test_a_classifier_only_route_is_preflighted_but_not_a_candidate_model() -> None:
    router = _router()
    fetched: list[str] = []
    transport = _Transport()
    listed = ("provider/general", "provider/code", SELECTOR)

    with pytest.raises(RuntimeError, match="execution reached"):
        _evaluate(router, _engine(fetched, listed), transport)()

    assert compile_candidate(router).models == ("provider/general", "provider/code")
    assert sorted(fetched) == sorted(listed)
    assert transport.called is True


def test_a_candidate_sharing_the_classifier_route_stays_a_candidate_model() -> None:
    router = _router("provider/general")
    fetched: list[str] = []
    transport = _Transport()

    with pytest.raises(RuntimeError, match="execution reached"):
        _evaluate(router, _engine(fetched, ("provider/general", "provider/code")), transport)()

    assert compile_candidate(router).models == ("provider/general", "provider/code")
    assert sorted(fetched) == ["provider/code", "provider/general"]


def test_a_bare_404_for_the_classifier_details_is_a_redacted_contract_error_before_the_run() -> (
    None
):
    fetched: list[str] = []
    transport = _Transport()
    listed = ("provider/general", "provider/code", SELECTOR)

    with pytest.raises(sf.PlanningError) as caught:
        _evaluate(_router(), _engine(fetched, listed, missing=SELECTOR), transport)()

    assert caught.value.code == "engine_contract_error"
    assert SELECTOR not in str(caught.value)
    assert SELECTOR in fetched
    assert transport.called is False

"""Shared values of the Router capability gate tests (C12): a logging Engine and run port.

FEATURE: the capability gate for the first authored sf.Router (root ``select="one"``, Unit 6).
The Engine fake logs every request and answers ``GET /v1/capabilities`` from a script; the run
port logs where the real one would mint, ``POST /runs`` and open the root GET, then stops there.
"""

from __future__ import annotations

import copy
from typing import Any

import httpx
from _model_parameter_fixtures import DETAILS, SUMMARY
from _router_fixtures import protocol
from _run_transport import AsyncPlaying, ScriptedRun
from url4 import RelExpr, expr, render, src, text

import screamingface as sf
from screamingface._evaluation.candidate import compile_candidate
from screamingface._evaluation.model import Candidate, _Evaluation

ENGINE_URL = "http://engine.test"
CAPABILITIES = "GET /v1/capabilities"
BENCHMARK = "GET /v1/benchmarks/fixture"
MODELS = "GET /v1/models"
ROUTER_ID = "router-v1"
FROZEN_ID = "classify-frozen-copy-v1"
SELECTOR = "provider/selector"
ROUTES = ("provider/general", "provider/code", SELECTOR)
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


class Reached(Exception):  # noqa: N818 - a marker, not an error the SDK raises
    """The submission reached the run port, where the real one mints and registers."""


def document(*ids: str) -> httpx.Response:
    """A valid capability document advertising ``ids``, listed once each in lexical order."""

    body = {"object": "engine_capabilities", "contract": "engine-capabilities-v1"}
    return httpx.Response(200, json={**body, "capabilities": sorted(set(ids))})


def router() -> sf.Router:
    return sf.Router(
        classifier=sf.LLMClassifier(SELECTOR, labels=["general", "code"]),
        policy=sf.RoutingPolicy(match="exact"),
        select="one",
        candidates={"general": {"model": "provider/general"}, "code": {"model": "provider/code"}},
        name="triage",
    )


def model() -> sf.Model:
    return sf.Model("provider/general", name="plain")


def gate() -> sf.Gate:
    choice = sf.LLMClassifier(SELECTOR, labels=["general", "code"])
    return sf.Gate(
        when=sf.label(choice) == "code",
        then="provider/code",
        otherwise="provider/general",
    )


def linked(recipe: sf.Recipe) -> str:
    """The Recipe's compiled Candidate linked into an evaluation url4, as a report keeps it."""

    return protocol(compile_candidate(recipe).url4)


def _summary(route: str) -> dict[str, object]:
    return {
        **SUMMARY,
        "id": route,
        "owned_by": route.split("/", 1)[0],
        "parameter_contract_url": f"/v1/model-parameters?model={route}",
    }


def _details(route: str) -> dict[str, object]:
    value = copy.deepcopy(DETAILS)
    provider, upstream = route.split("/", 1)
    value["model"] = {"id": route, "gateway_provider": provider, "upstream_id": upstream}
    return value


_SERVED: dict[str, object] = {
    "/v1/benchmarks/fixture": _BENCHMARK,
    "/v1/models": {"object": "list", "data": [_summary(route) for route in ROUTES]},
}


class Engine:
    """The Engine routes an evaluation reads, with one scripted capability answer per read.

    An answer that is an exception is raised, as a transport failure is.
    """

    def __init__(self, *answers: httpx.Response | Exception) -> None:
        self.log: list[str] = []
        self._answers = list(answers)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.log.append(f"{request.method} {path}")
        if path == "/v1/capabilities":
            answer = self._answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer
        if path == "/v1/model-parameters":
            return httpx.Response(200, json=_details(request.url.params["model"]))
        body = _SERVED.get(path)
        return httpx.Response(404) if body is None else httpx.Response(200, json=body)


class Port(ScriptedRun):
    """The run port: it logs the registration into the Engine's log and stops the submission."""

    def __init__(self, log: list[str]) -> None:
        super().__init__()
        self.log = log

    def register_run(
        self,
        evaluation: _Evaluation | None,
        candidates: tuple[Candidate, ...],
        *,
        detach: bool = False,
        deadline_s: int | None = None,
        source_auth: str | None = None,
    ) -> str:
        self.log.append("register detached" if detach else "register")
        raise Reached


def client(engine: Engine, **options: Any) -> sf.Client:
    return sf.Client(
        engine_url=ENGINE_URL,
        http_transport=httpx.MockTransport(engine),
        run_transport=Port(engine.log),
        **options,
    )


def async_client(engine: Engine, **options: Any) -> sf.AsyncClient:
    return sf.AsyncClient(
        engine_url=ENGINE_URL,
        http_transport=httpx.MockTransport(engine),
        run_transport=AsyncPlaying(Port(engine.log)),
        **options,
    )


def signature(error: BaseException) -> tuple[object, ...]:
    """What a caller can read of a refusal: its class, code, status, permanence and details."""

    return (
        type(error),
        getattr(error, "code", None),
        getattr(error, "status", None),
        getattr(error, "permanent", None),
        getattr(error, "details", None),
        str(error),
    )

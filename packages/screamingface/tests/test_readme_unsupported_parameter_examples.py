"""The README examples that meet a parameter one provider refuses (OME-2186).

FEATURE: the SDK's free parameter preflight refuses, before any call, a parameter that a Model's
provider does not accept (OME-1231). The catalogue can mark `temperature` unsupported for one
route while the other routes of the same panel accept it. Two README examples cover that case:
"Candidate policy" shows a DRACO 3-Pass panel with one shared `params` dict, where only the route
that refuses `temperature` gets the dict without it, and "Independent samples of one model" takes
a caller-chosen route that must accept `seed` and `temperature`.

STORY: as a researcher who copies a README example, it passes the free preflight for the routes it
names, and a parameter a provider refuses never reaches the wire.

INVARIANT: an explicit unsupported parameter is still refused before any send, and leaving
`temperature` out changes only that Model's compiled URL4 call, never another Model's. The tests
read the README code itself, so the README and these tests cannot drift apart.

WHY "compiled": a step that reads that Model's answer, the synthesizer here, keeps its compiled
call but gets the answer in its input at run time, so its request can still differ. A different
request is also not a fresh answer: one already cached for it can be served. Nothing here sends.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any, NoReturn

import httpx
import pytest
from _combine_contract import ENGINE_OPERATOR_NAMES, operators_wire
from _model_parameter_fixtures import DETAILS as _DETAILS
from _model_parameter_fixtures import SUMMARY as _SUMMARY
from _run_transport import ScriptedRun
from test_client_run import BENCHMARK as _BENCHMARK
from url4 import RelExpr, Source, build, walk

import screamingface as sf
from screamingface import _default_client
from screamingface._evaluation.candidate import compile_candidate
from screamingface._evaluation.model import Candidate

_README = Path(__file__).resolve().parents[1] / "README.md"
_NEXT_HEADING = re.compile(r"^#{2,3} ", re.MULTILINE)
_CODE = re.compile(r"```python\n(.*?)\n```", re.DOTALL)

_POLICY = "### Candidate policy"
_SAMPLES = "### Independent samples of one model"
_DRACO_NEEDLE = 'benchmark="draco-3pass"'
_SAMPLES_NEEDLE = "sf.samples("
# The README correction: the one Model whose route refuses `temperature` gets these params.
_CORRECTED = "params=NO_TEMPERATURE"
_REVERTED = "params=PARAMS"

_GPT = "openrouter/openai/gpt-5.5"
_DEEPSEEK = "openrouter/deepseek/deepseek-v4-pro"
_KIMI = "openrouter/moonshotai/kimi-k3"
_DRACO_MODELS = (_DEEPSEEK, _GPT, _KIMI)
_SEEDED = "provider/seeded"


def _section(heading: str) -> str:
    text = _README.read_text(encoding="utf-8")
    assert heading in text, f"README.md has no {heading!r} section"
    rest = text[text.index(heading) + len(heading) :]
    end = _NEXT_HEADING.search(rest)
    return rest if end is None else rest[: end.start()]


def _block(heading: str, needle: str) -> str:
    blocks = [code for code in _CODE.findall(_section(heading)) if needle in code]
    assert len(blocks) == 1, f"README {heading!r} has {len(blocks)} python blocks with {needle!r}"
    return blocks[0]


def _reverted_draco_block() -> str:
    """The README DRACO block with its correction undone: every Model gets the shared PARAMS."""
    code = _block(_POLICY, _DRACO_NEEDLE)
    assert code.count(_CORRECTED) == 1, "the DRACO block must correct exactly one Model"
    return code.replace(_CORRECTED, _REVERTED)


def _seed_row() -> dict[str, object]:
    """A `seed` contract row; the shared fixture has none and sits under the append-only glob."""
    return {
        "request_path": "seed",
        "schema": {"type": "integer"},
        "provider": {
            "support": "supported",
            "source": "openrouter:models",
            "stale": False,
            "deprecated": False,
        },
        "gateway": {
            "status": "enabled",
            "projection": "direct",
            "cache_behavior": "keyed",
            "applicable_auth_modes": ["api_key"],
        },
    }


def _contract(model: str, denied: frozenset[str]) -> dict[str, object]:
    """The fixture contract for `model`, with the provider denying each parameter in `denied`."""
    value: dict[str, Any] = copy.deepcopy(_DETAILS)
    provider, upstream = model.split("/", 1)
    value["model"] = {"id": model, "gateway_provider": provider, "upstream_id": upstream}
    value["parameters"]["seed"] = _seed_row()
    for name in denied:
        value["parameters"][name]["provider"]["support"] = "unsupported"
        value["parameters"][name]["provider"]["source"] = "openrouter:models"
    return value


def _summary(model: str) -> dict[str, object]:
    return {
        **_SUMMARY,
        "id": model,
        "owned_by": model.split("/", 1)[0],
        "parameter_contract_url": f"/v1/model-parameters?model={model}",
    }


def _engine(denied: Mapping[str, frozenset[str]], benchmark_id: str) -> httpx.MockTransport:
    """An offline Engine: one Benchmark, the operator catalog and a contract per known Model."""
    resource = {**copy.deepcopy(_BENCHMARK), "id": benchmark_id}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        model = request.url.params.get("model", "")
        body: object = None
        if path == "/v1/operators":
            body = operators_wire(ENGINE_OPERATOR_NAMES)
        elif path == f"/v1/benchmarks/{benchmark_id}":
            body = resource
        elif path == "/v1/models":
            body = {"object": "list", "data": [_summary(name) for name in denied]}
        elif path == "/v1/model-parameters" and model in denied:
            body = _contract(model, denied[model])
        return httpx.Response(404) if body is None else httpx.Response(200, json=body)

    return httpx.MockTransport(handler)


class _Reached(ScriptedRun):
    """Execution starts only after the preflight passed; it stops there, so nothing is sent."""

    def __init__(self) -> None:
        super().__init__()
        self.candidate: Candidate | None = None

    def run(self, candidate: Candidate, on_event: object) -> NoReturn:
        del on_event
        self.candidate = candidate
        raise RuntimeError("execution reached")


class _Forbidden(ScriptedRun):
    called = False

    def run(self, candidate: Candidate, on_event: object) -> NoReturn:
        del candidate, on_event
        self.called = True
        raise AssertionError("the parameter preflight must refuse before any spend")


def _client(
    monkeypatch: pytest.MonkeyPatch,
    denied: Mapping[str, frozenset[str]],
    benchmark_id: str,
    transport: ScriptedRun,
) -> sf.Client:
    """A real Client behind the module-level `sf.evaluate` the README calls."""
    client = sf.Client(
        engine_url="https://engine.example",
        http_transport=_engine(denied, benchmark_id),
        run_transport=transport,
    )
    monkeypatch.setattr(_default_client, "default_client", lambda: client)
    return client


# The DRACO 3-Pass catalogue of these tests: only gpt-5.5's provider refuses `temperature`.
_DRACO_DENIED: dict[str, frozenset[str]] = {
    _DEEPSEEK: frozenset(),
    _GPT: frozenset({"temperature"}),
    _KIMI: frozenset(),
}


def _run_draco(code: str, monkeypatch: pytest.MonkeyPatch, transport: ScriptedRun) -> None:
    namespace: dict[str, Any] = {"sf": sf}
    with _client(monkeypatch, _DRACO_DENIED, "draco-3pass", transport):
        exec(code, namespace)  # the README code is ours, and this is what an author runs


def _assignments(candidate: Candidate) -> dict[str, dict[str, object]]:
    return {item.model: dict(item.params) for item in candidate.parameter_assignments}


def test_the_readme_draco_panel_passes_the_preflight_and_sends_no_temperature_to_gpt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transport = _Reached()

    with pytest.raises(RuntimeError, match="execution reached"):
        _run_draco(_block(_POLICY, _DRACO_NEEDLE), monkeypatch, transport)

    assert transport.candidate is not None
    params = _assignments(transport.candidate)
    assert set(params) == set(_DRACO_MODELS)
    assert "temperature" not in params[_GPT]
    assert params[_DEEPSEEK]["temperature"] == 0.0
    assert params[_KIMI]["temperature"] == 0.0
    assert {name: params[_GPT][name] for name in params[_GPT]} == {
        name: value for name, value in params[_DEEPSEEK].items() if name != "temperature"
    }


def test_the_draco_panel_without_the_correction_is_refused_before_any_send(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transport = _Forbidden()

    with pytest.raises(sf.PlanningError) as caught:
        _run_draco(_reverted_draco_block(), monkeypatch, transport)

    assert caught.value.code == "unsupported_model_parameter"
    assert caught.value.details == {
        "model": _GPT,
        "parameter": "temperature",
        "provider_support": "unsupported",
        "provider_source": "openrouter:models",
    }
    assert transport.called is False


def _calls(code: str) -> dict[str, RelExpr]:
    """Each model call of the compiled README panel, keyed by its route."""
    namespace: dict[str, Any] = {"sf": sf}
    exec(code.split("report = ", 1)[0], namespace)  # the panel only: no evaluation, no Engine
    url4 = compile_candidate(namespace["draco_panel"]).url4
    calls: dict[str, RelExpr] = {}
    for node in walk(build(url4)):
        if isinstance(node, Source) and isinstance(node.value, RelExpr):
            calls[node.value.path.lstrip("/")] = node.value
    assert set(calls) == set(_DRACO_MODELS)
    return calls


def test_omitting_temperature_changes_only_the_gpt_call_of_the_draco_panel() -> None:
    corrected = _calls(_block(_POLICY, _DRACO_NEEDLE))
    reverted = _calls(_reverted_draco_block())

    # Equal compiled calls: route, context, prompt and encoded params. The synthesizer's context
    # names the GPT answer, so its request at run time still varies with that answer.
    assert corrected[_DEEPSEEK] == reverted[_DEEPSEEK]
    assert corrected[_KIMI] == reverted[_KIMI]
    assert corrected[_GPT] != reverted[_GPT]
    omitted, zero = dict(corrected[_GPT].params), dict(reverted[_GPT].params)
    assert "temperature" not in omitted
    assert zero.pop("temperature") == "0.0"
    assert omitted == zero
    assert (corrected[_GPT].context, corrected[_GPT].intent) == (
        reverted[_GPT].context,
        reverted[_GPT].intent,
    )


def _sampled_vote() -> Any:
    namespace: dict[str, Any] = {"sf": sf}
    exec(_block(_SAMPLES, _SAMPLES_NEEDLE), namespace)  # defines the README's sampled_vote
    return namespace["sampled_vote"]


def test_the_readme_samples_example_names_no_gpt_route() -> None:
    code = _block(_SAMPLES, _SAMPLES_NEEDLE)

    assert _GPT not in code
    assert "temperature=" in code


def test_the_readme_samples_run_on_a_route_that_takes_seed_and_temperature(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transport = _Reached()
    recipe = _sampled_vote()(_SEEDED)

    with (
        _client(monkeypatch, {_SEEDED: frozenset()}, "fixture", transport),
        pytest.raises(RuntimeError, match="execution reached"),
    ):
        sf.evaluate(recipe, benchmark="fixture")

    assert transport.candidate is not None
    sent = [dict(item.params) for item in transport.candidate.parameter_assignments]
    assert len(sent) == 5
    assert [params["seed"] for params in sent] == [0, 1, 2, 3, 4]
    assert {params["temperature"] for params in sent} == {0.7}


@pytest.mark.parametrize("parameter", ["temperature", "seed"])
def test_the_readme_samples_refuse_a_route_that_denies_seed_or_temperature(
    monkeypatch: pytest.MonkeyPatch,
    parameter: str,
) -> None:
    transport = _Forbidden()
    recipe = _sampled_vote()(_GPT)

    with (
        _client(monkeypatch, {_GPT: frozenset({parameter})}, "fixture", transport),
        pytest.raises(sf.PlanningError) as caught,
    ):
        sf.evaluate(recipe, benchmark="fixture")

    assert caught.value.code == "unsupported_model_parameter"
    assert caught.value.details == {
        "model": _GPT,
        "parameter": parameter,
        "provider_support": "unsupported",
        "provider_source": "openrouter:models",
    }
    assert transport.called is False

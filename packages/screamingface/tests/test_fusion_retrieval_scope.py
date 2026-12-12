"""Model parameters remain explicit and retrieval remains Engine-owned."""

from __future__ import annotations

from typing import Any

import pytest
from _combine_flow_fixtures import flow_operators
from _model_parameter_fixtures import details as model_details

import screamingface as sf
from screamingface._engine.model_parameters import _decode_model_details
from screamingface._evaluation.candidate import compile_candidate
from screamingface._evaluation.model import Candidate, _compiled_candidate
from screamingface._evaluation.model_parameters import preflight_async, preflight_sync
from screamingface.discovery import ModelDetails


def test_compiled_fusion_injects_no_model_parameters() -> None:
    compiled = compile_candidate(
        sf.Fanout([sf.Model("provider/left"), sf.Model("provider/right")])
        >> sf.Synthesize("provider/synthesizer")
    )

    assert compiled.url4 is not None
    assert "max_tokens=" not in compiled.url4
    assert "web_search=" not in compiled.url4
    assert "/provider/left($input)" in compiled.url4
    assert "/provider/right($input)" in compiled.url4
    assert "/provider/synthesizer(" in compiled.url4


@pytest.mark.parametrize("reserved", ["web_search", "plugins", "tools", "provider", "q"])
def test_execution_owned_parameters_are_rejected_on_every_candidate_type(reserved: str) -> None:
    with pytest.raises(ValueError, match=rf"{reserved!r} is reserved"):
        sf.Model("provider/model", params={reserved: True})

    with pytest.raises(ValueError, match=rf"{reserved!r} is reserved"):
        _ = sf.Fanout([sf.Model("provider/left"), sf.Model("provider/right")]) >> sf.Synthesize(
            sf.Model(
                "provider/synthesizer",
                params={reserved: True},
            )
        )


def test_model_can_turn_web_search_off() -> None:
    compiled = compile_candidate(
        sf.Model("provider/model", params={"web_search": False, "temperature": 0})
    )

    assert compiled.url4 is not None
    assert "/provider/model?web_search=false&temperature=0" in compiled.url4
    assert sf.Url4(compiled.url4).to_python().count("'web_search': False") == 1


@pytest.mark.parametrize("value", [True, "false", 0])
def test_web_search_accepts_only_false(value: bool | str | int) -> None:
    with pytest.raises(ValueError, match=r"only web_search=False is accepted"):
        sf.Model("provider/model", params={"web_search": value})


def _web_search_off_candidate() -> Candidate:
    compiled = compile_candidate(
        sf.Model("provider/model", params={"web_search": False, "temperature": 0})
    )
    return _compiled_candidate(
        name="search-off",
        kind=compiled.kind,
        models=compiled.models,
        url4=compiled.url4,
        operations=compiled.operations,
        members=compiled.members,
        parameter_assignments=compiled.parameter_assignments,
    )


def _contract_without_web_search(model: str) -> ModelDetails:
    contract: dict[str, Any] = model_details(model)
    assert "web_search" not in contract["parameters"]
    return _decode_model_details(contract, model)


def test_web_search_off_passes_preflight_without_a_web_search_contract_row() -> None:
    preflight_sync([_web_search_off_candidate()], _contract_without_web_search)


@pytest.mark.asyncio
async def test_web_search_off_passes_async_preflight_without_a_web_search_contract_row() -> None:
    async def load(model: str) -> ModelDetails:
        return _contract_without_web_search(model)

    await preflight_async([_web_search_off_candidate()], load)


@pytest.mark.parametrize(
    "reserved",
    [
        "plugins",
        "tools",
        "provider",
        "q",
        "stream",
        "messages",
        "web_search_exclude",
        "web_search_excluded_domains",
        "web_search_policy",
    ],
)
def test_false_opens_no_reserved_parameter_other_than_web_search(reserved: str) -> None:
    # WHY: the opt-out skips the reserved-name check for exactly web_search=False. If that skip
    # lost its name test, every reserved name would be accepted with False and the refusal would
    # move from construction to the Engine at run time.
    with pytest.raises(ValueError, match=rf"{reserved!r} is reserved"):
        sf.Model("provider/model", params={reserved: False})


def _judged_recipe(params: dict[str, bool]) -> sf.Recipe:
    return (
        sf.Fanout([sf.Model("provider/left"), sf.Model("provider/right")])
        >> sf.Judge("provider/judge", rubric="Score each answer.", params=params)
        >> sf.ArgMax("score:judge")
    )


def test_judge_can_turn_web_search_off() -> None:
    # WHY: a Judge is a model call too, so in a chat request it searches by default on a route
    # that can search. Its params go through the same check as sf.Model's.
    compiled = compile_candidate(_judged_recipe({"web_search": False}), operators=flow_operators())

    assert compiled.url4 is not None
    assert compiled.url4.count("/provider/judge?") == 1
    assert compiled.url4.count("web_search=false") == 1


def test_judge_cannot_turn_web_search_on() -> None:
    with pytest.raises(ValueError, match=r"only web_search=False is accepted"):
        _judged_recipe({"web_search": True})


def _merged_recipe(params: dict[str, bool]) -> sf.Recipe:
    return sf.Fanout([sf.Model("provider/left"), sf.Model("provider/right")]) >> sf.Merge(
        {
            "answer": sf.FieldRule.majority(normalize="text"),
            "summary": sf.FieldRule.model(
                "provider/writer", prompt="Write one summary.", params=params
            ),
        }
    )


def test_field_writer_can_turn_web_search_off() -> None:
    # WHY: a field writer is a model call too; see test_judge_can_turn_web_search_off.
    compiled = compile_candidate(_merged_recipe({"web_search": False}), operators=flow_operators())

    assert compiled.url4 is not None
    assert compiled.url4.count("/provider/writer?") == 1
    assert compiled.url4.count("web_search=false") == 1


def test_field_writer_cannot_turn_web_search_on() -> None:
    with pytest.raises(ValueError, match=r"only web_search=False is accepted"):
        _merged_recipe({"web_search": True})

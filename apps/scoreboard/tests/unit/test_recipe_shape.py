"""A stored run is solo or a fusion by the model calls in its own url4 (HubSpot SOTA rule).

FEATURE: one model call is solo; more calls, one model sampled and combined included, is a
fusion. The Client's `_sf_recipe` note and `candidate_kind` label are never read. A run whose
url4 cannot be read is neither.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from url4 import Node, expr, render, src, text

from scoreboard.classification.recipe_shape import recipe_shape

DATA = Path(__file__).parent / "data" / "recipe_shape"


@pytest.mark.parametrize(
    ("fixture", "shape"),
    [
        ("single_model", "solo"),
        ("pipeline_one_call", "solo"),  # labelled `pipeline`, one model call plus operators
        ("fusion_two_models", "fusion"),  # labelled `pipeline`: Shuai Wu's gdpval-text duo
        ("fusion_one_model_sampled", "fusion"),  # Akshat Gupta's argon x3 with a selector
        ("gate_branches", "fusion"),  # model calls inside the branch bodies
        ("self_corrective", "fusion"),  # model calls inside an operator's instruction
        ("corrective_loop", "fusion"),
    ],
)
def test_real_runs_as_the_current_client_writes_them(fixture: str, shape: str) -> None:
    # WHY removesuffix: the repo ends every text file with a newline; the stored url4 has none.
    stored = (DATA / f"{fixture}.url4").read_text().removesuffix("\n")
    assert recipe_shape(stored) == shape


def _stored(*sources: Node, note: str = "model") -> str:
    recipe = json.dumps({"schema": "screamingface.recipe.v1", "recipe": {"kind": note}})
    candidate = render(
        expr(*sources, src(text(recipe), name="_sf_recipe", weight=0.0), intent=text("$model_1"))
    )
    return render(
        expr(
            src(text(candidate), name="candidate", weight=0.0),
            src("/benchmarks/mmlu/aggregate", name="result"),
            intent=text(""),
        )
    )


def _call(route: str, name: str) -> Node:
    return src(f"{route}($input)!'Answer.'", name=name)


def test_the_recipe_note_is_never_counted_or_trusted() -> None:
    one_call = _stored(_call("/openrouter/acme/m1", "model_1"), note="fusion")

    assert recipe_shape(one_call) == "solo"


def test_operator_and_grading_calls_are_not_model_calls() -> None:
    run = _stored(
        _call("/openrouter/acme/m1", "model_1"),
        _call("/ensemble/combine/v1", "synthesis_1"),
        _call("/benchmarks/mmlu/check", "check_1"),
    )

    assert recipe_shape(run) == "solo"


def test_a_prompt_that_reads_like_prose_is_not_opened_as_a_program() -> None:
    prompt = "Answer the request (carefully), then check it: a, b and c."
    run = _stored(src(f"/openrouter/acme/m1($input)!'{prompt}'", name="model_1"))

    assert recipe_shape(run) == "solo"


@pytest.mark.parametrize(
    "stored",
    [
        None,
        "",
        "url4://x",
        "(((",
        "(result=/benchmarks/mmlu/aggregate)!''",  # no candidate
        _stored(_call("/ensemble/combine/v1", "synthesis_1")),  # no model call at all
    ],
)
def test_an_unreadable_run_is_neither(stored: str | None) -> None:
    assert recipe_shape(stored) is None

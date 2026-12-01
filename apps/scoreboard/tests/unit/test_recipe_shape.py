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


def _bare(route: str, name: str) -> Node:
    """A model call written as a bare URL, `route?q=$input`: url4 reads it as a RelUrl."""
    return src(f"{route}?q=$input", name=name)


@pytest.mark.parametrize(
    ("sources", "shape"),
    [
        ((("bare", "/openrouter/acme/m1"),), "solo"),
        ((("bare", "/openrouter/acme/m1"), ("bare", "/openrouter/other/m2")), "fusion"),
        ((("bare", "/openrouter/acme/m1"), ("call", "/openrouter/other/m2")), "fusion"),
        (
            (
                ("bare", "/openrouter/acme/m1"),
                ("bare", "/openrouter/other/m2"),
                ("call", "/ensemble/vote/v1"),
            ),
            "fusion",
        ),
    ],
)
def test_a_model_call_written_as_a_bare_url_counts(
    sources: tuple[tuple[str, str], ...], shape: str
) -> None:
    # Opus review of #2074: a bare-URL member counted as zero calls, so a fusion read as solo
    # and a solo as unreadable.
    nodes = [
        (_bare if form == "bare" else _call)(route, f"model_{i}")
        for i, (form, route) in enumerate(sources, start=1)
    ]

    assert recipe_shape(_stored(*nodes)) == shape


def test_a_route_that_cannot_be_placed_makes_the_run_unreadable() -> None:
    # An absolute URL could be a model or not; the count fails closed.
    run = _stored(
        _call("/openrouter/acme/m1", "model_1"),
        src("https://example.org/v1/chat?q=$input", name="model_2"),
    )

    assert recipe_shape(run) is None


@pytest.mark.parametrize("prompt", ["/no_think", "/think", "/no_think Answer briefly."])
def test_a_path_shaped_prompt_is_not_a_model_call(prompt: str) -> None:
    # Second Opus review of #2074: Qwen's `/no_think` switch parsed as a bare route and read a
    # solo run as a fusion.
    run = _stored(src(f"/openrouter/qwen/qwen3?q=($input)!'{prompt}'", name="model_1"))

    assert recipe_shape(run) == "solo"

"""A stored run is solo or a fusion by the model calls in its own url4 (HubSpot SOTA rule).

FEATURE: one model call is solo; more calls, one model sampled and combined included, is a
fusion. The Client's `_sf_recipe` note and `candidate_kind` label are never read. A run whose
url4 cannot be read is neither.
"""

from __future__ import annotations

import json
import logging
from dataclasses import replace
from pathlib import Path

import pytest
from url4 import Expression, Node, RelExpr, Text, build, expr, render, src, text

from scoreboard.classification import recipe_shape as recipe_shape_module
from scoreboard.classification.recipe_shape import MAX_DEPTH, recipe_shape

DATA = Path(__file__).parent / "data" / "recipe_shape"


@pytest.mark.parametrize(
    ("fixture", "shape"),
    [
        ("single_model", "solo"),
        ("pipeline_one_call", "solo"),  # labelled `pipeline`, one model call plus operators
        ("fusion_two_models", "fusion"),  # labelled `pipeline`: a two-model gdpval-text duo
        ("fusion_one_model_sampled", "fusion"),  # one model sampled 3 times, plus a selector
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


def test_a_prompt_that_is_a_program_is_never_opened() -> None:
    # A model call's prompt is data the model reads, even when it is written like a url4 call.
    prompt = "(other:0.0:/openrouter/other/m2($input)!\\'Draft.\\')!\\'$other\\'"
    run = _stored(src(f"/openrouter/acme/m1($input)!'{prompt}'", name="model_1"))

    assert recipe_shape(run) == "solo"


def test_the_recipe_note_is_never_opened_even_when_it_is_a_program() -> None:
    note = "(m:0.0:/openrouter/other/m2($input)!\\'Draft.\\')!\\'$m\\'"
    run = render(
        expr(
            src(
                text(
                    render(
                        expr(
                            _call("/openrouter/acme/m1", "model_1"),
                            src(text(note), name="_sf_recipe", weight=0.0),
                            intent=text("$model_1"),
                        )
                    )
                ),
                name="candidate",
                weight=0.0,
            ),
            intent=text(""),
        )
    )

    assert recipe_shape(run) == "solo"


@pytest.mark.parametrize("value", ["/no_think", "/openrouter/other/m2?q=hello", "$input"])
def test_a_data_value_or_operator_instruction_that_is_one_token_is_not_a_call(value: str) -> None:
    # Third review of #2074: a quoted value that is one path parsed as a bare route.
    as_data = _stored(_call("/openrouter/acme/m1", "model_1"), src(text(value), name="sys"))
    as_instruction = _stored(
        _call("/openrouter/acme/m1", "model_1"),
        src(f"/ensemble/combine/v1($model_1)!'{value}'", name="combine_1"),
    )

    assert (recipe_shape(as_data), recipe_shape(as_instruction)) == ("solo", "solo")


def test_a_call_inside_another_calls_input_counts() -> None:
    # Third review of #2074: url4 runs a call written inside another call's parentheses first.
    run = _stored(
        src("/openrouter/acme/m1(/openrouter/other/m2($input)!'Draft.')!'Refine.'", name="m")
    )

    assert recipe_shape(run) == "fusion"


def test_a_sub_program_in_an_operator_instruction_counts() -> None:
    member = "(model_2:0.0:/openrouter/other/m2($input)!\\'Draft.\\')!\\'$model_2\\'"
    run = _stored(
        _call("/openrouter/acme/m1", "model_1"),
        src(f"/ensemble/corrective/v1/member($input)!'{member}'", name="member_1"),
    )

    assert recipe_shape(run) == "fusion"


def test_a_url4_that_names_its_candidate_twice_is_unreadable() -> None:
    once = _stored(_call("/openrouter/acme/m1", "model_1"))
    root = build(once)
    assert isinstance(root, Expression)
    twice = render(replace(root, sources=(*root.sources, root.sources[0])))

    assert (recipe_shape(once), recipe_shape(twice)) == ("solo", None)


def _member(program: str) -> RelExpr:
    """An operator call whose instruction is `program`, as a corrective loop writes it."""
    return RelExpr(
        path="/ensemble/corrective/v1/member", context="$input", intent=Text(program), params=()
    )


def test_nesting_past_the_bound_is_unreadable() -> None:
    def nested(levels: int) -> Node:
        program = render(expr(_call("/openrouter/acme/m1", "m"), intent=text("$m")))
        for _ in range(levels):
            program = render(expr(src(_member(program), name="op"), intent=text("$op")))
        return src(_member(program), name="x")

    within = _stored(_call("/openrouter/acme/m1", "model_1"), nested(1))
    past = _stored(_call("/openrouter/acme/m1", "model_1"), nested(MAX_DEPTH + 1))

    assert (recipe_shape(within), recipe_shape(past)) == ("fusion", None)


def test_an_unexpected_parser_failure_reads_as_unreadable_and_is_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def broken(_value: str) -> object:
        raise TypeError("boom")

    monkeypatch.setattr(recipe_shape_module, "build", broken)

    with caplog.at_level(logging.WARNING, logger="scoreboard.recipe_shape"):
        shape = recipe_shape(_stored(_call("/openrouter/acme/m1", "model_1")))

    assert shape is None
    assert [r.getMessage() for r in caplog.records] == [
        "recipe shape: url4 parser raised TypeError"
    ]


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


def test_an_iteration_over_anything_but_an_operator_is_unreadable() -> None:
    # Fourth review of #2074: a body runs once per row, so three rows of one model read as solo.
    def run(collection: str) -> str:
        candidate = f"(s:0.0:{collection}*(/openrouter/acme/m1($input)!'p')!'$s')!'$s'"
        return render(expr(src(text(candidate), name="candidate", weight=0.0), intent=text("")))

    over_rows = run("{a: '1', b: '2', c: '3'}")
    over_gate = render(
        expr(
            src(
                text(
                    "(gate:0.0:/ensemble/branch/v1/open($input)!'then', "
                    "s:0.0:$gate*(/openrouter/acme/m1($input)!'p')!'$s')!'$s'"
                ),
                name="candidate",
                weight=0.0,
            ),
            intent=text(""),
        )
    )

    assert (recipe_shape(over_rows), recipe_shape(over_gate)) == (None, "solo")


def _candidate_run(candidate: str) -> str:
    return render(expr(src(text(candidate), name="candidate", weight=0.0), intent=text("")))


@pytest.mark.parametrize(
    "candidate",
    [
        # The Client's own `?q=(...)` call form, nested in another call's input.
        "(m:0.0:/openrouter/a/x?max_tokens=9&q=(/openrouter/b/y?q=($input)!'d')!'r')!'$m'",
        # Two calls in one input, both run before the outer call.
        "(m:0.0:/openrouter/a/x(/openrouter/b/y($input)!'d', "
        "/openrouter/c/z($input)!'e')!'r')!'$m'",
        # A bare route in an input is a call too.
        "(m:0.0:/openrouter/a/x(/openrouter/b/y?q=hello)!'r')!'$m'",
    ],
)
def test_every_call_in_another_calls_input_counts(candidate: str) -> None:
    # #2074 review, 2026-12-02: nested calls were read with the prompt rule and counted as one.
    assert recipe_shape(_candidate_run(candidate)) == "fusion"


@pytest.mark.parametrize(
    "file_source",
    [
        "f:0.0:/blob/sha256/" + "a" * 64,
        "f:0.0:url4://node/blob/sha256/" + "a" * 64,
    ],
)
def test_a_file_reference_is_not_a_model_call(file_source: str) -> None:
    # #2074 review, 2026-12-02: url4 fetches `/blob/sha256/<hex>` as a file; one model plus a
    # file read as two calls, and the url4:// form as unreadable.
    candidate = f"(m:0.0:/openrouter/a/x($input $f)!'r', {file_source})!'$m'"

    assert recipe_shape(_candidate_run(candidate)) == "solo"


def test_a_url_the_counter_cannot_split_is_unreadable_not_a_crash() -> None:
    # #2074 review, 2026-12-02: `urlsplit` raised "Invalid IPv6 URL" outside the parser's guard.
    run = _stored(_call("/openrouter/acme/m1", "model_1"), src("https://[abc/x", name="m2"))

    assert recipe_shape(run) is None

"""Composition and setup fingerprints, read from the run's executed url4 program.

FEATURE: E30 (OME-2195) — the model registry. Spec §3.2 (what counts) and §3.3 (how it is read).
STORY: as a researcher who reruns "GPT and Claude answer, Gemini picks" with a new prompt or with
the members listed the other way round, my run joins the same model; swapping Gemini for Opus
makes a new model.

The programs below are written in the shape the Client emits (bindings `model_N`, `member_N`,
`panel_N`, `synthesis_N`), checked against prod url4s on 2026-12-23. They hold no researcher text.
"""

import pytest

from scoreboard.classification.recipe_shape import MAX_DEPTH, recipe_shape
from scoreboard.registry.composition import CompositionWalk
from scoreboard.registry.fingerprint import FINGERPRINT_VERSION, Fingerprints, fingerprints
from scoreboard.registry.walk import Scope, Unreadable, digest

GPT = "openrouter/openai/gpt-6"
CLAUDE = "openrouter/anthropic/claude-opus-5.5"
GEMINI = "openrouter/google/gemini-4"
OPUS = "openrouter/anthropic/claude-opus-5"
PROMPT = "Answer the request."
PICK = "Pick the best answer."


def stored(program: str) -> str:
    """`program` as a stored run carries it: the quoted `candidate` source next to the grading."""
    # WHY backslashes first: a quote inside an inner program is already `\'`, so one more
    # quoting level must read `\\\'`, as stored runs on prod do.
    quoted = program.replace("\\", "\\\\").replace("'", "\\'")
    return (
        f"(candidate:0.0:'{quoted}', result:0.0:/benchmarks/x/aggregate($candidate)!'aggregate')!''"
    )


def call(route: str, prompt: str = PROMPT, query: str = "", reads: str = "$input") -> str:
    """One model call. `query` holds parameters such as `reasoning_effort=high&`."""
    return f"/{route}?{query}q=({reads})!'{prompt}'"


def solo(route: str = GPT, prompt: str = PROMPT, query: str = "", name: str = "model_1") -> str:
    return f"({name}:0.0:{call(route, prompt, query)})!'${name}'"


def member(
    index: int, route: str, prompt: str = PROMPT, names: tuple[str, str] | None = None
) -> str:
    outer, inner = names or (f"member_{index}", f"model_{index}")
    return f"{outer}:1.0:({inner}:0.0:{call(route, prompt)})!'${inner}';optional"


def panel(
    routes: tuple[str, ...] = (GPT, CLAUDE),
    judge: str = GEMINI,
    prompt: str = PROMPT,
    judge_prompt: str = PICK,
    names: tuple[tuple[str, str], ...] | None = None,
    panel_name: str = "panel_1",
    judge_name: str = "synthesis_1",
) -> str:
    members = ", ".join(
        member(index, route, prompt, names[index - 1] if names else None)
        for index, route in enumerate(routes, start=1)
    )
    reads = f"{{input: '$input', outputs: '${panel_name}'}}"
    return (
        f"({panel_name}:0.0:({members})!'';quorum=2, "
        f"{judge_name}:0.0:{call(judge, judge_prompt, reads=reads)})!'${judge_name}'"
    )


def combine(reducer: str, routes: tuple[str, ...] = (GPT, CLAUDE)) -> str:
    members = ", ".join(member(index, route) for index, route in enumerate(routes, start=1))
    instruction = f'{{"reducer":"{reducer}","members":["member_1","member_2"]}}'
    return (
        f"(panel_1:0.0:({members})!'';quorum=2, synthesis_1:0.0:/ensemble/combine/v1"
        f"?binding=synthesis_1&phase=decide&q=({{input: '$input', panel: '$panel_1'}})"
        f"!'{instruction}')!'$synthesis_1'"
    )


def pipeline(first: str, second: str) -> str:
    reads = "{input: '$input', draft: '$stage_1'}"
    return (
        f"(stage_1:0.0:{call(first, 'Draft.')}, "
        f"stage_2:0.0:{call(second, 'Review.', reads=reads)})!'$stage_2'"
    )


def read(program: str) -> Fingerprints:
    found = fingerprints(stored(program))
    assert found is not None
    return found


def same_model(first: str, second: str) -> bool:
    return read(first).composition == read(second).composition


def same_setup(first: str, second: str) -> bool:
    return read(first).setup == read(second).setup


# --- what a run is ------------------------------------------------------------------------------


def test_a_single_call_is_a_solo_model_of_its_model_key() -> None:
    found = read(solo())
    assert found.kind == "solo"
    assert found.model_keys == ("openai/gpt-6",)
    assert found.version == FINGERPRINT_VERSION


def test_a_panel_is_a_fusion_of_every_model_it_calls_judge_included() -> None:
    found = read(panel())
    assert found.kind == "fusion"
    assert found.model_keys == ("anthropic/claude-opus-5.5", "google/gemini-4", "openai/gpt-6")


@pytest.mark.parametrize("program", [solo(), panel(), combine("vote"), pipeline(GPT, CLAUDE)])
def test_the_kind_agrees_with_recipe_shape(program: str) -> None:
    assert read(program).kind == recipe_shape(stored(program))


def test_fingerprints_are_sha256_hex_digests() -> None:
    found = read(panel())
    for value in (found.composition, found.setup):
        assert len(value) == 64
        assert int(value, 16) >= 0


# --- what does not change the model ---------------------------------------------------------------


def test_the_provider_is_not_part_of_the_model_or_the_setup() -> None:
    direct = panel(routes=("openai/gpt-6", "anthropic/claude-opus-5.5"), judge="google/gemini-4")
    assert same_model(panel(), direct)
    assert same_setup(panel(), direct)


def test_member_order_changes_neither_the_model_nor_the_setup() -> None:
    swapped = panel(routes=(CLAUDE, GPT))
    assert same_model(panel(), swapped)
    assert same_setup(panel(), swapped)


def test_binding_names_change_neither_the_model_nor_the_setup() -> None:
    renamed = panel(
        names=(("first", "gpt"), ("second", "claude")), panel_name="crowd", judge_name="judge"
    )
    assert same_model(panel(), renamed)
    assert same_setup(panel(), renamed)


def test_a_prompt_change_is_a_new_setup_of_the_same_model() -> None:
    reworded = panel(prompt="Answer briefly.")
    assert same_model(panel(), reworded)
    assert not same_setup(panel(), reworded)


def test_a_parameter_change_is_a_new_setup_of_the_same_model() -> None:
    effort = solo(query="reasoning_effort=high&")
    assert same_model(solo(), effort)
    assert not same_setup(solo(), effort)


def test_the_recipe_label_changes_nothing() -> None:
    plain = solo()
    labelled = (
        "(model_1:0.0:" + call(GPT) + ', _sf_recipe:0.0:\'{"recipe":{"name":"anything"}}\')'
        "!'$model_1'"
    )
    assert same_model(plain, labelled)
    assert same_setup(plain, labelled)


def test_a_grading_check_inside_the_candidate_is_transparent() -> None:
    checked = (
        f"(model_1:0.0:{call(GPT)}, checked:0.0:/benchmarks/x/check($model_1)!'check')!'$checked'"
    )
    other_check = checked.replace("/benchmarks/x/check", "/benchmarks/y/verify")
    assert same_model(solo(), checked)
    assert same_setup(checked, other_check)


def test_a_one_stage_pipeline_is_the_plain_model() -> None:
    wrapped = f"(stage_1:0.0:{solo()})!'$stage_1'"
    assert same_model(solo(), wrapped)


# --- what makes a new model -----------------------------------------------------------------------


def test_a_different_member_is_a_new_model() -> None:
    assert not same_model(panel(), panel(routes=(GPT, "openrouter/meta/llama-5")))


def test_a_different_judge_is_a_new_model() -> None:
    assert not same_model(panel(), panel(judge=OPUS))


def test_a_fine_tune_with_a_reused_short_name_is_a_new_model() -> None:
    assert not same_model(solo(GPT), solo("openrouter/acme/gpt-6"))


def test_calling_a_model_three_times_differs_from_twice() -> None:
    twice, thrice = panel(routes=(GPT, GPT)), panel(routes=(GPT, GPT, GPT))
    assert not same_model(twice, thrice)
    assert read(twice).model_keys == ("google/gemini-4", "openai/gpt-6")


def test_self_fusion_is_a_fusion() -> None:
    assert read(panel(routes=(GPT, GPT), judge=GPT)).kind == "fusion"


def test_the_combine_kind_is_part_of_the_model() -> None:
    assert not same_model(combine("vote"), combine("pick"))
    assert same_model(combine("vote"), combine("vote", routes=(CLAUDE, GPT)))


def test_pipeline_order_is_part_of_the_model() -> None:
    assert not same_model(pipeline(GPT, CLAUDE), pipeline(CLAUDE, GPT))


def test_a_call_nothing_reads_is_still_made_and_counted() -> None:
    extra = f"(model_1:0.0:{call(GPT)}, unused:0.0:{call(CLAUDE)})!'$model_1'"
    assert not same_model(solo(), extra)
    assert read(extra).model_keys == ("anthropic/claude-opus-5.5", "openai/gpt-6")


# --- what cannot be read --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url4_expression",
    [
        None,
        "",
        "not url4 ((",
        "(result:0.0:/benchmarks/x/aggregate($input)!'aggregate')!''",
        stored("(m:0.0:url4://peer.example/openrouter/openai/gpt-6($input)!'x')!'$m'"),
        stored("(m:0.0:https://[abc/x)!'$m'"),
    ],
)
def test_an_unreadable_run_has_no_fingerprints(url4_expression: str | None) -> None:
    assert fingerprints(url4_expression) is None


# --- the other program forms the Client writes ---------------------------------------------------


def corrective(route: str) -> str:
    """A corrective loop's member: the operator's instruction is itself a program."""
    inner = f"(model_1:0.0:{call(route)})!'$model_1'".replace("'", "\\'")
    return f"(loop_1:0.0:/ensemble/corrective/v1/member?q=($input)!'{inner}')!'$loop_1'"


def branch(route: str) -> str:
    """A gate's open branch, run as a row body over the operator's output."""
    return (
        "(gate_1:0.0:/ensemble/branch/v1/open($input)!'otherwise', "
        f"picked:0.0:$gate_1*(m:0.0:{call(route, reads='$item')})!'$m')!'$picked'"
    )


def test_a_program_inside_an_operator_instruction_is_read() -> None:
    assert read(corrective(GPT)).model_keys == ("openai/gpt-6",)
    assert not same_model(corrective(GPT), corrective(CLAUDE))
    assert not same_model(corrective(GPT), solo(GPT))


def test_a_row_body_is_read() -> None:
    assert read(branch(GPT)).model_keys == ("openai/gpt-6",)
    assert not same_model(branch(GPT), branch(CLAUDE))


def test_a_bare_route_call_is_a_model_call() -> None:
    assert read("(m:0.0:/openrouter/openai/gpt-6?q=hello)!'$m'").model_keys == ("openai/gpt-6",)


def test_a_file_in_a_call_input_is_data_not_a_model() -> None:
    with_file = f"(model_1:0.0:{call(GPT, reads='url4://node/blob/sha256/abc')})!'$model_1'"
    assert same_model(solo(), with_file)
    assert not same_setup(solo(), with_file)


def test_a_route_without_a_publisher_is_its_own_model() -> None:
    assert read(solo("local-model")).model_keys == ("local-model",)


def test_a_reference_cycle_has_no_fingerprints() -> None:
    cycle = f"(a:0.0:{call(GPT, reads='$b')}, b:0.0:{call(CLAUDE, reads='$a')})!'$a'"
    assert fingerprints(stored(cycle)) is None


def test_the_walk_stops_past_the_depth_bound() -> None:
    # WHY directly: `recipe_shape` counts an input as one level and gives up first, so a run
    # never reaches this bound; it guards the walk itself.
    with pytest.raises(Unreadable):
        CompositionWalk().node(None, Scope({}, None), MAX_DEPTH + 1)


def test_a_digest_refuses_a_value_with_no_canonical_form() -> None:
    with pytest.raises(TypeError):
        digest([object()])

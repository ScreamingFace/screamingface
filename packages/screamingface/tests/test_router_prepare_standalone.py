"""One standalone Router call with a prepared question, a bound definition, or both (C13, C14, C17).

FEATURE: Unit 6 prepared Router inputs. ``client.route_answer(router, prepared_question)`` sends
the one prepared root, ``answer(question()!'<ref>')!'<block>'``, whose block keeps its ``$``
single; a Router bound to its prepared definition sends its ADMIT reference instead of ``R``.
STORY: as a researcher, I pass the value I prepared where the text would go and get the answer;
a call the Engine would refuse is refused on my machine first.
INVARIANT (order): local compile and target, then capabilities (``router-input-ref-v1`` too
when anything goes by reference), then C17 in code points, then the mint and one root GET.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import pytest
from _capture_fixtures import (
    COPY,
    OPENED,
    Stream,
    Streams,
    fields,
    install_streams,
    mode_headers,
    recording_engine,
    replayed,
    route,
)
from _inline_router_fixtures import (
    ANSWER,
    CLASSIFIERS,
    MINT,
    QUESTION,
    ROOT,
    Answer,
    answered,
    regex_router,
    result,
    scoring_router,
    started,
    text_row,
)
from _prepared_input_fixtures import (
    FROZEN_ID,
    INPUT_REF_ID,
    PUT_DEFINITION,
    PUT_QUESTION,
    Inputs,
    client,
    hexdigest,
    operator_catalog,
    prompted_router,
    quiet_retries,
)
from _router_capability_fixtures import CAPABILITIES, ROUTER_ID, document
from _router_envelopes import decision, envelope
from test_router_subset_vote_metadata import vote_router
from url4 import Expression, Node, RelExpr, Text, build

import screamingface as sf
from screamingface._evaluation.inline_router_checks import inline_expression
from screamingface._evaluation.router_stored import with_reference_carriers
from screamingface._surface.prepared import mint_question

ANSWER_ROUTE = "/ensemble/router/v1/answer"
QUESTION_ROUTE = "/ensemble/router/v1/input/question"


@pytest.fixture(autouse=True)
def _quiet(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    return quiet_retries(monkeypatch)


def call(engine: Inputs, router: sf.Router, *, bind: bool = False, **prepared: Any) -> Any:
    """Prepare what is asked on one Client, then answer once; the answer or the error raised.

    ``question=`` prepares that question; ``bind=True`` binds the Router to its definition.
    """

    with client(engine) as session:
        try:
            profile = router
            if bind:
                profile = router.with_prepared_definition(session.prepare_router_definition(router))
            question: Any = prepared.get("text", QUESTION)
            if "question" in prepared:
                question = session.prepare_router_question(prepared["question"])
            return session.route_answer(profile, question, **prepared.get("modes", {}))
        except Exception as raised:  # noqa: BLE001 - the tests read what was raised
            return raised


def sole(text: str) -> Node:
    """What ``text`` is when read as a root: its one source, as the Engine reads a root call."""

    root = build(text)
    if isinstance(root, Expression) and len(root.sources) == 1 and root.intent is None:
        return root.sources[0]
    return root


def sent_root(engine: Inputs) -> RelExpr:
    (request,) = [r for r in engine.requests if r.method == "GET" and "q" in r.url.params]
    root = sole(request.url.params["q"])
    assert isinstance(root, RelExpr)
    assert root.path == ANSWER_ROUTE
    assert isinstance(root.intent, Text)
    return root


def inline_block(router: sf.Router) -> str:
    """The Router block of the inline text call, with its ``$`` back to single (C13 doubles it)."""

    root = sole(inline_expression(router, QUESTION))
    assert isinstance(root, RelExpr) and isinstance(root.intent, Text)
    block = root.intent.value
    assert "$$$" not in block
    return block.replace("$$", "$")


def test_a_prepared_question_is_sent_as_the_one_prepared_root() -> None:
    engine = Inputs((), answered())

    answer = call(engine, regex_router(), question=QUESTION)

    assert isinstance(answer, sf.RouterAnswer), answer
    assert answer.answer == ANSWER
    assert engine.log == [CAPABILITIES, PUT_QUESTION, CAPABILITIES, MINT, ROOT]
    root = sent_root(engine)
    question = sole(root.context or "")
    assert isinstance(question, RelExpr) and question.path == QUESTION_ROUTE
    assert question.context is None
    assert isinstance(question.intent, Text)
    (put,) = engine.sent
    digest = put.url.path.rsplit("/", 1)[1]
    assert json.loads(question.intent.value) == {
        "contract": INPUT_REF_ID,
        "kind": "question",
        "sha256": f"sha256:{digest}",
    }
    # INVARIANT: the Engine takes the block as parsed, so it is the inline block, `$` single.
    assert isinstance(root.intent, Text)
    assert root.intent.value == inline_block(regex_router())
    assert "$" in root.intent.value
    assert QUESTION not in str(put.url) + root.intent.value + (root.context or "")


def test_a_bound_router_sends_its_admit_reference_and_the_question_inline() -> None:
    engine = Inputs((), answered())
    router = regex_router()

    answer = call(engine, router, bind=True)

    assert isinstance(answer, sf.RouterAnswer), answer
    assert engine.log == [CAPABILITIES, PUT_DEFINITION, CAPABILITIES, MINT, ROOT]
    root = sent_root(engine)
    assert isinstance(root.intent, Text)
    sent_block = root.intent.value.replace("$$", "$")
    assert sent_block == with_reference_carriers(inline_block(router))
    assert QUESTION in (root.context or "")


def test_a_bound_router_and_a_prepared_question_both_go_by_reference() -> None:
    engine = Inputs((), answered())
    router = regex_router()

    answer = call(engine, router, bind=True, question=QUESTION)

    assert isinstance(answer, sf.RouterAnswer), answer
    assert engine.log == [
        CAPABILITIES,
        PUT_DEFINITION,
        CAPABILITIES,
        PUT_QUESTION,
        CAPABILITIES,
        MINT,
        ROOT,
    ]
    root = sent_root(engine)
    assert isinstance(root.intent, Text)
    assert root.intent.value == with_reference_carriers(inline_block(router))


@pytest.mark.parametrize(
    ("bind", "prepared", "capture", "advertised", "missing"),
    [
        (False, True, False, (ROUTER_ID,), [INPUT_REF_ID]),
        (True, False, False, (ROUTER_ID,), [INPUT_REF_ID]),
        (False, True, True, (ROUTER_ID, FROZEN_ID), [INPUT_REF_ID]),
        (False, True, True, (ROUTER_ID, INPUT_REF_ID), [FROZEN_ID]),
    ],
    ids=["question", "definition", "capture-question", "capture-no-frozen"],
)
def test_a_call_by_reference_needs_router_input_ref_before_the_mint(
    bind: bool,
    prepared: bool,
    capture: bool,
    advertised: tuple[str, ...],
    missing: list[str],
) -> None:
    # One full capability answer per preparation, then the call's own answer.
    ready = (document(ROUTER_ID, INPUT_REF_ID),) * (int(bind) + int(prepared))
    engine = Inputs((), capabilities=(*ready, document(*advertised)))
    options: dict[str, Any] = {"modes": {"capture": capture}}
    if prepared:
        options["question"] = QUESTION

    raised = call(engine, regex_router(), bind=bind, **options)

    assert isinstance(raised, sf.EngineCapabilityError), raised
    assert isinstance(raised.details, dict) and raised.details["missing"] == missing
    assert MINT not in engine.log and ROOT not in engine.log
    assert engine.log[-1] == CAPABILITIES


def test_a_text_question_to_an_unbound_router_never_needs_router_input_ref() -> None:
    engine = Inputs((), answered(), capabilities=(document(ROUTER_ID),))

    answer = call(engine, regex_router())

    assert isinstance(answer, sf.RouterAnswer), answer
    assert engine.log == [CAPABILITIES, MINT, ROOT]


def test_a_plain_string_that_looks_like_a_reference_stays_literal_text() -> None:
    engine = Inputs((), answered(), capabilities=(document(ROUTER_ID),))
    lookalike = json.dumps({"contract": INPUT_REF_ID, "kind": "question", "sha256": "sha256:0"})

    answer = call(engine, regex_router(), text=lookalike)

    assert isinstance(answer, sf.RouterAnswer), answer
    root = sent_root(engine)
    assert QUESTION_ROUTE not in (root.context or "")
    context = sole(root.context or "")
    assert isinstance(context, Text)
    assert json.loads(context.value) == {"input": lookalike}


@pytest.mark.parametrize(
    ("question", "fits"),
    [
        pytest.param("é" * len(QUESTION), True, id="code-points-fit"),
        pytest.param("ab" * len(QUESTION), False, id="same-bytes-twice-the-code-points"),
    ],
)
def test_c17_measures_a_prepared_question_in_code_points(question: str, fits: bool) -> None:
    engine = Inputs([text_row()], answered())

    outcome = call(engine, scoring_router(), question=question)

    if fits:
        assert isinstance(outcome, sf.RouterAnswer), outcome
        assert engine.log[-3:] == [CLASSIFIERS, MINT, ROOT]
    else:
        assert isinstance(outcome, sf.PlanningError), outcome
        assert outcome.code == "routing_profile_mismatch"
        assert engine.log[-2:] == [CAPABILITIES, CLASSIFIERS]


@pytest.mark.parametrize("bind", [False, True], ids=["inline-definition", "bound-definition"])
def test_a_root_target_over_its_bound_is_refused_before_the_call_sends_anything(
    bind: bool,
) -> None:
    # WHY both: the block's own Model calls carry the prompts, so a reference to D alone does
    # not bring a long block under the bound.
    engine = Inputs((), answered())

    raised = call(engine, prompted_router("a" * 9_000), bind=bind, question=QUESTION)

    assert isinstance(raised, sf.PlanningError), raised
    assert (raised.code, raised.permanent) == ("uri_too_long", True)
    definition = [CAPABILITIES, PUT_DEFINITION] if bind else []
    assert engine.log == [*definition, CAPABILITIES, PUT_QUESTION]


def test_a_bound_vote_router_is_refused_unsent_by_the_standalone_call() -> None:
    engine = Inputs((), operators=(operator_catalog(),))
    router = vote_router()

    with client(engine) as session:
        bound = router.with_prepared_definition(session.prepare_router_definition(router))
        before = list(engine.log)
        with pytest.raises(sf.PlanningError) as raised:
            session.route_answer(bound, QUESTION)

    assert raised.value.code == "recipe_not_supported"
    assert engine.log == before


def test_a_profile_name_never_takes_a_prepared_question() -> None:
    engine = Inputs()

    with client(engine) as session:
        # WHY Any: the call is the misuse the typed overloads reject; the runtime refuses it too.
        question: Any = session.prepare_router_question(QUESTION)
        before = list(engine.log)
        with pytest.raises(TypeError, match="profile ID"):
            session.route_answer("expert_router_v1", question)

    assert engine.log == before


@pytest.mark.parametrize(
    ("advertised", "missing"),
    [
        ((ROUTER_ID, FROZEN_ID, INPUT_REF_ID), None),
        ((ROUTER_ID, FROZEN_ID), [INPUT_REF_ID]),
        ((ROUTER_ID, INPUT_REF_ID), [FROZEN_ID]),
    ],
    ids=["all-three", "no-input-ref", "no-frozen-copy"],
)
def test_a_pinned_replay_of_a_prepared_question_needs_three_ids_and_skips_the_catalog(
    monkeypatch: pytest.MonkeyPatch, advertised: tuple[str, ...], missing: list[str] | None
) -> None:
    streams = install_streams(monkeypatch)
    stream = Stream([started(1), replayed(), result(envelope(decision(), ANSWER), 3)])
    engine = recording_engine(answered(), rows=[text_row()], after=stream)
    advertised_answer: list[Answer] = [document(*advertised)]
    engine._answers = advertised_answer
    streams[0] = Streams(stream, log=engine.log)
    raw = QUESTION.encode()
    # WHY Any: ``route`` is typed for text; the call takes the prepared value as well.
    question: Any = mint_question(
        f"sha256:{hexdigest(raw)}", len(raw), datetime(2026, 12, 20, tzinfo=UTC), len(QUESTION)
    )

    outcome, _ = route(engine, scoring_router(), question, pinned_cache=COPY)

    if missing is not None:
        assert isinstance(outcome, sf.EngineCapabilityError), outcome
        assert isinstance(outcome.details, dict) and outcome.details["missing"] == missing
        assert engine.log == [CAPABILITIES]
        return
    assert isinstance(outcome, sf.RouterAnswer), outcome
    assert outcome.answer == ANSWER and fields(outcome) == (COPY, None, ())
    # INVARIANT: a replay reads the classifier's sealed answer, never the catalog.
    assert engine.log == [CAPABILITIES, MINT, OPENED, ROOT]
    assert mode_headers(engine) == {"x-replay-frozen-copy": COPY}
    (request,) = engine.root_requests
    assert QUESTION_ROUTE in request.url.params["q"]
    assert QUESTION not in request.url.params["q"]

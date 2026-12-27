"""Chat sends a hand-written root sf.Router whose Case input is bound to a name first (C12).

FEATURE: the C12 root-only rule for URL4 text with no Recipe metadata. A source that only names a
value (a text, a reference or a structure) makes no call, so a Router block beside such sources is
still the root Router. Anything else beside the block makes it a part of a larger recipe, which is
refused before any request.
INVARIANT: a list of what may stand beside the block. What the block reads changes nothing: the
same step is refused beside a call and sent without one.
STORY: as a developer, I write ``question`` once at the top of my url4 and my root Router reads it.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

import pytest
from _router_capability_fixtures import document, router
from _router_fixtures import protocol
from _router_mutations import ADMIT, BLOCK, RECIPE, _named, _top
from test_router_capability_chat import CHAT, _Engine, _outcomes
from test_router_chat_placement import _refused_before_any_request
from url4 import Expression, RelExpr, Source, Text, render

import screamingface as sf
from screamingface._evaluation.candidate import compile_candidate
from screamingface._evaluation.capability_requirements import _router_below_root

_CALL = "/provider/draft($input)!'x'"


def _block(reads: str) -> Source:
    """The compiled root Router block, with its ADMIT reading ``reads`` for the Case input."""

    source = _named(_top(compile_candidate(router()).url4), BLOCK)
    block = source.value
    assert isinstance(block, Expression)
    admit = _named(block, ADMIT)
    assert isinstance(admit.value, RelExpr) and admit.value.context == "{input: '$input'}"
    call = replace(admit.value, context=f"{{input: '{reads}'}}")
    sources = tuple(replace(admit, value=call) if s is admit else s for s in block.sources)
    return replace(source, value=replace(block, sources=sources))


def _written(before: Sequence[str], reads: str, after: Sequence[str] = ()) -> str:
    """Hand-written text: ``before``, the Router block, then ``after``; no Recipe metadata."""

    # WHY split after rendering: url4 itself writes the block, and the rest stays as an author
    # types it.
    block = render(Expression(sources=(_block(reads),), intent=Text(f"${BLOCK}")))
    end = f")!'${BLOCK}'"
    assert block.startswith("(") and block.endswith(end)
    return f"({', '.join([*before, block[1 : -len(end)], *after])}{end}"


# name -> the sources before the block, and what the block reads.
ROOT: dict[str, tuple[tuple[str, ...], str]] = {
    "text-of-the-input": (("question:0.0:'$input'",), "$question"),
    "reference-to-the-input": (("question:0.0:$input",), "$question"),
    "literal-text": (("question:0.0:'What is 2 + 2?'",), "$question"),
    "structure": (("question:0.0:{text: '$input'}",), "$question.text"),
    "two-steps": (("first:0.0:'$input'", "question:0.0:'Q: $first'"), "$question"),
    "position-of-a-text": (("first:0.0:'$input'", "question:0.0:'Q: $1'"), "$question"),
    "price-is-text": (("question:0.0:'It costs $50. Why?'",), "$question"),
    "read-by-position": (("question:0.0:'$input'",), "$1"),
    # url4 leaves the position of the block itself as text.
    "position-of-the-block-is-text": (("question:0.0:'It costs $2. Why?'",), "$question"),
    "part-of-the-input": (("question:0.0:$input.messages[0].content",), "$question"),
    "record-of-the-input": (
        ("question:0.0:{text: '$input', style: 'brief'}",),
        "$question.text",
    ),
    "text-that-quotes-a-call": (("note:1.0:'/provider/draft(x)!y'",), "$input"),
    "same-name-twice": (("question:0.0:'x'", "question:0.0:'$input'"), "$question"),
    # INVARIANT: only the names of this Router are kept for it.
    "names-of-other-routers": (("router_2:0.0:'x'", "router_10_x:0.0:'x'"), "$input"),
}
# The order of the sources is not a part of the rule: a text after the block makes no call either.
_AFTER = ((), "$question", ("question:0.0:'$input'",))

# The block reads no call, but a call or a source that is no plain value stands beside it.
UNREAD: dict[str, tuple[tuple[str, ...], str]] = {
    "escaped-dollar-is-text": (
        (f"stage:0.0:{_CALL}", "question:0.0:'costs $$stage'"),
        "$question",
    ),
    "beside-an-unread-call": ((f"stage:0.0:{_CALL}", "question:0.0:'$input'"), "$question"),
    "equals-form-of-the-input": (("question='$input'",), "$question"),
    "text-of-the-equals-form": (("first='$input'", "question:0.0:'$first'"), "$question"),
    "read-by-position-beside-an-unread-call": (
        (f"stage:0.0:{_CALL}", "question:0.0:'$input'"),
        "$2",
    ),
    "escaped-position-is-text": ((f"stage:0.0:{_CALL}",), "costs $$1"),
    "no-such-position-is-text": ((f"stage:0.0:{_CALL}",), "costs $50 or $0"),
    "position-of-a-call-with-no-name-is-text": ((_CALL,), "costs $1"),
    "group": ((f"side:0.0:(a:0.0:{_CALL})!'$a'",), "$input"),
    "iteration": ((f"side:0.0:'[1]'*(a:0.0:{_CALL})!'$a'",), "$input"),
    "page": (("side:0.0:https://a.example/x",), "$input"),
    "data": (("side:0.0:/data/x",), "$input"),
    "description-that-calls": ((f"{RECIPE}:0.0:{_CALL}",), "$input"),
    "optional-text": (("side:0.0:'x';optional",), "$input"),
    "expanded-text": (("*side:0.0:'[]'",), "$input"),
    "at-most-one-text": (("*side:0.0:'[]';optional;expand.at_most_one=true",), "$input"),
    "text-with-a-budget": (("side:0.0:usd=1:'x'",), "$input"),
    "name-of-the-join": (("router_1:0.0:'x'",), "$input"),
    "name-of-a-step": (("router_1_admit:0.0:'x'",), "$input"),
    "name-under-the-router": (("router_1_x:0.0:'x'",), "$input"),
    "name-of-the-block": ((f"{BLOCK}:0.0:'x'",), "$input"),
}

_END = f")!'${BLOCK}'"
# One change of the text around a root Router block -> what it replaces, and with what.
ROOT_FORM: dict[str, tuple[str, str]] = {
    "param-of-the-root": (_END, f"{_END};t=5"),
    "broadcast": (_END, f")!*'${BLOCK}'"),
    "guard-on-the-block": (_END, f";optional{_END}"),
    "weight-of-the-block": (f"{BLOCK}:0.0:", f"{BLOCK}:1.0:"),
}

# The block reads a call's answer, directly or through names that only pass it on.
STAGE: dict[str, tuple[tuple[str, ...], str, tuple[str, ...]]] = {
    "call": ((f"stage:0.0:{_CALL}",), "$stage", ()),
    "text-of-a-call": ((f"stage:0.0:{_CALL}", "question:0.0:'$stage'"), "$question", ()),
    "reference-to-a-call": ((f"stage:0.0:{_CALL}", "question:0.0:$stage"), "$question", ()),
    "structure-of-a-call": (
        (f"stage:0.0:{_CALL}", "question:0.0:{text: '$stage'}"),
        "$question.text",
        (),
    ),
    # url4 reads `$1` as the first source, so a position reaches a call as its name does.
    "position-of-a-call": ((f"stage:0.0:{_CALL}", "question:0.0:$1"), "$question", ()),
    "text-of-a-position": ((f"stage:0.0:{_CALL}", "question:0.0:'Q: $1'"), "$question", ()),
    "zero-padded-position": ((f"stage:0.0:{_CALL}", "question:0.0:'$01'"), "$question", ()),
    "structure-of-a-position": (
        (f"stage:0.0:{_CALL}", "question:0.0:{text: '$1'}"),
        "$question.text",
        (),
    ),
    # `name=value` binds a name and takes a position as `name:weight:value` does.
    "equals-form-of-a-call": ((f"stage={_CALL}",), "$stage", ()),
    "text-of-that-equals-form": ((f"stage={_CALL}", "question:0.0:'$stage'"), "$question", ()),
    "position-of-the-equals-form": ((f"stage={_CALL}",), "$1", ()),
    "read-by-position": ((f"stage:0.0:{_CALL}",), "$1", ()),
    "read-by-zero-padded-position": ((f"stage:0.0:{_CALL}",), "$01", ()),
    "read-by-second-position": (("question:0.0:'$input'", f"stage:0.0:{_CALL}"), "$2", ()),
    "field-of-a-position": ((f"stage:0.0:{_CALL}",), "$1.text", ()),
    "position-of-a-text-of-a-call": (
        (f"stage:0.0:{_CALL}", "question:0.0:'$stage'"),
        "$2",
        (),
    ),
    "two-steps-from-a-call": (
        (f"stage:0.0:{_CALL}", "first:0.0:'$stage'", "question:0.0:'$first'"),
        "$question",
        (),
    ),
    "name-written-before-its-call": (
        ("question:0.0:'$stage'", f"stage:0.0:{_CALL}"),
        "$question",
        (),
    ),
    "input-is-the-name-of-a-call": ((f"input:0.0:{_CALL}",), "$input", ()),
    "text-of-that-input": ((f"input:0.0:{_CALL}", "question:0.0:'$input'"), "$question", ()),
    "name-of-an-inner-expression": (
        (f"question:0.0:(inner:0.0:{_CALL})!'$inner'",),
        "$question",
        (),
    ),
}

# Every place where a step of the block itself can hold a reference; READ is replaced by one.
STEP: dict[str, str] = {
    "text": "step:0.0:'READ'",
    "reference": "step:0.0:READ",
    "equals-form": "step='READ'",
    "structure": "step:0.0:{text: 'READ'}",
    "text-that-takes-the-name-of-the-input": "question:0.0:'READ'",
    "inner-expression": "step:0.0:(inner:0.0:'READ')!'$inner'",
    "iteration-body": "step:0.0:'[1]'*(row:0.0:'READ')!'$row'",
    "iteration-intent": "step:0.0:'[1]'*(row:0.0:'x')!'READ'",
    "iteration-collection": "step:0.0:READ*(row:0.0:'x')!'$row'",
    "iteration-reducer": "step:0.0:('[1]'*(row:0.0:'x')!'$row')!'READ'",
    "path": "step:0.0:/data/READ",
    "remote-context": "step:0.0:url4://node/draft(READ)!'x'",
    "remote-intent": "step:0.0:url4://node/draft(k)!'READ'",
}


# The step has its own source of that name or position, and url4 takes the nearest one before it.
OWN: dict[str, str] = {
    "name-in-the-block": "stage:0.0:'x', step:0.0:'$stage'",
    "position-in-the-block": "first:0.0:'x', second:0.0:'y', step:0.0:'$2'",
    "name-in-an-inner-expression": "step:0.0:(stage:0.0:'x', last:0.0:'$stage')!'$last'",
    "name-in-an-inner-intent": "step:0.0:(stage:0.0:'x')!'$stage'",
    "position-in-an-inner-intent": "step:0.0:(first:0.0:'x', second:0.0:'y')!'$2'",
    "name-in-a-row": "step:0.0:'[1]'*(stage:0.0:'x', last:0.0:'$stage')!'$last'",
    "name-in-a-row-intent": "step:0.0:'[1]'*(stage:0.0:'x')!'$stage'",
    "position-in-a-row-intent": "step:0.0:'[1]'*(first:0.0:'x', second:0.0:'y')!'$2'",
    "equals-form-in-a-row": "step:0.0:'[1]'*(stage='x', last:0.0:'$stage')!'$last'",
}

# The step's own source is not before the read, or the read does not find it: the call is read.
NOT_OWN: dict[str, str] = {
    "later-name-in-the-block": "step:0.0:'$stage', stage:0.0:'x'",
    "later-name-in-an-inner-expression": "step:0.0:(last:0.0:'$stage', stage:0.0:'x')!'$last'",
    "own-name-in-an-inner-expression": "step:0.0:(stage:0.0:'$stage')!'$stage'",
    "later-name-in-a-row": "step:0.0:'[1]'*(last:0.0:'$stage', stage:0.0:'x')!'$last'",
    "own-name-in-a-row": "step:0.0:'[1]'*(stage:0.0:'$stage')!'$stage'",
    "sibling-of-an-inner-name": "one:0.0:(stage:0.0:'x')!'$stage', two:0.0:'$stage'",
    "unnamed-source-has-no-position": "step:0.0:('x', 'y', last:0.0:'$2')!'$last'",
    # url4 finds an own position only as it is written, so `$02` goes to the outer source 2.
    "zero-padded-position-in-an-inner-intent": "step:0.0:(first:0.0:'x', second:0.0:'y')!'$02'",
    "zero-padded-position-in-a-row-intent": (
        "step:0.0:'[1]'*(first:0.0:'x', second:0.0:'y')!'$02'"
    ),
}

# The step's own source is not bound where the read is, in each run or only in some: url4 then looks
# outside the block.
UNBOUND: dict[str, str] = {
    "broadcast-intent": "step:0.0:(stage:0.0:'x', b:0.0:'y')!*'$stage'",
    "broadcast-position": "step:0.0:(first:0.0:'x', second:0.0:'y')!*'$2'",
    "broadcast-reference": "step:0.0:(stage:0.0:'x', b:0.0:$stage)!*'$current'",
    "broadcast-text": "step:0.0:(stage:0.0:'x', b:0.0:'$stage')!*'$current'",
    "broadcast-path": "step:0.0:(stage:0.0:'x', b:0.0:/data/$stage)!*'$current'",
    "broadcast-in-a-row": "step:0.0:'[1]'*(r:0.0:(stage:0.0:'x', b:0.0:'y')!*'$stage')!'$r'",
    "empty-expansion": "step:0.0:(a:0.0:'[]';expand, second:0.0:'x')!'$2'",
    "empty-at-most-one": (
        "step:0.0:(*stage:0.0:'[]';optional;expand.at_most_one=true, b:0.0:'x')!'$stage'"
    ),
    "failed-optional": "step:0.0:(stage:0.0:/provider/no;optional, b:0.0:'$stage')!'$b'",
    "failed-optional-in-the-block": "stage:0.0:/provider/no;optional, step:0.0:'$stage'",
    "failed-optional-twice": ("stage:0.0:'x', stage:0.0:/provider/no;optional, step:0.0:'$stage'"),
    # These read no source at all, or only one of the block.
    "name-of-the-block": f"step:0.0:'${BLOCK}'",
    "row-names-outside-a-row": "step:0.0:'$item $current'",
    "zero-padded-position": "first:0.0:'x', second:0.0:'y', step:0.0:'$02'",
}
_READS = ("$stage", "$2", "$02", "$question", "$$stage", "$$2")
_STEPS = [
    *(
        pytest.param(STEP[name].replace("READ", read), id=f"{name}-{read}")
        for name in sorted(STEP)
        for read in _READS
    ),
    *(pytest.param(step, id=name) for name, step in sorted({**OWN, **NOT_OWN, **UNBOUND}.items())),
]


def _stepped(text: str, step: str) -> str:
    """``text`` with ``step`` written as the first source of its Router block."""

    start = f"{BLOCK}:0.0:("
    assert text.count(start) == 1
    return text.replace(start, f"{start}{step}, ")


def _beside(step: str, source: str = _CALL, *, name: str = "stage") -> str:
    """The input is source 1 and ``source`` is source 2; the block's own ADMIT reads the input."""

    before = ("question:0.0:'$input'", f"{name}:0.0:{source}")
    return _stepped(_written(before, "$question"), step)


_TWINS = pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
_MODES = pytest.mark.parametrize("mode", ["create", "stream", "endpoint"])
_LINKED = pytest.mark.parametrize("linked", [False, True], ids=["candidate", "evaluation"])
_BESIDE = pytest.mark.parametrize(
    ("source", "found"), [(_CALL, "executable"), ("'x'", None)], ids=["call", "text"]
)


def _check(text: str, *, sent: bool, linked: bool, mode: str, asynchronous: bool) -> None:
    engine = _Engine(document())
    model = protocol(text) if linked else text

    (outcome,) = _outcomes(engine, [model], mode, asynchronous=asynchronous)

    if not sent:
        return _refused_before_any_request(outcome, engine)
    assert not isinstance(outcome, Exception), outcome
    # INVARIANT: text with no Recipe metadata asks for no capability; the Engine checks it.
    assert engine.log == ([] if mode == "endpoint" else [CHAT])


@_TWINS
@_MODES
@_LINKED
@pytest.mark.parametrize("name", [*sorted(ROOT), "name-after-the-block"])
def test_a_root_router_that_reads_a_bound_input_is_sent(
    name: str, linked: bool, mode: str, asynchronous: bool
) -> None:
    text = _written(*ROOT[name]) if name in ROOT else _written(*_AFTER)

    _check(text, sent=True, linked=linked, mode=mode, asynchronous=asynchronous)


@_TWINS
@_MODES
@_LINKED
@pytest.mark.parametrize("name", [*sorted(STAGE), *sorted(UNREAD), *sorted(ROOT_FORM)])
def test_a_router_that_is_not_the_whole_root_is_refused_before_any_request(
    name: str, linked: bool, mode: str, asynchronous: bool
) -> None:
    if name in ROOT_FORM:
        old, new = ROOT_FORM[name]
        text = _written((), "$input")
        assert text.count(old) == 1
        text = text.replace(old, new)
    else:
        text = _written(*STAGE[name]) if name in STAGE else _written(*UNREAD[name])

    _check(text, sent=False, linked=linked, mode=mode, asynchronous=asynchronous)


@_TWINS
@_MODES
@_LINKED
@_BESIDE
@pytest.mark.parametrize("step", _STEPS)
def test_a_step_of_the_block_is_refused_beside_a_call_and_sent_beside_a_text(
    step: str, source: str, found: str | None, linked: bool, mode: str, asynchronous: bool
) -> None:
    text = _beside(step, source)

    _check(text, sent=found is None, linked=linked, mode=mode, asynchronous=asynchronous)


@_BESIDE
@pytest.mark.parametrize("name", ["item", "index", "current"])
@pytest.mark.parametrize("step", ["iteration-body", "iteration-intent"])
def test_a_source_named_as_the_row_of_an_iteration(
    step: str, name: str, source: str, found: str | None
) -> None:
    text = _beside(STEP[step].replace("READ", f"${name}"), source, name=name)

    assert _router_below_root(text) == found


@_BESIDE
def test_an_iteration_body_that_does_not_parse(source: str, found: str | None) -> None:
    body = "step:0.0:'[1]'*(stage:0.0:'x', 'a' 'b', last:0.0:'$stage')!'$last'"

    assert _router_below_root(_beside(body, source)) == found


def test_an_iteration_body_too_deep_to_parse_raises_nothing() -> None:
    # INVARIANT: text that is too deep for the parser stays with the Engine, as before.
    depth = 2000
    body = "(a:0.0:" * depth + "'x'" + ")!'$a'" * depth

    assert _router_below_root(_beside(f"step:0.0:'[1]'*(b:0.0:{body})!'$b'")) is None


@_BESIDE
@pytest.mark.parametrize("step", sorted(STEP))
@pytest.mark.parametrize("read", ["$11", "$011", "$1", "$10", "$13"])
def test_a_position_of_two_digits(step: str, read: str, source: str, found: str | None) -> None:
    passive = [f"text_{number}:0.0:'x'" for number in range(1, 11)]
    text = _written((*passive, f"stage:0.0:{source}"), "$text_1")

    assert _router_below_root(_stepped(text, STEP[step].replace("READ", read))) == found


@_BESIDE
@pytest.mark.parametrize("reads", ["$1", "$$1"])
@pytest.mark.parametrize(
    "step",
    ["/provider/draft(k)!'{}'", "/provider/draft({})!'x'", "'{}'", "{{text: '{}'}}"],
    ids=["intent", "context", "text", "structure"],
)
def test_any_step_of_the_block_by_position(
    step: str, reads: str, source: str, found: str | None
) -> None:
    # WHY a call in the block is sent: what the block itself runs is for the Engine to check.
    text = _written((f"stage:0.0:{source}",), "$input")

    stepped = _stepped(text, f"step:0.0:{step.format(reads)}")

    assert _router_below_root(text) == found
    assert _router_below_root(stepped) == found


@_TWINS
@_MODES
@_LINKED
@pytest.mark.parametrize("budgeted", [False, True], ids=["no-budget", "budget"])
def test_the_text_of_a_budgeted_root_router_is_refused_before_any_request(
    budgeted: bool, linked: bool, mode: str, asynchronous: bool
) -> None:
    # WHY refused: its marker is a source with a cap, which is no plain value.
    recipe = sf.WithBudget(router(), max_tokens=10) if budgeted else router()
    top = _top(compile_candidate(recipe).url4)
    # WHY no metadata: with it, chat reads the capabilities before it sends the control.
    kept = tuple(s for s in top.sources if isinstance(s, Source) and s.name != RECIPE)
    text = render(replace(top, sources=kept))

    _check(text, sent=not budgeted, linked=linked, mode=mode, asynchronous=asynchronous)


def test_a_name_bound_twice_is_not_taken_for_the_input() -> None:
    text = _written((f"question:0.0:{_CALL}", "question:0.0:'$input'"), "$question")

    assert _router_below_root(text) == "executable"


def test_a_call_that_takes_the_name_of_the_block_is_still_read_by_position() -> None:
    text = _written((f"{BLOCK}={_CALL}",), "$1")

    assert _router_below_root(text) == "executable"


def test_a_second_router_beside_a_bound_input_root_is_still_refused() -> None:
    # The extra ADMIT is a source of the Candidate itself, so the root block does not own it.
    admit = "router_2_admit:0.0:/ensemble/router/v1/admit?binding=router_2&q=($question)!'x'"

    text = _written(("question:0.0:'$input'",), "$question", (admit,))

    assert _router_below_root(text) == "executable"


def test_the_control_with_no_bound_name_was_already_a_root_router() -> None:
    text = _written((), "$input")

    assert RECIPE not in text
    assert _router_below_root(text) is None

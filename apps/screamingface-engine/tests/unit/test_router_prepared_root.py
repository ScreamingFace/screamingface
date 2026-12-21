"""The sole prepared root, recognized with no I/O; every other question use refused (C14).

FEATURE: Router Recipe extension, Unit 6 prepared question. Only the exact form
``/ensemble/router/v1/answer(/ensemble/router/v1/input/question()!'<ref>')!'<block>'`` reads a
prepared question; every probed variant, and every other use of the question route, is
refused before the run schedules anything.
STORY: as an Engine operator, a run that names the internal question route in any other shape
fails at once with the route's own not-found answer, reading nothing.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

import pytest
from router_block_support import QUESTION, block
from router_support import fixed_definition

from screamingface_engine.world.gateway_endpoints import (
    inspect_router_declarations,
    prepared_question_plan,
)
from screamingface_engine.world.router_prepared_run import QuestionPlan
from screamingface_engine.world.router_steps import ROUTER_ANSWER_ROUTE, ROUTER_QUESTION_ROUTE
from url4.core.errors import ResolutionError
from url4.wire.subrequest import quote_prompt as quote

_DIGEST = hashlib.sha256(b"Which integral solves this?").hexdigest()
_A, _Q = ROUTER_ANSWER_ROUTE, ROUTER_QUESTION_ROUTE


def _ref(**changes: Any) -> str:
    ref = {"contract": "router-input-ref-v1", "kind": "question", "sha256": f"sha256:{_DIGEST}"}
    ref.update(changes)
    return json.dumps({k: v for k, v in ref.items() if v is not None}, separators=(",", ":"))


def _body() -> str:
    """The C13 block: ADMIT reads the bound `$input` document."""
    text = block(fixed_definition()).replace(f"question:0.0:'{QUESTION}', ", "")
    return text.replace("q=({input: '$question'})", "q=($input)")


_B = quote(_body())
_R = quote(_ref())
_CANONICAL = f"{_A}({_Q}()!{_R})!{_B}"


def _plan(expression: str, *, shape: str = "expression", served: bool = True) -> object:
    declarations = None
    if shape != "direct":
        declarations = inspect_router_declarations(expression, chat=shape == "chat")
    try:
        return prepared_question_plan(expression, shape, declarations, served=served)
    except ResolutionError as exc:
        return exc


def _not_found(value: object) -> None:
    assert isinstance(value, ResolutionError), value
    assert (value.code, value.permanent) == ("endpoint_not_found", True)


def test_the_canonical_root_is_planned_for_its_one_router() -> None:
    assert _plan(_CANONICAL) == QuestionPlan(_DIGEST, _body(), "router_1")


@pytest.mark.parametrize(
    "expression",
    [
        pytest.param(f"{_A}({{input: 'Q'}})!{_B}", id="inline-answer"),
        pytest.param(_body(), id="block"),
        pytest.param("/m(hello)!'world'", id="ordinary"),
        pytest.param(f"{_Q}s(hello)!'world'", id="longer-route-name"),
    ],
)
def test_a_run_that_never_names_the_question_route_has_no_plan(expression: str) -> None:
    assert _plan(expression) is None


def test_a_direct_run_has_no_plan() -> None:
    assert _plan(f"{_Q}?x=1", shape="direct") is None


_MENTIONS = {
    "prose-intent": f"/m(hello)!'See {_Q} in the manual'",
    "prose-context": f"/m(See {_Q} in the manual)!'w'",
    "prose-longer-path": f"/m(hello)!'See {_Q}/extra in the manual'",
    "inline-question-prose": f"{_A}({{input: 'See {_Q} in the manual'}})!{_B}",
    "malformed-root": f"/m(unclosed {_Q}",
}


@pytest.mark.parametrize("served", [True, False], ids=["served", "unserved"])
@pytest.mark.parametrize("shape", ["expression", "chat"])
@pytest.mark.parametrize("expression", list(_MENTIONS.values()), ids=list(_MENTIONS))
def test_a_run_that_only_mentions_the_question_route_has_no_plan(
    expression: str, shape: str, served: bool
) -> None:
    # INVARIANT: the route's spelling in text is no call; the run keeps its ordinary
    # path, and a malformed root keeps url4's own parse error.
    assert _plan(expression, shape=shape, served=served) is None


# Every probed variant of the outer and the inner form, then other uses of the route.
_VARIANTS = {
    "answer-param": f"{_CANONICAL};x=1",
    "answer-query-param": f"{_A}?x=1&q=({_Q}()!{_R})!{_B}",
    "answer-broadcast-param": f"{_CANONICAL};broadcast",
    "outer-intent": f"({_CANONICAL})!'outer'",
    "outer-broadcast": f"({_CANONICAL})!*'outer'",
    "second-source": f"({_CANONICAL}, {_Q}()!'x')!'j'",
    "named-source": f"(a:0.0:{_CANONICAL})!'$a'",
    "inner-param": f"{_A}({_Q}()!{_R};x=1)!{_B}",
    "inner-context": f"{_A}({_Q}(hello)!{_R})!{_B}",
    "inner-query-param": f"{_A}({_Q}?x=1!{_R})!{_B}",
    "inner-intent": f"{_A}(({_Q}()!{_R})!'w')!{_B}",
    "inner-second-source": f"{_A}(({_Q}()!{_R}, {_Q}()!{_R})!'j')!{_B}",
    "question-alone": f"{_Q}()!{_R}",
    # WHY: a bare path is a `local_read` site, never the question's one `local_expression` call.
    "question-bare-read": f"{_A}({_Q})!{_B}",
    "question-in-block": f"{_A}({_Q}()!{_R})!{quote(f'(x:0.0:{_Q}()!{_R}, ' + _body()[1:])}",
    # WHY these three: url4 reports each as a question call although the root text never spells
    # the route as one call (a run-time intent, a bound intent, an interpolated route).
    "question-dynamic-intent": f"(m:0.0:/m(hi)!'pay', q:0.0:{_Q}()!$m)!'$q'",
    "question-bound-intent": f"(p:0.0:'{_Q}()!\"x\"', r:0.0:{_A}({{input: 'hi'}})!$p)!'$r'",
    "question-interpolated-route": (
        "(a:0.0:'/ensemble/router/v1/', b:0.0:'input/question', sub:0.0:'$a$b()!\"x\"', "
        f"m:0.0:/m(hi)!'pay', r:0.0:{_A}({{input: 'hi'}})!$sub)!'$m $r'"
    ),
    "question-sub-path": f"{_A}({_Q}/x()!{_R})!{_B}",
    "question-as-model-input": f"/m({_Q}()!{_R})!'w'",
    "ref-raw-dollar": f"{_A}({_Q}()!{quote(_ref(kind='$x'))})!{_B}",
    "ref-extra-key": f"{_A}({_Q}()!{quote(_ref(extra=1))})!{_B}",
    "ref-missing-key": f"{_A}({_Q}()!{quote(_ref(kind=None))})!{_B}",
    "ref-wrong-contract": f"{_A}({_Q}()!{quote(_ref(contract='router-spec-ref.v1'))})!{_B}",
    "ref-wrong-kind": f"{_A}({_Q}()!{quote(_ref(kind='definition'))})!{_B}",
    "ref-upper-hex": f"{_A}({_Q}()!{quote(_ref(sha256='sha256:' + _DIGEST.upper()))})!{_B}",
    "ref-bare-digest": f"{_A}({_Q}()!{quote(_ref(sha256=_DIGEST))})!{_B}",
}


@pytest.mark.parametrize("expression", list(_VARIANTS.values()), ids=list(_VARIANTS))
def test_every_other_use_of_the_question_route_is_refused_before_scheduling(
    expression: str,
) -> None:
    _not_found(_plan(expression))


def test_the_canonical_root_is_refused_in_a_chat_run() -> None:
    _not_found(_plan(_CANONICAL, shape="chat"))


@pytest.mark.parametrize("shape", ["chat", "benchmark"])
@pytest.mark.parametrize("variant", ["question-dynamic-intent", "question-interpolated-route"])
def test_a_question_call_is_refused_in_every_other_scanned_shape(variant: str, shape: str) -> None:
    _not_found(_plan(_VARIANTS[variant], shape=shape))


def test_the_canonical_root_is_refused_when_the_run_has_no_authority() -> None:
    # INVARIANT: with no reader the question fails closed, before any I/O.
    _not_found(_plan(_CANONICAL, served=False))


def test_a_prepared_question_beside_no_router_is_a_contract_error() -> None:
    no_router = quote("(m:0.0:/m($input)!'')!'$m'")
    value = _plan(f"{_A}({_Q}()!{_R})!{no_router}")
    assert isinstance(value, ResolutionError), value
    assert (value.code, value.permanent) == ("benchmark_contract_error", True)

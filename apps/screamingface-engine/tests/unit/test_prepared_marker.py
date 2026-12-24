"""The prepared marker of a root ``q``: a bounded lexical read with no url4 parse (C14).

FEATURE: Router Recipe extension, Unit 6 prepared inputs. The root ``GET /?q=`` classifies a
request as prepared before any prerequisite, in one linear pass over the decoded ``q`` per quoting
level, independent of whether ``q`` parses.
INVARIANT: a call to the question route, or an ADMIT intent that names a prepared definition (its
reference ``schema`` or a ``definition_ref``, however url4 and JSON escape them), is a marker; the
same text as prose, or as an inline Router, is none.
INVARIANT: no input nests the read deep enough to recurse; an unparseable ``q`` still classifies.
"""

from __future__ import annotations

import json

import pytest
from router_support import ROUTER, fixed_definition
from test_router_prepared_executor import (
    _DEFINITION_REF,
    _body,
    _inline,
    _prepared,
    _question_ref,
)
from test_router_prepared_freeze import _ref_intent

from screamingface_engine.rest.routes import MAX_ROOT_TARGET_BYTES
from screamingface_engine.world import gateway_endpoints
from screamingface_engine.world.prepared_marker import EXPRESSION_INTENT_ROUTES, prepared_marker
from screamingface_engine.world.router_steps import (
    ROUTER_ADMIT_ROUTE,
    ROUTER_ANSWER_ROUTE,
    ROUTER_QUESTION_ROUTE,
)
from url4.core.errors import ResolutionError
from url4.wire.subrequest import quote_prompt as quote

_REF_SCHEMA = "screamingface.router-spec-ref.v1"


def _claim(**changes: object) -> str:
    """The definition reference intent with ``changes`` applied (None deletes a member)."""
    claim = json.loads(_ref_intent(fixed_definition(), ROUTER).replace("\\u0024", "$"))
    for key, value in changes.items():
        if value is None:
            del claim[key]
        else:
            claim[key] = value
    return json.dumps(claim, separators=(",", ":")).replace("$", "\\u0024")


def broken_claim() -> str:
    """A definition reference whose ``definition_ref`` is gone: it claims the form, broken."""
    return _claim(definition_ref=None)


def _admit(intent: str) -> str:
    """A root whose one ADMIT carries ``intent``, in the block's own call form."""
    return f"(a:0.0:{ROUTER_ADMIT_ROUTE}?binding={ROUTER}&q=($input)!{quote(intent)})"


QUESTION_CALL = f"{ROUTER_QUESTION_ROUTE}()!{_question_ref()}"

MARKED = {
    "sole prepared root": _prepared(_body()),
    "definition by reference": _inline(_body(_DEFINITION_REF)),
    "both": _prepared(_body(_DEFINITION_REF)),
    "broken definition claim": _inline(_body(broken_claim())),
    "claim at the root": _admit(_DEFINITION_REF),
    "definition_ref under another schema": _admit(_claim(schema="screamingface.router-spec.v1")),
    "json-escaped schema": _admit(
        _DEFINITION_REF.replace('"schema"', '"\\u0073chema"').replace(
            "router-spec-ref", "router\\u002dspec-ref"
        )
    ),
    "repeated schema key": _admit(_DEFINITION_REF[:-1] + f',"schema":"{_REF_SCHEMA}"}}'),
    "question call with no reference": f"{ROUTER_QUESTION_ROUTE}()!'not a reference'",
    "question read": f"{ROUTER_QUESTION_ROUTE}!{_question_ref()}",
    "question route with a query": f"{ROUTER_QUESTION_ROUTE}?x=1()!{_question_ref()}",
    "question route in a list": f"/x({ROUTER_QUESTION_ROUTE}, /y)",
    "question call in an answer intent": f"{ROUTER_ANSWER_ROUTE}()!{quote(QUESTION_CALL)}",
    "question call two intents down": (
        f"{ROUTER_ANSWER_ROUTE}()!{quote(f'{ROUTER_ANSWER_ROUTE}()!{quote(QUESTION_CALL)}')}"
    ),
    "unparseable root": f"(({QUESTION_CALL}",
    "deep parentheses": "(" * 6000 + QUESTION_CALL + ")" * 6000,
}

_PROSE = (
    f"Explain {ROUTER_QUESTION_ROUTE}()!'x' and "
    f'{{"schema":"{_REF_SCHEMA}","definition_ref":{{}}}} to me'
)

UNMARKED = {
    "inline Router": _inline(_body()),
    "prose in the inline question": (
        f"{ROUTER_ANSWER_ROUTE}({{input: {quote(_PROSE)}}})!{quote(_body())}"
    ),
    "prose in a model prompt": f"/openai/gpt()!{quote(QUESTION_CALL)}",
    "reference in a model prompt": f"/openai/gpt()!{quote(_DEFINITION_REF)}",
    "reference in a classify intent": (
        f"/ensemble/router/v1/classify($a)!{quote(_DEFINITION_REF)}"
    ),
    "a longer route": f"/ensemble/router/v1/input/questionnaire()!{_question_ref()}",
    "a remote route": f"/x(https://h{ROUTER_QUESTION_ROUTE}())",
    "a bare intent": f"/x()!{ROUTER_QUESTION_ROUTE}",
    "a truncated reference": _admit(_DEFINITION_REF[:-1]),
    "an unterminated quote": f"/x()!'{ROUTER_QUESTION_ROUTE[1:]}",
    "deep braces": "{a: " * 15_000 + "1" + "}" * 15_000,
    "deep quotes": "/x()!'" + "\\'" * 8000,
    "empty": "",
}


@pytest.mark.parametrize("q", MARKED.values(), ids=MARKED.keys())
def test_a_prepared_carrier_is_a_marker(q: str) -> None:
    assert prepared_marker(q) is True


@pytest.mark.parametrize("q", UNMARKED.values(), ids=UNMARKED.keys())
def test_prose_inline_and_lookalikes_are_no_marker(q: str) -> None:
    assert prepared_marker(q) is False


def test_the_read_descends_only_into_the_intents_the_run_evaluates() -> None:
    # WHY: the run's own scan reads these intents as expressions, and only these.
    evaluated = vars(gateway_endpoints)["_DECLARATION_EVALUATORS"]

    assert frozenset(evaluated) == EXPRESSION_INTENT_ROUTES


@pytest.mark.parametrize("route", sorted(EXPRESSION_INTENT_ROUTES))
def test_a_question_call_in_any_evaluated_intent_is_a_marker(route: str) -> None:
    assert prepared_marker(f"{route}()!{quote(QUESTION_CALL)}") is True


def nested(q: str, depth: int) -> str:
    """``q`` as the intent of an answer call, ``depth`` times over (url4 doubles the escapes)."""
    for _ in range(depth):
        q = f"{ROUTER_ANSWER_ROUTE}()!{quote(q)}"
    return q


def _target_depths(q: str) -> list[tuple[int, str]]:
    """Each depth of ``q``, from 0, while ``q`` alone fits a root target's bytes.

    WHY ``q`` alone: its percent-encoded target is longer, so these are more depths than any
    root target reaches.
    """
    found = []
    while len(q.encode()) <= MAX_ROOT_TARGET_BYTES:
        found.append((len(found), q))
        q = nested(q, 1)
    return found


def test_a_question_call_at_any_depth_a_root_target_holds_is_a_marker_as_the_run_reads_it() -> None:
    # INVARIANT: the marker matches the run's own scan: both see the call at each depth (the
    # scan refuses every one but the sole root), past depth 8 too.
    depths = _target_depths(QUESTION_CALL)

    for depth, q in depths:
        assert prepared_marker(q) is True, depth
        with pytest.raises(ResolutionError, match=ROUTER_QUESTION_ROUTE):
            gateway_endpoints.prepared_question_plan(q, "expression", None, served=True)
    assert len(depths) > 9


def test_a_prompt_that_spells_the_call_is_no_marker_at_any_depth_a_root_target_holds() -> None:
    depths = _target_depths(UNMARKED["prose in a model prompt"])

    for depth, q in depths:
        assert prepared_marker(q) is False, depth
        assert gateway_endpoints.prepared_question_plan(q, "expression", None, served=True) is None
    assert len(depths) > 9

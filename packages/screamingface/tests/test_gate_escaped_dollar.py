"""A literal ``$name`` in the prompt of a gated model is text, not a reference (E4c, C18).

FEATURE: a prompt reaches url4 with each ``$`` doubled, and url4 reads ``$$`` as one literal dollar,
left to right. The scope check of a Gate branch must read a text the same way: an even run of
dollars before a name is text, an odd run ends in a reference.
STORY: as an author, I write "cost $foo now" in the prompt of a Gate branch, or of a stage after a
Router, and the model gets exactly that text.
"""

from __future__ import annotations

from collections.abc import Callable
from itertools import product

import pytest
from _router_fixtures import DECODERS, protocol
from _router_member_fixtures import regex_router
from url4 import Expression, Iteration, Node, RelExpr, Source, Text, build, src, text, walk
from url4.core.context import Context
from url4.dag.semantics.ensemble import find_references, interpolate

import screamingface as sf
from screamingface._evaluation.branch import _REFERENCE, _Body, _BranchState, _Gate, _Tree
from screamingface._evaluation.candidate import _CandidateCompiler, compile_candidate
from screamingface._evaluation.url4 import _candidate_from_url4
from screamingface.branch import BranchCondition, BranchNode

_TARGET = "acme/target"
_PROMPTS = (
    "cost $foo now",
    "$foo",
    "$$foo",
    "$$$foo",
    "read $foo.bar and $foo[0]",
    "$model_1 then $gate_1_decide",
)


def _gate(then: str | sf.Recipe, otherwise: str | sf.Recipe) -> sf.Gate:
    choice = sf.RegexClassifier([("hit", "x")])
    return sf.Gate(when=sf.label(choice) == "hit", then=then, otherwise=otherwise)


def _fusion(target: sf.Model) -> sf.Recipe:
    return sf.Fusion(["acme/one", "acme/two"], synthesizer=target)


# Each place holds the one model that has the prompt, inside a gated body.
_GATED: dict[str, Callable[[sf.Model], sf.Recipe]] = {
    "then": lambda target: _gate(target, "acme/other"),
    "otherwise": lambda target: _gate("acme/other", target),
    "after-a-stage": lambda target: sf.Model("acme/draft") >> _gate(target, "acme/other"),
    "nested-gate": lambda target: _gate(_gate("acme/other", target), "acme/other"),
    "branch-synthesizer": lambda target: _gate(_fusion(target), "acme/other"),
}
_AFTER_ROUTER: dict[str, Callable[[sf.Model], sf.Recipe]] = {
    "next-stage": lambda target: regex_router() >> target,
    "last-of-two-stages": lambda target: sf.Pipeline([regex_router(), "acme/draft", target]),
    "gate-after-the-router": lambda target: regex_router() >> _gate(target, "acme/other"),
}
_PLACES = _GATED | _AFTER_ROUTER
_by_place = pytest.mark.parametrize("place", _PLACES)
_by_prompt = pytest.mark.parametrize("prompt", _PROMPTS)


def _deep(node: Node):
    for child in walk(node):
        yield child
        if isinstance(child, Iteration) and child.intent:
            yield from _deep(build(f"({child.body})!{child.intent}"))


def _target_intent(url4: str) -> str:
    (intent,) = [
        node.intent.value
        for node in _deep(build(url4))
        if isinstance(node, RelExpr)
        and node.path == f"/{_TARGET}"
        and isinstance(node.intent, Text)
    ]
    return intent


# --- a literal dollar ----------------------------------------------------------------------------


@_by_place
@_by_prompt
def test_a_gated_prompt_reaches_its_model_as_written(place: str, prompt: str) -> None:
    compiled = compile_candidate(_PLACES[place](sf.Model(_TARGET, prompt=prompt)))

    intent = _target_intent(compiled.url4)
    # Every name the prompt shows is bound, so a wrong reading would change the text.
    scope = Context.root().child(foo="WRONG", model_1="WRONG", gate_1_decide="WRONG")
    assert find_references(intent) == set()
    assert interpolate(intent, scope) == prompt


@_by_place
@_by_prompt
def test_a_gated_prompt_decodes_and_replays(place: str, prompt: str) -> None:
    compiled = compile_candidate(_PLACES[place](sf.Model(_TARGET, prompt=prompt)))

    for decode in DECODERS.values():
        decode(compiled.url4)
    replayed = _candidate_from_url4(protocol(compiled.url4))
    assert replayed.models == compiled.models
    assert replayed.operations == compiled.operations


@pytest.mark.parametrize("place", _GATED)
@_by_prompt
def test_a_gate_rebuilt_as_code_compiles_to_the_same_url4(place: str, prompt: str) -> None:
    url4 = compile_candidate(_GATED[place](sf.Model(_TARGET, prompt=prompt))).url4

    namespace: dict[str, object] = {}
    exec(sf.Url4(url4).to_python(), namespace)

    (rebuilt,) = [value for value in namespace.values() if isinstance(value, sf.Recipe)][-1:]
    assert compile_candidate(rebuilt).url4 == url4


# --- a real reference ----------------------------------------------------------------------------


def _bare_gate() -> tuple[_Gate, _CandidateCompiler]:
    compiler = _CandidateCompiler()
    node = BranchNode(
        condition=BranchCondition("label", "eq", "hit", sf.RegexClassifier([("hit", "x")])),
        then=sf.Model("acme/one"),
        otherwise="abstain",
    )
    return _Gate(compiler, _BranchState(tree=_Tree()), node, "$input", ()), compiler


def _call(name: str, *, context: str = "$input", intent: str = "Answer") -> Source:
    value = RelExpr(path="/acme/m", context=context, intent=Text(intent))
    source = src(value, name=name, weight=0.0)
    assert isinstance(source, Source)
    return source


def _nested(intent: str) -> Source:
    value = Expression(sources=(_call("model_3"),), intent=text(intent))
    source = src(value, name="model_2", weight=0.0)
    assert isinstance(source, Source)
    return source


_CARRIERS: dict[str, Callable[[str], Source]] = {
    "context": lambda value: _call("model_2", context=value),
    "intent": lambda value: _call("model_2", intent=value),
    "expression-intent": _nested,
}


@pytest.mark.parametrize("carrier", _CARRIERS)
@pytest.mark.parametrize("dollars", range(1, 7))
def test_only_an_odd_run_of_dollars_is_a_read(carrier: str, dollars: int) -> None:
    gate, _ = _bare_gate()
    source = _CARRIERS[carrier](f"cost {'$' * dollars}ghost now")
    body = _Body("recipe", sources=(source,), reference="$model_2")

    if dollars % 2:
        with pytest.raises(ValueError, match="reads 'ghost', which no enclosing scope defines"):
            gate._check_body(body, {"input"}, own=())
    else:
        gate._check_body(body, {"input"}, own=())


@pytest.mark.parametrize("dollars", range(1, 5))
def test_a_literal_name_outside_a_body_is_no_unconditional_read(dollars: int) -> None:
    # D5: `model_9` would run for one body only, and a literal `$model_9` elsewhere hides that.
    gate, compiler = _bare_gate()
    compiler._sources.append(_call("model_9"))
    body = _Body("recipe", sources=(_call("model_2", context="$model_9"),), reference="$model_2")
    outside = _call("gate_1_after", intent=f"{'$' * dollars}model_9")

    if dollars % 2:
        gate._check_body(body, {"model_9", "input"}, own=(outside,))
    else:
        with pytest.raises(ValueError, match="only that body needs"):
            gate._check_body(body, {"model_9", "input"}, own=(outside,))


def test_the_scan_reads_the_names_url4_reads() -> None:
    # INVARIANT: url4 is the authority. `$1` is a url4 reference too, but no binding has that name.
    # A name is ASCII: the last letter here (e acute) ends it.
    for size in range(1, 7):
        for parts in product("$a1.\u00e9", repeat=size):
            value = "".join(parts)
            names = {name for name in find_references(value) if not name[0].isdigit()}
            assert set(_REFERENCE.findall(value)) == names, value

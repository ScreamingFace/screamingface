"""A root ``sf.Router``'s ``sf.Vote`` synthesizer: its ``D`` record and its combine call (C2, C4).

FEATURE: sf.Router, root ``select="all"`` Vote slice (Unit 6). A Vote synthesizer runs no model.
It is ONE ``/ensemble/combine/v1`` call, ``synthesis_N``, over the panel FLOOR supplies; its intent
is the combine spec with every operator pinned from the compiler's catalog, and its operation is a
``combine``. ``D`` holds the same pins (``vote_record``), so the Router rebuilt from ``D``
recompiles byte for byte (rule 6).
STORY: as a benchmark author, I route a question to every matching candidate and take the most
common answer, without a synthesis model.

INVARIANT (E1): the slice is one Vote, ``over`` the rule ``last_line`` and ``normalize`` the rule
``text``, each bare or pinned, with no ``sf.Extract``. ``supports_vote`` is the compile side of that
boundary; rule 4 (``router_topology``) is the decode side, and both read ``VOTE_RULES``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from url4 import RelExpr, Source, Text

from screamingface._evaluation.combine_spec import COMBINE_ROUTE, _pinned_step, combine_spec_text
from screamingface._evaluation.model import _compiled_operation
from screamingface._evaluation.router_ir import VOTE_RULES
from screamingface._operation_bindings import OPERATION_BINDING_PARAM
from screamingface._surface.lowering import _vote_node
from screamingface.reducer import _op_name

if TYPE_CHECKING:
    from screamingface._evaluation.candidate import _CandidateCompiler
    from screamingface._evaluation.operators import _OperatorCatalog
    from screamingface._surface.router import Router
    from screamingface._surface.steps import Vote

_RULES = dict(VOTE_RULES)
# WHY no "synthesizer" word: outside the Router module a message names only ``synthesizer=``.
_NO_CATALOG = (
    "a sf.Router with a sf.Vote needs the SF Engine operator catalog to compile; "
    "evaluate it through a sf.Client"
)


def supports_vote(step: Vote) -> bool:
    """E1: ``over`` is the rule ``last_line`` and ``normalize`` the rule ``text``, bare or pinned.

    WHY the name part only: the version is the catalog's to check (``pin``), and rule 6 must
    reach that check for a ``D`` whose pin the url4 does not hold.
    """

    return (
        isinstance(step.over, str)
        and _op_name(step.over) == _RULES["extract"]
        and _op_name(step.normalize) == _RULES["normalize"]
    )


def vote_record(step: Vote, operators: _OperatorCatalog | None) -> dict[str, Any]:
    """The Vote as ``D`` holds it (C2): its extract and normalize steps, each op pinned."""

    steps = _vote_node(step, None)._combine_plan().steps
    catalog = _catalog(operators)
    return {
        "kind": "vote",
        "extract": _pinned_step("extract", steps.extract, catalog),
        "normalize": _pinned_step("normalize", steps.normalize, catalog),
    }


def vote_synthesis(
    compiler: _CandidateCompiler,
    router: Router,
    step: Vote,
    *,
    binding: str,
    join: str,
    context: str,
    dependencies: tuple[str, ...],
) -> Source:
    """The Vote's combine call over FLOOR's panel, after its ``combine`` operation is appended.

    WHY no counted call, no model route and no parameter assignment: a combine call runs no model,
    so, like a Fusion reducer's, it is neither a Candidate model nor a call the budget counts.
    INVARIANT (A1): the params are exactly the binding and the floor it reads; the url4 reader
    holds a Router Vote call to that shape.
    """

    spec = combine_spec_text(
        _vote_node(step, None),
        member_count=len(router.candidates),
        operators=_catalog(compiler._operators),
    )
    compiler._append_operation(
        _compiled_operation(
            id=f"op_{binding}",
            kind="combine",
            label=f"{router.name} combine",
            depends_on=dependencies,
        )
    )
    return Source(
        value=RelExpr(
            path=COMBINE_ROUTE,
            context=context,
            intent=Text(spec),
            params=((OPERATION_BINDING_PARAM, binding), ("router_floor", join)),
        ),
        name=binding,
        weight=0.0,
    )


def _catalog(operators: _OperatorCatalog | None) -> _OperatorCatalog:
    if operators is None:
        raise ValueError(_NO_CATALOG)
    return operators


__all__ = ["supports_vote", "vote_record", "vote_synthesis"]

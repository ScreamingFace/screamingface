"""The inline sf.Router call's URL4 expression and its checks before any request (C13, C17).

FEATURE: the inline Router entry (C13, Unit 6). The call is one URL4 expression on the Engine's
inline entry, ``/ensemble/router/v1/answer(<input document>)!<Router block>``, where the block is
the Router the root compiler wrote with ADMIT reading the bound ``$input``.

INVARIANT (literal text): the root evaluates the expression once, then the answer route parses the
context once as strict JSON and evaluates the block once more. So the context is ONE quoted literal
holding the input document as JSON text with no ``$`` (it survives any evaluation as written), and
the block is one quoted literal with every ``$`` doubled (the root's pass gives back the compiled
block byte for byte, and the answer route's pass is the one the compiler escaped for).
WHY quoted literals and not the ``{input: ...}`` struct: url4 quoted text holds no control
character, and an unquoted value is read as structure, so a question with a newline, a ``,`` or a
``)`` would not arrive as written.
INVARIANT: every refusal here is raised before any request: a mode argument of the wrong type or
value is a `TypeError` or `ValueError`, everything else a `PlanningError`.
INVARIANT (C17): a scoring classifier's row is read fresh; no usable row is
`routing_profile_not_found`, a row that cannot take this call is `routing_profile_mismatch`.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING

from url4 import Expression, Node, RelExpr, Source, build, render
from url4.core.quoted import quote_text

from screamingface._evaluation.candidate import compile_candidate
from screamingface._evaluation.capture_metadata import CANONICAL_UUID
from screamingface._evaluation.combine_spec import canonical_json
from screamingface._evaluation.router_compile import SELECT_ALL, supports_router
from screamingface._evaluation.router_ir import PREFIX
from screamingface._evaluation.router_names import ROOT
from screamingface._surface.prepared import PreparedRouterQuestion, code_points, input_ref
from screamingface._surface.router import ScoringClassifier
from screamingface._surface.steps import Vote
from screamingface.errors import PlanningError

if TYPE_CHECKING:
    from screamingface._engine.classifiers import ClassifierInfo
    from screamingface._surface.router import Router

ANSWER_ROUTE = f"{PREFIX}/answer"
QUESTION_ROUTE = f"{PREFIX}/input/question"
_CATALOG_PATH = "/v1/classifiers"


def check_modes(capture: object, pinned_cache: object) -> None:
    """Refuse a ``capture=`` or ``pinned_cache=`` the inline call cannot take (C13)."""

    # WHY exactly bool: `capture=1` or a numpy bool would pass a truth test and silently pick
    # a paid mode the caller did not spell.
    if type(capture) is not bool:
        raise TypeError("capture must be a bool")
    if pinned_cache is None:
        return
    if not isinstance(pinned_cache, str):
        raise TypeError("pinned_cache must be a string or None")
    # WHY canonical only: the Engine names a copy in lowercase canonical form, and a replay of
    # any other spelling could never be attested.
    if not CANONICAL_UUID.match(pinned_cache):
        raise ValueError("pinned_cache must be a canonical UUID string")
    if capture:
        raise ValueError("capture=True and pinned_cache= are mutually exclusive")


def check_question(question: str) -> None:
    """Refuse an exactly empty question; any other text, whitespace included, is sent as written.

    WHY at the call and not in ``inline_expression``: the expression writes any text literally;
    an empty question is a call the Router has nothing to route (C13, C16).
    """

    if question == "":
        raise PlanningError(
            "The question is empty; a sf.Router call needs text to route",
            code="invalid_request",
            permanent=True,
            details={"field": "input"},
            hint="Pass the text to route.",
        )


def inline_expression(router: Router, question: str | PreparedRouterQuestion) -> str:
    """The one URL4 expression that answers ``question`` with ``router``; refuses what the
    Engine would refuse, before any request."""

    # WHY the Vote clause (Q-F): a Vote compiles only with the Engine's operator catalog, which
    # the inline call does not read; it stays refused before any request, like a held shape.
    if not supports_router(router) or isinstance(router.synthesizer, Vote):
        raise PlanningError(SELECT_ALL, code="recipe_not_supported", permanent=True)
    try:
        compiled = compile_candidate(router)
    except ValueError as exc:
        # WHY the definition: the compile refuses a Router definition over 64 KiB, or one whose
        # text is not UTF-8, which the Engine's ADMIT refuses too.
        raise _invalid(str(exc), {"field": "definition"}) from exc
    if isinstance(question, PreparedRouterQuestion):
        # INVARIANT (C14 prepared root): the question route reads the stored bytes by the closed
        # reference, and the answer route takes the block as parsed, with no root pass between,
        # so the block's `$` stay single here.
        reference = _literal(canonical_json(input_ref("question", question)))
        return f"{ANSWER_ROUTE}({QUESTION_ROUTE}()!{reference})!{_literal(_block(compiled.url4))}"
    if not _utf8(question):
        raise _invalid(
            "The question holds a lone surrogate, which UTF-8 cannot encode", {"field": "input"}
        )
    context = _literal(canonical_json({"input": question}))
    intent = _literal(_block(compiled.url4).replace("$", "$$"))
    return f"{ANSWER_ROUTE}({context})!{intent}"


def _literal(text: str) -> str:
    quoted = quote_text(text)
    if quoted is None:
        # INVARIANT: unreachable for a compiled Router (it writes no control character) and for
        # canonical JSON; refused rather than sent raw, where url4 would read it as structure.
        raise _invalid(
            "The sf.Router call holds a control character URL4 text cannot carry",
            {"field": "definition"},
        )
    return quoted


def _block(compiled: str) -> str:
    """The root compile's Router block, with ADMIT reading the entry's bound `$input`.

    WHY the one change: the evaluate root hands ADMIT the Case input (`{input: '$input'}`); the
    inline entry binds the question document itself as `$input` (C13).
    """

    root = _expression(build(compiled))
    (source,) = [
        item for item in root.sources if isinstance(item, Source) and item.name == ROOT.block
    ]
    block = _expression(source.value)
    return render(dataclasses.replace(block, sources=tuple(map(_admit_bound, block.sources))))


def _expression(node: Node) -> Expression:
    if not isinstance(node, Expression):
        raise TypeError("the compiled sf.Router is not the expression its compiler writes")
    return node


def _admit_bound(item: Node) -> Node:
    if (
        not isinstance(item, Source)
        or item.name != ROOT.admit
        or not isinstance(item.value, RelExpr)
    ):
        return item
    return dataclasses.replace(item, value=dataclasses.replace(item.value, context="$input"))


def _utf8(text: str) -> bool:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _invalid(message: str, details: Mapping[str, object]) -> PlanningError:
    return PlanningError(
        message,
        code="invalid_request",
        permanent=True,
        details=dict(details),
        hint="Change the question or the sf.Router's text, or remove the character.",
    )


def check_classifier(
    router: Router,
    question: str | PreparedRouterQuestion,
    read: Callable[[], Sequence[ClassifierInfo]],
) -> None:
    """Refuse a scoring classifier the Engine cannot run on ``question`` (C17); a selector
    classifier reads nothing."""

    classifier = router.classifier
    if not isinstance(classifier, ScoringClassifier):
        return
    # WHY code points, never bytes: the classifier's `max_text_chars` counts them (C17).
    chars = len(question) if isinstance(question, str) else code_points(question)
    rows = [row for row in read() if row.id == classifier.classifier]
    details = {"path": _CATALOG_PATH, "classifier": classifier.classifier}
    if not rows:
        raise PlanningError(
            f"The SF Engine lists no usable classifier {classifier.classifier!r}",
            code="routing_profile_not_found",
            permanent=True,
            details=details,
        )
    (row,) = rows
    if not _fits(row, router, chars, classifier.instructions):
        raise PlanningError(
            f"Classifier {classifier.classifier!r} cannot take this sf.Router call: its "
            "contract or limits do not fit the candidates, their text or the question",
            code="routing_profile_mismatch",
            permanent=True,
            details=details,
        )


def _fits(row: ClassifierInfo, router: Router, chars: int, instructions: str | None) -> bool:
    """The Engine's C7 fit for the contract the classifier needs: ``choice`` when it has
    instructions (each candidate is an option with its description), else fixed ``text``."""

    limits = row.limits
    contract = "text" if instructions is None else "choice"
    if limits is None or contract not in row.input_contracts:
        return False
    labels = [label for label, _, _ in router.candidates]
    common = (
        len(labels) <= _limit(limits, "max_labels")
        and all(len(label.encode()) <= _limit(limits, "max_label_bytes") for label in labels)
        and chars <= _limit(limits, "max_text_chars")
    )
    if instructions is None or not common:
        return common
    return (
        len(labels) <= _limit(limits, "max_options")
        and all(
            len(text or "") <= _limit(limits, "max_description_chars")
            for _, _, text in router.candidates
        )
        and len(instructions) <= _limit(limits, "max_instructions_chars")
    )


def _limit(limits: Mapping[str, int | str], key: str) -> int:
    value = limits.get(key)
    # WHY 0: a bound the row does not carry takes nothing (the reader keeps only whole rows).
    return value if isinstance(value, int) else 0


__all__ = [
    "ANSWER_ROUTE",
    "check_classifier",
    "check_modes",
    "check_question",
    "inline_expression",
]

"""A root Router's definition ``D`` (C2), written from a ``sf.Router`` and read back into one.

FEATURE: standalone sf.Router (Unit 6, C2 and C4). The compiler writes ``D`` into
the ADMIT envelope; both C15 readers rebuild the ``sf.Router`` from ``D`` and the node name and
recompile it (rule 6), so ``definition`` and ``rebuilt_router`` are inverse on every value this
SDK authors. A Vote synthesizer is the exception that proves the rule: ``D`` holds its pinned
operator ids, so the rebuild carries them and the recompile is byte for byte (the contract is the
bytes, not object equality: ``sf.Vote()`` and its pinned spelling write the same ``D``).
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from url4 import RelExpr, Source

from screamingface._evaluation.policy import _scalar, resolved_params
from screamingface._operation_bindings import OPERATION_BINDING_PARAM
from screamingface.model import Model

if TYPE_CHECKING:
    from screamingface._evaluation.operators import _OperatorCatalog
    from screamingface._surface.router import Router

PREFIX = "/ensemble/router/v1"
ADMIT_ROUTE = f"{PREFIX}/admit"
CLASSIFY_ROUTE = f"{PREFIX}/classify"
DECIDE_ROUTE = f"{PREFIX}/decide"
OPEN_ROUTE = f"{PREFIX}/open"
FLOOR_ROUTE = f"{PREFIX}/floor"
JOIN_ROUTE = f"{PREFIX}/join"
# C18: the read of one Router's answer in a Fusion member slot, as a list of zero or one text.
MEMBER_ROUTE = f"{PREFIX}/member"
JOIN_MODEL = JOIN_ROUTE.removeprefix("/")
ENVELOPE_SCHEMA = "screamingface.router-spec.v1"
SCORES_CONTRACT = "classification-scores-v1"
POLICY_TYPE = "router-policy"
# The C2 envelope keys and the C15 node ``calls`` keys, each in the order C2 lists them.
ENVELOPE_KEYS = ("schema", "router", "revision", "revision_scheme", "calls", "definition")
# C2 prepared definition: the literal ADMIT intent names ``D`` by the digest of its C3 bytes.
REFERENCE_SCHEMA = "screamingface.router-spec-ref.v1"
REFERENCE_CONTRACT = "router-input-ref-v1"
REFERENCE_KIND = "definition"
CALLS_KEYS = ("candidates", "classifier", "default", "synthesizer")
# INVARIANT (E1): the one Vote synthesizer of the slice: each step's rule name (any version, no
# args). The compiler (``supports_vote``) and rule 4 (``_check_vote``) both read it.
VOTE_RULES = (("extract", "last_line"), ("normalize", "text"))
_BOOLEANS = {"true": True, "false": False}
_SCORES = "_scores"


def scores_name(join: str) -> str:
    """The name of the source that holds the classify call of the Router ``join``."""

    return f"{join}{_SCORES}"


def classify_fingerprint(source: Source) -> list[object] | None:
    """The ``[path, params]`` the Engine records for the classify call in ``source``, or None when
    ``source`` holds no classify call (C18 Budget).

    INVARIANT: the Engine adds the ``binding`` of the Router to the record; the call in the url4 has
    no param, so the name of its source is what tells the Router.
    """

    call = source.value
    if source.name is None or not isinstance(call, RelExpr) or call.path != CLASSIFY_ROUTE:
        return None
    return [CLASSIFY_ROUTE, [[OPERATION_BINDING_PARAM, source.name.removesuffix(_SCORES)]]]


def model_ref(model: Model) -> dict[str, Any]:
    """A Model as ``D`` holds it: the route, the prompt and the params as call text."""

    return {
        "model": model.model.removeprefix("/"),
        "prompt": model.prompt,
        "params": dict(resolved_params(model.params)),
    }


def definition(router: Router, operators: _OperatorCatalog | None = None) -> dict[str, Any]:
    """The canonical C2 definition of a supported standalone Router.

    ``operators`` is the compiler's catalog, which a Vote synthesizer's record pins.
    """

    candidates = []
    for label, model, description in router.candidates:
        candidate: dict[str, Any] = {"label": label, "model": model_ref(model)}
        if description is not None:
            candidate["description"] = description
        candidates.append(candidate)
    return {
        "classifier": _classifier(router),
        "policy": {
            "type": POLICY_TYPE,
            "version": 1,
            "match": router.policy.match,
            "select": router.select,
        },
        "candidates": candidates,
        "default": None if router.default is None else model_ref(router.default),
        "synthesizer": _synthesizer(router, operators),
        "quorum": router.quorum,
    }


def _synthesizer(router: Router, operators: _OperatorCatalog | None) -> dict[str, Any] | None:
    synthesis = router.synthesizer
    if synthesis is None:
        return None
    if isinstance(synthesis, Model):
        return {"kind": "model", "model": model_ref(synthesis)}
    # WHY lazy: the Vote compiler imports this module's VOTE_RULES at load.
    from screamingface._evaluation.router_vote_compile import vote_record

    return vote_record(synthesis, operators)


def _classifier(router: Router) -> dict[str, Any]:
    from screamingface._surface.router import ScoringClassifier
    from screamingface._surface.selectors import LLMClassifier

    classifier = router.classifier
    if isinstance(classifier, ScoringClassifier):
        scoring: dict[str, Any] = {
            "source": "scoring",
            "model": classifier.classifier.removeprefix("/"),
            "contract": SCORES_CONTRACT,
            "input": "text" if classifier.instructions is None else "choice",
        }
        if classifier.instructions is not None:
            scoring["instructions"] = classifier.instructions
        return scoring
    if isinstance(classifier, LLMClassifier):
        return {
            "source": "llm",
            "model": model_ref(classifier.model),
            "labels": list(classifier.labels),
            "prompt": classifier.prompt,
            "multi": classifier.multi,
        }
    return {"source": "regex", "rules": classifier._spec()["rules"], "multi": classifier.multi}


def rebuilt_router(definition: Mapping[str, Any], name: str) -> Router:
    """The standalone ``sf.Router`` a checked ``D`` and its node name describe."""

    from screamingface._surface.router import Router, RoutingPolicy

    candidates: dict[str, dict[str, Any]] = {}
    for candidate in definition["candidates"]:
        record: dict[str, Any] = {"model": _model(candidate["model"])}
        if "description" in candidate:
            record["description"] = candidate["description"]
        candidates[candidate["label"]] = record
    default = definition["default"]
    synthesis = definition["synthesizer"]
    return Router(
        classifier=_rebuilt_classifier(definition["classifier"]),
        policy=RoutingPolicy(match=definition["policy"]["match"]),
        select=definition["policy"]["select"],
        candidates=candidates,
        synthesizer=_rebuilt_synthesizer(synthesis),
        quorum=definition["quorum"],
        default=None if default is None else _model(default),
        name=name,
    )


def _rebuilt_synthesizer(value: Mapping[str, Any] | None) -> Any:
    """A checked synthesizer record as the Router holds it.

    INVARIANT (Q-E): a Vote keeps ``D``'s exact pinned ids (rule 4 admits only argless steps of
    the slice), so the rebuilt Router pins what ``D`` pins and recompiles to the same bytes.
    """

    from screamingface._surface.steps import Vote

    if value is None:
        return None
    if value["kind"] == "vote":
        return Vote(over=value["extract"]["op"], normalize=value["normalize"]["op"])
    return _model(value["model"])


def _rebuilt_classifier(value: Mapping[str, Any]) -> Any:
    from screamingface._surface.router import ScoringClassifier
    from screamingface._surface.selectors import LLMClassifier, RegexClassifier

    if value["source"] == "scoring":
        return ScoringClassifier(value["model"], instructions=value.get("instructions"))
    multi = value["multi"]
    if value["source"] == "regex":
        return RegexClassifier(
            [
                (rule["label"], rule["pattern"], {"ignore_case": rule.get("ignore_case", False)})
                for rule in value["rules"]
            ],
            multi=multi,
        )
    model = value["model"]
    # WHY every param, the reply cap too: LLMClassifier keeps one merged Model, so the cap D wrote
    # rebuilds the author's value; a cap dropped because it equals the default (16.0 == 16) would
    # come back as the default and be written "16", not "16.0".
    return LLMClassifier(
        model["model"],
        labels=value["labels"],
        prompt=value["prompt"],
        params=_params(model) or None,
        multi=multi,
    )


def _model(value: Mapping[str, Any]) -> Model:
    return Model(value["model"], prompt=value["prompt"], params=_params(value) or None)


def _params(value: Mapping[str, Any]) -> dict[str, str | int | float | bool]:
    return {key: _param(text) for key, text in value["params"].items()}


def _param(text: str) -> str | int | float | bool:
    """The scalar ``D`` wrote as ``text``, or ``text`` itself when no other scalar writes it.

    INVARIANT (rule 6): ``resolved_params`` writes the result as ``text`` again, so the rebuilt
    Router recompiles byte for byte: ``"64"`` reads as 64, while ``"1e2"``, ``"1.00"`` and
    ``"-0"`` stay text, because 100.0, 1.0 and 0 are written differently. A float that is not
    finite stays text too: a Model param refuses it, and ``"nan"`` is a text an author may write.
    """

    if text in _BOOLEANS:
        return _BOOLEANS[text]
    for read in (int, float):
        try:
            value = read(text)
        except ValueError:
            continue
        if isinstance(value, float) and not math.isfinite(value):
            continue
        if _scalar(value) == text:
            return value
    return text


__all__: list[str] = []

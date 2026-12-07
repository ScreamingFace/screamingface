"""Routed answers: a routing profile's (``RoutedAnswer``) and a sf.Router's (``RouterAnswer``).

FEATURE (BYOM routing pilot): a routing profile on the Engine binds one classifier and one chat
model per label. ``Client.route_answer`` sends it one question; the Engine classifies the
question, takes the one label with the highest score and asks that label's model once.

INVARIANT: the scores keep the classifier's order, and ``selected_label`` is the one label that
holds the highest score; the SDK refuses a result where it is not.

FEATURE (C13, Unit 6): ``Client.route_answer(router, question)`` runs an authored sf.Router on
one question and returns ``RouterAnswer``. INVARIANT: every field comes from the Router's own
record of the decision, never from the authored Router.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from screamingface.classification import LabelScore


@dataclass(frozen=True)
class RoutedAnswer:
    """The selected model's answer to one question, with how it was selected.

    ``revision`` identifies the profile's exact classifier and branches (``sha256:<64 hex>``);
    ``classifier`` is the classifier's model ID and ``scores`` its labels and scores.
    e.g. ``RoutedAnswer(profile="expert_router_v1", ..., selected_label="code",
    selected_model="byom_<id>/code", answer="...")``.
    """

    profile: str
    revision: str
    policy: str
    contract: str
    classifier: str
    scores: tuple[LabelScore, ...]
    selected_label: str
    selected_model: str
    answer: str


@dataclass(frozen=True)
class RouterScoreEvidence:
    """A scoring classifier's scores: ``model`` read the question under ``contract``."""

    model: str
    contract: str
    scores: tuple[LabelScore, ...]


@dataclass(frozen=True)
class RouterSelectorEvidence:
    """A selector's reading: the ``labels`` it named, the ``unknown`` ones, and how it parsed."""

    source: Literal["llm", "regex"]
    labels: tuple[str, ...]
    unknown: tuple[str, ...]
    parse: Literal["ok", "no_match", "unrecognized", "unparsed"]


@dataclass(frozen=True)
class RouterDecisionPolicy:
    """The Router's policy: how labels match, and how many candidates it selects."""

    match: Literal["best", "exact"]
    select: Literal["one", "all"]


@dataclass(frozen=True)
class RouterQuorum:
    """A subset's quorum: the ``floor`` of answers needed, the candidates ``selected`` and those
    that ``answered``."""

    floor: int
    selected: int
    answered: int


@dataclass(frozen=True)
class RouterSynthesis:
    """How a subset's answers were combined into one, and whether that answered."""

    kind: Literal["model", "vote"]
    status: Literal["answered", "abstained"]
    reason: str | None


@dataclass(frozen=True)
class RouterAnswer:
    """A sf.Router's answer to one question, with how it was routed.

    ``route`` says whether selected candidates (``selected``: label and Model pairs), the
    default Model, or nothing answered; ``selected_model`` names the one Model that answered a
    single-select route. ``run_id`` is the registered Run's ID, or None for a call that
    registered no Run (the inline call, C13).

    FEATURE (C13): an inline call with ``capture=True`` reports the frozen copy the Engine
    sealed: ``pinned_cache`` (None when opening it failed), ``capture_status`` and, for a
    ``"partial"`` copy, its sorted ``capture_partial_reasons``. A replay with ``pinned_cache=``
    echoes the copy the Engine attested, with no status. Otherwise all three stay empty.
    e.g. ``RouterAnswer(status="answered", answer="...", route="selected",
    selected=(("code", "provider/code"),), selected_model="provider/code", ...)``.
    """

    status: Literal["answered", "abstained"]
    answer: str | None
    abstain_reason: str | None
    route: Literal["selected", "default", "none"]
    selected: tuple[tuple[str, str], ...]
    selected_model: str | None
    evidence: RouterScoreEvidence | RouterSelectorEvidence
    policy: RouterDecisionPolicy
    reason: Literal[
        "unique_max",
        "exact",
        "tie",
        "empty",
        "unknown_only",
        "unknown_selected",
        "multiple_selected",
    ]
    quorum: RouterQuorum | None
    synthesis: RouterSynthesis | None
    revision: str
    revision_scheme: str
    run_id: str | None
    pinned_cache: str | None = None
    capture_status: Literal["complete", "partial"] | None = None
    capture_partial_reasons: tuple[str, ...] = ()


__all__ = [
    "RoutedAnswer",
    "RouterAnswer",
    "RouterDecisionPolicy",
    "RouterQuorum",
    "RouterScoreEvidence",
    "RouterSelectorEvidence",
    "RouterSynthesis",
]

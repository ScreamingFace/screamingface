"""``Router``: per Case, a classifier picks one candidate Model, and only that Model answers.

FEATURE: ``sf.Router(*, classifier, policy, select, candidates, synthesizer=None, quorum=None,
default=None, name=None)`` with ``sf.ScoringClassifier`` and ``sf.RoutingPolicy`` (Unit 6, C1).
The classifier is a hosted scoring classifier (``match="best"``: the top-scoring label wins) or
a selector (``sf.LLMClassifier`` or ``sf.RegexClassifier``, ``match="exact"``: the label it names
wins). Construction makes no I/O, copies and freezes its inputs, and checks each argument in
signature order, then the cross-field rules. This SDK compiles ``select="one"`` at the root only.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, ClassVar, Literal

from screamingface._surface.prepared import PreparedRouterDefinition
from screamingface._surface.selectors import MAX_SELECTOR_LABELS, LLMClassifier, RegexClassifier
from screamingface._surface.source_positions import source_refused
from screamingface._surface.steps import SimilarityVote, Vote
from screamingface.blocks import Extract
from screamingface.model import Model
from screamingface.recipe import Recipe, _name
from screamingface.reducer import BENCHMARK_EXTRACT, _op_name

# C16 bounds. WHY 32 candidates: one authoring limit with the selector labels a Router reads.
MAX_CANDIDATES = MAX_SELECTOR_LABELS
MAX_LABEL_BYTES = 64
MAX_DESCRIPTION_CHARS = 1_024
MAX_INSTRUCTIONS_CHARS = 4_096
DEFAULT_NAME = "router"
_CANDIDATE_KEYS = frozenset({"model", "description"})

type Classifier = ScoringClassifier | LLMClassifier | RegexClassifier
# One candidate: its label, its Model and its description, in author order.
type RouterCandidate = tuple[str, Model, str | None]


def _has_control(text: str) -> bool:
    return any(unicodedata.category(char).startswith("C") for char in text)


def _utf8(text: str, label: str) -> str:
    """``text`` when it is valid UTF-8; a lone surrogate is refused by the field's name."""

    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        # WHY: Python keeps a lone surrogate in a str, but the Engine's JSON reader refuses it.
        raise ValueError(f"{label} must be valid UTF-8 text") from None
    return text


@dataclass(frozen=True, slots=True, init=False)
class ScoringClassifier:
    """A hosted classifier that scores every candidate label; the top score picks the candidate.

    ``classifier`` is its model route. With ``instructions``, it chooses among the candidates'
    descriptions (each candidate then needs one); without, it scores its own fixed labels (no
    candidate has a description). The classifier's own metadata says which input it accepts.
    """

    classifier: str
    instructions: str | None

    def __init__(self, classifier: str, *, instructions: str | None = None) -> None:
        if not isinstance(classifier, str):
            raise TypeError("sf.ScoringClassifier classifier must be a model route string")
        route = classifier.strip()
        if not route:
            raise ValueError("sf.ScoringClassifier classifier must not be empty")
        if _has_control(route):
            raise ValueError("sf.ScoringClassifier classifier must not contain control characters")
        object.__setattr__(self, "classifier", route)
        object.__setattr__(self, "instructions", _instructions(instructions))

    __hash__: ClassVar[Any] = None


def _instructions(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError("sf.ScoringClassifier instructions= must be a string or None")
    if not value.strip() or len(value) > MAX_INSTRUCTIONS_CHARS:
        raise ValueError(
            f"sf.ScoringClassifier instructions= must be 1 to {MAX_INSTRUCTIONS_CHARS} "
            "characters and not blank"
        )
    return _utf8(value, "sf.ScoringClassifier instructions=")


@dataclass(frozen=True, slots=True, init=False)
class RoutingPolicy:
    """How the classifier's evidence picks a candidate: ``"best"`` scores, ``"exact"`` labels."""

    match: Literal["best", "exact"]

    def __init__(self, *, match: Literal["best", "exact"]) -> None:
        if not isinstance(match, str):
            raise TypeError('sf.RoutingPolicy match= must be "best" or "exact"')
        if match not in ("best", "exact"):
            raise ValueError(f'sf.RoutingPolicy match= must be "best" or "exact", not {match!r}')
        object.__setattr__(self, "match", match)

    __hash__: ClassVar[Any] = None


@dataclass(frozen=True, slots=True, init=False)
class Router(Recipe):
    """Ask ``classifier`` which candidate fits the Case; only that candidate's Model answers.

    ``candidates`` maps each label to ``{"model": route or sf.Model, "description": text}``, in
    the order the report shows them. ``default`` answers when no candidate is selected; left
    out, the Case abstains. With ``select="all", quorum="all"``, an authored default runs only when
    DECIDE takes the default outcome; selected members still go to ``synthesizer``. ``name``
    defaults to ``"router"``.
    """

    classifier: Classifier
    policy: RoutingPolicy
    select: Literal["one", "all"]
    candidates: tuple[RouterCandidate, ...]
    synthesizer: Model | Vote | None
    quorum: int | Literal["all"] | None
    default: Model | None
    name: str
    optional: bool
    # INVARIANT: set only by `with_prepared_definition`, to a value whose revision this Router's
    # definition had when bound; compared, so a bound Router never equals its unbound original.
    _prepared: PreparedRouterDefinition | None = field(repr=False)

    def __init__(  # noqa: PLR0913 - the C1 keyword surface
        self,
        *,
        classifier: Classifier,
        policy: RoutingPolicy,
        select: Literal["one", "all"],
        candidates: Mapping[str, Mapping[str, object]],
        synthesizer: str | Model | Vote | None = None,
        quorum: int | Literal["all"] | None = None,
        default: str | Model | None = None,
        name: str | None = None,
    ) -> None:
        if not isinstance(classifier, ScoringClassifier | LLMClassifier | RegexClassifier):
            raise TypeError(
                "sf.Router classifier= must be a sf.ScoringClassifier, sf.LLMClassifier or "
                "sf.RegexClassifier"
            )
        if not isinstance(policy, RoutingPolicy):
            raise TypeError("sf.Router policy= must be a sf.RoutingPolicy")
        set_ = object.__setattr__
        set_(self, "classifier", classifier)
        set_(self, "policy", policy)
        set_(self, "select", _select(select))
        set_(self, "candidates", _candidates(candidates, scoring=_is_scoring(classifier)))
        set_(self, "synthesizer", _synthesizer(synthesizer))
        set_(self, "quorum", _quorum(quorum, len(self.candidates)))
        set_(self, "default", None if default is None else _role_model(default, "default="))
        set_(self, "name", DEFAULT_NAME if name is None else _name(name, "router name"))
        set_(self, "optional", False)
        set_(self, "_prepared", None)
        _check_rules(self)

    def with_prepared_definition(self, ref: PreparedRouterDefinition) -> Router:
        """This Router, sending its definition by the reference ``ref`` holds.

        ``ref`` comes from ``Client.prepare_router_definition`` for a Router with this
        definition; the Models stay as authored. Nothing is sent. A Router whose
        ``synthesizer`` is a ``sf.Vote`` is checked when it is submitted, since its definition
        pins the Engine's operator catalog; any other Router is checked here.
        """

        # WHY lazy: the check reads the compiled definition, which the evaluation layer owns.
        from screamingface._evaluation.router_prepare import bound_router

        return bound_router(self, ref)

    @property
    def _recipe_marker(self) -> None:
        return None

    __hash__: ClassVar[Any] = None


def _is_scoring(classifier: object) -> bool:
    return isinstance(classifier, ScoringClassifier)


def _select(value: object) -> Literal["one", "all"]:
    if not isinstance(value, str):
        raise TypeError('sf.Router select= must be "one" or "all"')
    if value == "one":
        return "one"
    if value == "all":
        return "all"
    raise ValueError(f'sf.Router select= must be "one" or "all", not {value!r}')


def _candidates(value: object, *, scoring: bool) -> tuple[RouterCandidate, ...]:
    if not isinstance(value, Mapping):
        raise TypeError("sf.Router candidates= must be a mapping of label to candidate")
    if not 1 <= len(value) <= MAX_CANDIDATES:
        raise ValueError(f"sf.Router candidates= takes 1 to {MAX_CANDIDATES} candidates")
    # WHY a tuple copy: the author's mapping may change later; the Router keeps author order.
    return tuple(_candidate(label, record, scoring=scoring) for label, record in value.items())


def _candidate(label: object, record: object, *, scoring: bool) -> RouterCandidate:
    if not isinstance(label, str):
        raise TypeError("sf.Router candidate labels must be strings")
    owner = f"sf.Router candidate {label!r}"
    if scoring:
        _scoring_label(owner, label)
    model, description = _record(owner, record)
    return label, _role_model(model, f"candidate {label!r} model"), description


def _scoring_label(owner: str, label: str) -> None:
    # INVARIANT (C1): a scoring label is sent as written: never trimmed, folded or normalized.
    # WHY the control check first: a lone surrogate is one (category Cs) and has no UTF-8 size.
    if _has_control(label) or not 1 <= len(label.encode("utf-8")) <= MAX_LABEL_BYTES:
        raise ValueError(
            f"{owner}: a scoring label is 1 to {MAX_LABEL_BYTES} UTF-8 bytes with no control "
            "characters"
        )


def _record(owner: str, record: object) -> tuple[str | Model, str | None]:
    """A candidate's ``{"model": ..., "description": ...}``: types first, then the values."""

    if not isinstance(record, Mapping):
        raise TypeError(f'{owner} must be a mapping with "model" and an optional "description"')
    model = record.get("model")
    if "model" in record and not isinstance(model, str | Model):
        raise TypeError(f"{owner} model must be a model route or a sf.Model")
    description = record.get("description")
    if "description" in record and not isinstance(description, str):
        raise TypeError(f"{owner} description must be a string")
    if "model" not in record:
        raise ValueError(f'{owner} is missing "model"')
    extra = sorted(str(key) for key in record if key not in _CANDIDATE_KEYS)
    if extra:
        raise ValueError(f'{owner} takes only "model" and "description", not {extra}')
    if description is not None and not 1 <= len(description) <= MAX_DESCRIPTION_CHARS:
        raise ValueError(f"{owner} description must be 1 to {MAX_DESCRIPTION_CHARS} characters")
    if description is not None:
        _utf8(description, f"{owner} description")
    assert isinstance(model, str | Model)  # checked above
    return model, description


def _role_model(value: object, role: str) -> Model:
    """A candidate, default or synthesizer Model: its label or role is its identity."""

    if not isinstance(value, str | Model):
        raise TypeError(f"sf.Router {role} must be a model route or a sf.Model")
    model = Model(value) if isinstance(value, str) else value
    if model.optional:
        raise ValueError(f"sf.Router {role} takes no optional=True Model")
    if model._sample_id is not None:
        raise ValueError(f"sf.Router {role} takes no Model with an explicit name=")
    if model.context is not None:
        raise ValueError(source_refused(f"sf.Router {role}"))  # PD37, spec D16.3
    return model


def _synthesizer(value: object) -> Model | Vote | None:
    if value is None:
        return None
    if isinstance(value, SimilarityVote):  # ST-S18 (owner decision Q30): follow-up F6
        raise TypeError(
            "sf.Router synthesizer= does not take a sf.SimilarityVote in this version: use "
            "sf.Vote, a model route or a sf.Model"
        )
    if isinstance(value, Vote):
        over = value.over.rule if isinstance(value.over, Extract) else value.over
        if value.weights is not None or _op_name(str(over)) == BENCHMARK_EXTRACT:
            raise ValueError(
                'sf.Router synthesizer= takes a sf.Vote with no weights= and no over="benchmark"'
            )
        return value
    if not isinstance(value, str | Model):
        raise TypeError("sf.Router synthesizer= must be a model route, a sf.Model or a sf.Vote")
    return _role_model(value, "synthesizer=")


def _quorum(value: object, count: int) -> int | Literal["all"] | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, str | int):
        raise TypeError('sf.Router quorum= must be "all" or a number of candidates')
    if isinstance(value, str):
        if value != "all":
            raise ValueError(f'sf.Router quorum= must be "all" or a number, not {value!r}')
        return "all"
    if not 1 <= value <= count:
        raise ValueError(f"sf.Router quorum= must be from 1 to {count}, the candidate count")
    return value


def _check_rules(router: Router) -> None:
    """The C1 cross-field rules, in order."""

    classifier, labels = router.classifier, [label for label, _, _ in router.candidates]
    if isinstance(classifier, ScoringClassifier):
        described = [description is not None for _, _, description in router.candidates]
        if classifier.instructions is not None and not all(described):
            raise ValueError(
                "sf.Router candidates= of a sf.ScoringClassifier with instructions= each need a "
                "description"
            )
        if classifier.instructions is None and any(described):
            raise ValueError(
                "sf.Router candidates= of a sf.ScoringClassifier without instructions= take no "
                "description"
            )
    elif set(labels) != set(classifier.labels):
        raise ValueError(
            f"sf.Router candidates= must be the selector's labels {list(classifier.labels)}, "
            f"not {labels}"
        )
    _check_policy(router)
    _check_select(router)


def _check_policy(router: Router) -> None:
    scoring = isinstance(router.classifier, ScoringClassifier)
    if router.policy.match == "best" and not scoring:
        raise ValueError('sf.Router policy match="best" reads a sf.ScoringClassifier')
    if router.policy.match == "exact" and scoring:
        raise ValueError(
            'sf.Router policy match="exact" reads a sf.LLMClassifier or a sf.RegexClassifier'
        )
    if router.policy.match == "best" and router.select == "all":
        raise ValueError('sf.Router policy match="best" selects one candidate: use select="one"')


def _check_select(router: Router) -> None:
    has_both = router.synthesizer is not None and router.quorum is not None
    if router.select == "one" and (router.synthesizer is not None or router.quorum is not None):
        raise ValueError('sf.Router select="one" takes no synthesizer= and no quorum=')
    if router.select == "all" and not has_both:
        raise ValueError('sf.Router select="all" needs both synthesizer= and quorum=')


__all__ = ["Router", "RoutingPolicy", "ScoringClassifier"]

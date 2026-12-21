"""The SIMILARITY_SPEC of a similarity call: parse it and check its contract (OME-2183 unit 3).

FEATURE: OME-2183 similarity vote, unit 3 (similarity-route): the route reads the spec that names
the embedding model, the members, and the extract and normalize steps of their texts.
STORY: as the Engine, I read one similarity spec and the voters it names, so that the embedding
route and the combine call use the same members and texts.

INVARIANT: pure. The module imports only the standard library, the combine ports and the
combine spec (`StepSpec`) and pydantic's `ValidationError` (the error of that model). A failure
message names the rule and never a value.
WHY a module apart from `combine/similarity.py` (plan unit 3 named that file):
`combine/similarity.py` is the result leaf that `world/similarity_matrix.py` imports, and it imports
only the standard library and the ports; the spec parser needs `combine/spec.py` and pydantic, so it
stays out of that leaf.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from pydantic import ValidationError

from screamingface_engine.combine.ports import SpecInvalid, loads_bounded
from screamingface_engine.combine.spec import StepSpec

SIMILARITY_SPEC_SCHEMA = "screamingface.similarity-spec.v1"
_KEYS = frozenset({"schema", "model", "members", "extract", "normalize"})
_MEMBER = re.compile(r"member_[1-9][0-9]*")
_MAX_MODEL_CHARS = 256


@dataclass(frozen=True, slots=True)
class SimilaritySpec:
    """One parsed SIMILARITY_SPEC (contracts C1): the embedding model, the members in author order,
    the extract step and the optional normalize step of each member text."""

    model: str
    members: tuple[str, ...]
    extract: StepSpec
    normalize: StepSpec | None


def _model(model: object) -> str:
    if (
        not isinstance(model, str)
        or not 1 <= len(model) <= _MAX_MODEL_CHARS
        or not model.isprintable()
        or model.strip() != model
    ):
        raise SpecInvalid("similarity spec model must be a printable text of 1 to 256 characters")
    return model


def _members(members: object) -> list[str]:
    if (
        not isinstance(members, list)
        or not members
        or not all(isinstance(name, str) and _MEMBER.fullmatch(name) for name in members)
        or len(set(members)) != len(members)
    ):
        raise SpecInvalid("similarity spec members must be unique member_N names")
    return members


def parse_similarity_spec(intent: str) -> SimilaritySpec:
    """Parse the similarity intent; a failure never repeats a value from the text."""
    try:
        decoded = loads_bounded(intent, unique_keys=True)
    except ValueError as exc:
        raise SpecInvalid("similarity spec is not valid JSON") from exc
    if not isinstance(decoded, dict) or set(decoded) != _KEYS:
        raise SpecInvalid("similarity spec has the wrong keys")
    if decoded["schema"] != SIMILARITY_SPEC_SCHEMA:
        raise SpecInvalid("similarity spec has the wrong schema id")
    model = _model(decoded["model"])
    members = _members(decoded["members"])
    try:
        extract = StepSpec.model_validate(decoded["extract"])
    except ValidationError:
        raise SpecInvalid("similarity spec extract is invalid") from None
    normalize = None
    if decoded["normalize"] is not None:
        try:
            normalize = StepSpec.model_validate(decoded["normalize"])
        except ValidationError:
            raise SpecInvalid("similarity spec normalize is invalid") from None
    return SimilaritySpec(model, tuple(members), extract, normalize)


__all__ = ["SIMILARITY_SPEC_SCHEMA", "SimilaritySpec", "parse_similarity_spec"]

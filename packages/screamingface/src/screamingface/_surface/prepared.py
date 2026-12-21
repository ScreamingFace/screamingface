"""The two prepared Router input values: what a verified C14 receipt proves, and nothing more.

FEATURE: Unit 6 prepared Router inputs (C14). ``client.prepare_router_definition(router)``
returns a ``PreparedRouterDefinition``; ``client.prepare_router_question(text)`` returns a
``PreparedRouterQuestion``. ``router.with_prepared_definition(value)`` sends that Router's
definition by reference; ``client.route_answer(router, value)`` sends that question by reference.
STORY: as a researcher, I hold a typed value that says which input the Engine stored, how large it
is and until when, and I pass it where the text would go.
INVARIANT: a value is minted only from a receipt the SDK verified; there is no public constructor
and no way to build one from a raw reference. Only ``{contract, kind, sha256}`` ever reach URL4;
the size, the expiry, the revision and the question's code points stay here.
INVARIANT: a question value keeps the question's code-point count (C17), never its text.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, NoReturn

INPUT_REF_CONTRACT = "router-input-ref-v1"
type InputKind = Literal["definition", "question"]


@dataclass(frozen=True, slots=True, init=False)
class PreparedRouterDefinition:
    """A Router definition the Engine stored, from ``Client.prepare_router_definition``.

    ``sha256`` is the digest of the stored canonical definition bytes, ``size_bytes`` their
    length and ``expires_at`` (UTC) when the Engine stops holding them. ``revision`` is the
    definition's C3 revision: ``router.with_prepared_definition`` takes this value only for a
    Router with that revision.
    """

    sha256: str
    size_bytes: int
    expires_at: datetime
    revision: str

    def __init__(self) -> NoReturn:
        raise TypeError(
            "sf.PreparedRouterDefinition values come from Client.prepare_router_definition; "
            "they are not constructed"
        )


@dataclass(frozen=True, slots=True, init=False)
class PreparedRouterQuestion:
    """A question the Engine stored, from ``Client.prepare_router_question``.

    ``sha256`` is the digest of the stored UTF-8 bytes, ``size_bytes`` their length and
    ``expires_at`` (UTC) when the Engine stops holding them. Pass it to
    ``Client.route_answer(router, value)`` in place of the text.
    """

    sha256: str
    size_bytes: int
    expires_at: datetime
    # WHY kept: the classifier fit (C17) measures the question in code points, which its byte
    # count cannot give (``é`` and ``ab`` both take 2 bytes); the text itself is never kept.
    _code_points: int = field(repr=False)

    def __init__(self) -> NoReturn:
        raise TypeError(
            "sf.PreparedRouterQuestion values come from Client.prepare_router_question; "
            "they are not constructed"
        )


def mint_definition(
    sha256: str, size_bytes: int, expires_at: datetime, revision: str
) -> PreparedRouterDefinition:
    """The value a verified definition receipt proves (private: only preparation calls it)."""

    value = object.__new__(PreparedRouterDefinition)
    _set(value, sha256=sha256, size_bytes=size_bytes, expires_at=expires_at, revision=revision)
    return value


def mint_question(
    sha256: str, size_bytes: int, expires_at: datetime, code_points: int
) -> PreparedRouterQuestion:
    """The value a verified question receipt proves (private: only preparation calls it)."""

    value = object.__new__(PreparedRouterQuestion)
    _set(value, sha256=sha256, size_bytes=size_bytes, expires_at=expires_at)
    _set(value, _code_points=code_points)
    return value


def input_ref(
    kind: InputKind, value: PreparedRouterDefinition | PreparedRouterQuestion
) -> dict[str, str]:
    """The closed ``{contract, kind, sha256}`` reference: the only part of a value URL4 carries."""

    return {"contract": INPUT_REF_CONTRACT, "kind": kind, "sha256": value.sha256}


def code_points(value: PreparedRouterQuestion) -> int:
    """The prepared question's length in code points, as measured when it was prepared."""

    return value._code_points


def _set(value: object, **fields: object) -> None:
    for name, item in fields.items():
        object.__setattr__(value, name, item)


__all__ = [
    "INPUT_REF_CONTRACT",
    "PreparedRouterDefinition",
    "PreparedRouterQuestion",
    "code_points",
    "input_ref",
    "mint_definition",
    "mint_question",
]

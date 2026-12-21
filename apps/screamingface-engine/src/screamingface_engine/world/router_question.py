"""A prepared Router question: its closed reference, its exact bytes and its one handoff (C3, C14).

FEATURE: Router Recipe extension, Unit 6 prepared question. The sole standalone root
``/ensemble/router/v1/answer(/ensemble/router/v1/input/question()!'<ref>')!'<block>'`` names its
question by digest. The run reads it once through its authority, turns it into the C4 input
document (or that document's failure), and hands it to its one answer invocation.

INVARIANT (C3): 1 to 16,384 raw bytes inclusive, their SHA-256 equal to the reference, then strict
UTF-8. No trim, BOM stripping, newline conversion or normalization; an empty question is
``router_input_invalid``.
INVARIANT (C13): a question the run cannot use is data, the C4 ``failed`` document, so the block's
JOIN publishes one C5 record at phase ``input``.
INVARIANT (C3): the handoff moves empty -> pending -> delivered -> consumed only under the token
of the run that made it; revoke is terminal from any state. Each move is one synchronous step, so
on the run's loop they are serialized. Equal text is a consistency check, never authority.
INVARIANT: at ADMIT a reserved input code is accepted only as the seeded document,
once, for its consumer binding, inside the open seeded scope.
WHY no url4 import: this module is not on the url4 allowlist (`tests/unit/test_url4_executor.py`).
"""

from __future__ import annotations

import contextlib
import hashlib
import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Final, Literal

from screamingface_engine.benchmarks.failure_classes import benchmark_contract_error
from screamingface_engine.router_vocabulary import strict_json
from screamingface_engine.world.router_prepared_input import (
    INPUT_INVALID,
    INPUT_UNAVAILABLE,
    QUESTION_BINDING,
    QUESTION_KIND,
    PreparedInputAuthority,
    PreparedInputError,
    PreparedInputInvalid,
    SourceBinding,
    read_authorized,
)
from screamingface_engine.world.router_steps import compact_json, failed_document

MAX_QUESTION_BYTES: Final = 16_384
"""C3: a prepared question's raw UTF-8 bytes, inclusive."""

_REF_KEYS = frozenset({"contract", "kind", "sha256"})
_DIGEST = re.compile(r"sha256:([0-9a-f]{64})")
# WHY a bound: the closed reference is about 110 characters, so nothing longer is decoded.
_MAX_REF_CHARS = 256
_RESERVED = frozenset({INPUT_UNAVAILABLE, INPUT_INVALID})


def question_digest(text: str) -> str | None:
    """The bare digest of the closed question reference ``text``, else None (C14 receipt types)."""
    raw: object = None
    if len(text) <= _MAX_REF_CHARS:
        with contextlib.suppress(ValueError):
            raw = strict_json(text)
    digest = None
    if (
        isinstance(raw, dict)
        and set(raw) == _REF_KEYS
        and raw["contract"] == "router-input-ref-v1"
        and raw["kind"] == QUESTION_KIND
        and isinstance(raw["sha256"], str)
    ):
        digest = _DIGEST.fullmatch(raw["sha256"])
    return None if digest is None else digest.group(1)


def question_document(data: bytes, digest: str) -> str:
    """The C4 input document of a question's released bytes, once they are proven its own.

    WHY the order: the cap bounds the hash, and the hash proves the bytes before any decode.

    Raises:
        PreparedInputInvalid: empty, over 16,384 bytes, another digest, or not strict UTF-8.
    """

    if not 1 <= len(data) <= MAX_QUESTION_BYTES or hashlib.sha256(data).hexdigest() != digest:
        raise PreparedInputInvalid()
    try:
        text = data.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        raise PreparedInputInvalid() from None
    # INVARIANT: the inline entry's own document for the same text, byte for byte.
    return compact_json({"input": text})


async def read_question(authority: PreparedInputAuthority, digest: str) -> str:
    """The C4 document the question delivers: its input, or its failure (B4-B6).

    A denial, missing or revoked bytes are ``router_input_unavailable`` (permanent); bytes that
    fail `question_document` are ``router_input_invalid`` (permanent); an outage is
    ``router_input_unavailable``, not permanent. Cancellation propagates.
    """

    source = SourceBinding(QUESTION_BINDING, QUESTION_KIND, digest)
    try:
        return question_document(await read_authorized(authority, source), digest)
    except PreparedInputError as refused:
        return failed_document(refused.code, refused.permanent)


class HandoffToken:
    """The unforgeable identity of one run's question-to-answer edge; compared by identity."""

    __slots__ = ()


_State = Literal["empty", "pending", "delivered", "consumed", "revoked"]


class QuestionHandoff:
    """One run's revocable handoff of its verified question document to its one answer (C3).

    WHY one object, not a context variable: every copy of the run's context holds this same
    object, so a revocation reaches each of them.
    """

    __slots__ = ("_document", "_state", "_token")

    def __init__(self, token: HandoffToken) -> None:
        self._token = token
        self._state: _State = "empty"
        self._document: str | None = None

    @property
    def revoked(self) -> bool:
        return self._state == "revoked"

    def reserve(self, token: HandoffToken) -> None:
        """Claim the run's one question read; call it before the read's first await."""
        self._move(token, "empty", "pending")

    def deliver(self, token: HandoffToken, document: str) -> None:
        self._move(token, "pending", "delivered")
        self._document = document

    def consume(self, token: HandoffToken, context: str) -> str:
        """The delivered document, taken once by the run's answer whose context is that document."""
        self._move(token, "delivered", "consumed")
        document, self._document = self._document, None
        if document is None or context != document:
            # INVARIANT: a context that is not the delivered document ends the handoff.
            self.revoke()
            raise benchmark_contract_error("router answer context is not its question's document")
        return document

    def revoke(self) -> None:
        self._state, self._document = "revoked", None

    def _move(self, token: HandoffToken, source: _State, target: _State) -> None:
        if token is not self._token or self._state != source:
            raise benchmark_contract_error("router question handoff is not this run's next step")
        self._state = target


@dataclass(slots=True)
class _Seed:
    handoff: QuestionHandoff
    binding: str
    document: str
    used: bool = False
    closed: bool = False


_seed: ContextVar[_Seed | None] = ContextVar("router_question_seed", default=None)


@contextmanager
def seeded_input(handoff: QuestionHandoff, binding: str, document: str) -> Iterator[None]:
    """Seed ``document`` as the verified input of ``binding``'s ADMIT for this scope (C3)."""
    seed = _Seed(handoff, binding, document)
    token = _seed.set(seed)
    try:
        yield
    finally:
        # INVARIANT: a copy of this context made inside the scope sees a closed seed afterwards.
        seed.closed = True
        _seed.reset(token)


def require_seeded_input(binding: str, context: str, code: str) -> None:
    """ADMIT's check of a carried input failure: a reserved code must be this run's seed.

    Raises:
        ResolutionError: ``benchmark_contract_error``: a reserved code with no open seed, for
            another binding, in another document, or a second time. Nothing is spent then.
    """

    if code not in _RESERVED:
        return
    seed = _seed.get()
    if (
        seed is None
        or seed.used
        or seed.closed
        or seed.handoff.revoked
        or seed.binding != binding
        or seed.document != context
    ):
        raise benchmark_contract_error("router admit input failure is not this run's question")
    seed.used = True


__all__ = [
    "MAX_QUESTION_BYTES",
    "HandoffToken",
    "QuestionHandoff",
    "question_digest",
    "question_document",
    "read_question",
    "require_seeded_input",
    "seeded_input",
]

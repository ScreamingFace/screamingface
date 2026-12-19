"""The point-in-time authority over a run's prepared Router definitions (C2, C14).

FEATURE: Router Recipe extension, Unit 6 prepared definition. STORY: as the Engine resolving a
prepared run, every binding is authorized before any byte is read, a read is shared only within
one authorized generation, and a denial, revocation or broken authority reply releases nothing.

INVARIANT: the complete definition tuple is authorized, sorted by binding, before any read.
INVARIANT: the authority's reply is the ordered bijection of the request; anything else is the
authority failing, which is an outage that reads nothing.
INVARIANT: one digest under two generations fails closed before any read; a group is read once.
INVARIANT: every frozen row is verified with #2420's own rule, one row per binding.
"""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any

import pytest
from router_support import choice_definition, fixed_definition

from screamingface_engine.router_definition import canonical, definition_revision
from screamingface_engine.world.router_prepared_input import (
    QUESTION_BINDING,
    BoundSource,
    PreparedInputInvalid,
    PreparedInputOutage,
    PreparedInputUnavailable,
    SourceBinding,
    resolve_authorized_definitions,
)

Reply = Callable[[tuple[BoundSource, ...]], Any]


@dataclass
class _Authority:
    """An in-memory C2 authority: grants, generations, revocation and the recheck at read."""

    rows: dict[str, bytes | bytearray] = field(default_factory=dict)
    generation: dict[str, str] = field(default_factory=dict)
    denied: set[str] = field(default_factory=set)
    revoked: set[str] = field(default_factory=set)
    reply: Reply | None = None
    outage: str | None = None
    authorized: list[tuple[SourceBinding, ...]] = field(default_factory=list)
    reads: list[tuple[BoundSource, ...]] = field(default_factory=list)
    issued: tuple[BoundSource, ...] = ()
    gate: asyncio.Event | None = None
    # The bindings revoked once authorization has answered, before any read.
    revoke_after_authorize: set[str] = field(default_factory=set)

    def put(self, definition: dict[str, Any]) -> str:
        data = canonical(definition)
        digest = hashlib.sha256(data).hexdigest()
        self.rows[digest] = data
        return "sha256:" + digest

    async def authorize(self, refs: tuple[SourceBinding, ...]) -> tuple[BoundSource, ...]:
        self.authorized.append(refs)
        if self.gate is not None:
            await self.gate.wait()
        if self.outage == "authorize":
            raise PreparedInputOutage()
        if any(ref.binding in self.denied for ref in refs):
            raise PreparedInputUnavailable()
        self.issued = tuple(
            BoundSource(ref, self.generation.get(ref.binding, "g1"), object()) for ref in refs
        )
        self.revoked |= self.revoke_after_authorize
        return self.reply(self.issued) if self.reply is not None else self.issued

    async def read_verified(self, group: tuple[BoundSource, ...]) -> bytes | None:
        self.reads.append(group)
        if self.outage == "read":
            raise PreparedInputOutage()
        # INVARIANT (C2): the read rechecks every binding and proof against current authority.
        if any(source.source.binding in self.revoked for source in group):
            return None
        if any(all(source is not issued for issued in self.issued) for source in group):
            return None
        stored = self.rows.get(group[0].source.sha256)
        return None if stored is None else bytes(stored)


def _row(binding: str, definition: dict[str, Any]) -> tuple[str, bytes, str]:
    digest = "sha256:" + hashlib.sha256(canonical(definition)).hexdigest()
    return digest, canonical(definition), definition_revision(definition)


async def _resolved(authority: _Authority, references: dict[str, str]) -> dict[str, Any]:
    found = await resolve_authorized_definitions(authority, references)
    return {
        binding: (row.binding, row.sha256, row.canonical, row.revision)
        for binding, row in found.items()
    }


# --- authorize all, read once per generation -----------------------------------------------------


@pytest.mark.asyncio
async def test_two_bindings_of_one_generation_share_one_read_and_freeze_two_rows() -> None:
    authority, definition = _Authority(), fixed_definition()
    digest = authority.put(definition)

    found = await _resolved(authority, {"router_2": digest, "router_1": digest})

    bare = digest.removeprefix("sha256:")
    assert authority.authorized == [
        (
            SourceBinding("router_1", "definition", bare),
            SourceBinding("router_2", "definition", bare),
        )
    ]
    # INVARIANT: the group is the authority's own issued sources, every proof passed.
    assert len(authority.reads) == 1
    assert all(a is b for a, b in zip(authority.reads[0], authority.issued, strict=True))
    expected = _row("router_1", definition)
    assert found == {"router_1": ("router_1", *expected), "router_2": ("router_2", *expected)}
    assert list(found) == ["router_1", "router_2"]


@pytest.mark.asyncio
async def test_distinct_definitions_are_authorized_together_then_read_once_each() -> None:
    authority = _Authority()
    first, second = authority.put(fixed_definition()), authority.put(choice_definition())

    found = await _resolved(authority, {"router_3": second, "router_1": first})

    assert len(authority.authorized) == 1
    assert [ref.binding for ref in authority.authorized[0]] == ["router_1", "router_3"]
    assert [[source.source.binding for source in group] for group in authority.reads] == [
        ["router_1"],
        ["router_3"],
    ]
    assert found["router_3"][1:] == _row("router_3", choice_definition())


@pytest.mark.asyncio
async def test_no_reference_opens_no_authority() -> None:
    authority = _Authority()
    assert await _resolved(authority, {}) == {}
    assert (authority.authorized, authority.reads) == ([], [])


@pytest.mark.asyncio
async def test_a_malformed_reference_authorizes_nothing() -> None:
    authority = _Authority()
    with pytest.raises(ValueError, match="sha256"):
        await _resolved(authority, {"router_1": "ab" * 32})
    assert authority.authorized == []


# --- denial, revocation and generations release nothing ------------------------------------------


@pytest.mark.asyncio
async def test_a_denied_second_binding_releases_nothing_even_for_a_shared_digest() -> None:
    authority = _Authority(denied={"router_2"})
    digest = authority.put(fixed_definition())

    with pytest.raises(PreparedInputUnavailable) as caught:
        await _resolved(authority, {"router_1": digest, "router_2": digest})

    assert (caught.value.code, caught.value.permanent) == ("router_input_unavailable", True)
    assert authority.reads == []


@pytest.mark.asyncio
async def test_a_binding_revoked_between_authorize_and_read_releases_no_byte() -> None:
    authority = _Authority(revoke_after_authorize={"router_2"})
    digest = authority.put(fixed_definition())

    with pytest.raises(PreparedInputUnavailable):
        await _resolved(authority, {"router_1": digest, "router_2": digest})
    # WHY one read: the group of both bindings is rechecked as a whole, with no dedup bypass.
    assert len(authority.reads) == 1


@pytest.mark.asyncio
async def test_one_digest_under_two_generations_fails_closed_before_any_read() -> None:
    authority = _Authority(generation={"router_2": "g2"})
    digest = authority.put(fixed_definition())

    with pytest.raises(PreparedInputUnavailable):
        await _resolved(authority, {"router_1": digest, "router_2": digest})
    assert authority.reads == []


@pytest.mark.asyncio
async def test_missing_bytes_are_unavailable_and_corrupt_bytes_invalid() -> None:
    authority = _Authority()
    digest = authority.put(fixed_definition())
    bare = digest.removeprefix("sha256:")

    authority.rows[bare] = canonical(fixed_definition()) + b" "
    with pytest.raises(PreparedInputInvalid) as invalid:
        await _resolved(authority, {"router_1": digest})
    assert (invalid.value.code, invalid.value.permanent) == ("router_input_invalid", True)

    del authority.rows[bare]
    with pytest.raises(PreparedInputUnavailable):
        await _resolved(authority, {"router_1": digest})


@pytest.mark.asyncio
@pytest.mark.parametrize("where", ["authorize", "read"])
async def test_an_authority_outage_propagates_as_itself(where: str) -> None:
    authority = _Authority(outage=where)
    digest = authority.put(fixed_definition())

    with pytest.raises(PreparedInputOutage) as caught:
        await _resolved(authority, {"router_1": digest})
    assert (caught.value.code, caught.value.permanent) == ("router_input_unavailable", False)
    assert len(authority.reads) == (1 if where == "read" else 0)


# --- the authority's reply is the exact ordered bijection ----------------------------------------


def _drop(bound: tuple[BoundSource, ...]) -> tuple[BoundSource, ...]:
    return bound[:-1]


def _extra(bound: tuple[BoundSource, ...]) -> tuple[BoundSource, ...]:
    return (*bound, replace(bound[0], source=SourceBinding("router_9", "definition", "cd" * 32)))


def _substituted(bound: tuple[BoundSource, ...]) -> tuple[BoundSource, ...]:
    other = SourceBinding("router_2", "definition", "cd" * 32)
    return (bound[0], replace(bound[1], source=other))


def _reordered(bound: tuple[BoundSource, ...]) -> tuple[BoundSource, ...]:
    return tuple(reversed(bound))


def _not_bound(bound: tuple[BoundSource, ...]) -> tuple[object, ...]:
    return tuple(source.source for source in bound)


@pytest.mark.asyncio
@pytest.mark.parametrize("reply", [_drop, _extra, _substituted, _reordered, _not_bound, list])
async def test_a_reply_that_is_not_the_requested_bijection_is_an_outage(reply: Reply) -> None:
    authority = _Authority(reply=reply)
    first, second = authority.put(fixed_definition()), authority.put(choice_definition())

    with pytest.raises(PreparedInputOutage):
        await _resolved(authority, {"router_1": first, "router_2": second})
    assert authority.reads == []


@pytest.mark.asyncio
async def test_a_proof_the_authority_did_not_issue_reads_nothing() -> None:
    def forged(bound: tuple[BoundSource, ...]) -> tuple[BoundSource, ...]:
        return tuple(replace(source, proof=object()) for source in bound)

    authority = _Authority(reply=forged)
    digest = authority.put(fixed_definition())

    with pytest.raises(PreparedInputUnavailable):
        await _resolved(authority, {"router_1": digest})


# --- lifetime ----------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cancellation_during_authorize_reads_nothing() -> None:
    authority = _Authority(gate=asyncio.Event())
    digest = authority.put(fixed_definition())

    task = asyncio.ensure_future(_resolved(authority, {"router_1": digest}))
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert authority.reads == []


@pytest.mark.asyncio
async def test_frozen_bytes_are_a_copy_of_what_the_authority_returned() -> None:
    authority = _Authority()
    digest = authority.put(fixed_definition())
    shared = bytearray(canonical(fixed_definition()))
    authority.rows[digest.removeprefix("sha256:")] = shared

    found = await resolve_authorized_definitions(authority, {"router_1": digest})
    shared[0:1] = b"["

    assert found["router_1"].canonical == canonical(fixed_definition())


# --- the requested source is a validated value -------------------------------------------------


@pytest.mark.parametrize(
    ("binding", "kind", "sha256"),
    [
        pytest.param("router_1", "definition", "sha256:" + "ab" * 32, id="prefixed"),
        pytest.param("router_1", "definition", "AB" * 32, id="uppercase"),
        pytest.param("router_1", "definition", "ab" * 31 + "a", id="63-digits"),
        pytest.param("router_0", "definition", "ab" * 32, id="router-0"),
        pytest.param("question", "definition", "ab" * 32, id="definition-named-question"),
        pytest.param("router_1", "question", "ab" * 32, id="question-named-router"),
        pytest.param("router_1", "other", "ab" * 32, id="other-kind"),
    ],
)
def test_a_source_binding_is_validated(binding: str, kind: Any, sha256: str) -> None:
    with pytest.raises(ValueError):
        SourceBinding(binding, kind, sha256)


def test_the_one_question_has_its_fixed_binding() -> None:
    assert SourceBinding(QUESTION_BINDING, "question", "ab" * 32).binding == "question"

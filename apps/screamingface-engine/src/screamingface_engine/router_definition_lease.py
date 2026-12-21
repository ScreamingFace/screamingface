"""The run's frozen Router declarations and their revocable lease: a shared leaf (C9, C15).

FEATURE (C15 prepared definition snapshot): a prepared Router's ``D`` is not in the stored
candidate url4, so the run's Candidate result carries the prepared part of the run definition set
as ``router_definitions``. The result builder lives in ``benchmarks/``, which may not import
``world/`` (check_layering), so the lease cell and its readers live here and ``world`` re-exports
them; binding, freezing and membership refusals stay in ``world/router_definition_set``.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

from screamingface_engine.candidate_scope import in_candidate_invocation
from screamingface_engine.router_definition import read_definition_rows


@dataclass(frozen=True, slots=True)
class Declaration:
    binding: str
    exact_intent: bytes
    canonical_definition: bytes | None
    revision: str | None
    # WHY a flag and no source: where a prepared ``D`` comes from is C14's; the result needs only
    # which frozen ``D`` is not in the url4. Every inline declaration keeps the default.
    prepared: bool = False


@dataclass(frozen=True, slots=True)
class DefinitionSet:
    by_binding: Mapping[str, Declaration]
    manifest: tuple[tuple[str, str], ...]

    def __getitem__(self, binding: str) -> Declaration:
        return self.by_binding[binding]

    def __len__(self) -> int:
        return len(self.by_binding)

    def prepared_rows(self) -> list[dict[str, Any]]:
        """The prepared declarations as C15 rows, sorted by binding, decoded afresh on each call."""

        prepared = sorted(
            (declaration for declaration in self.by_binding.values() if declaration.prepared),
            key=lambda declaration: declaration.binding,
        )
        return [_row(declaration) for declaration in prepared]


def _row(declaration: Declaration) -> dict[str, Any]:
    frozen = declaration.canonical_definition
    # INVARIANT: a prepared declaration with no frozen ``D`` becomes a null definition, which
    # ``read_definition_rows`` refuses; it is never dropped from the result.
    definition = None if frozen is None else json.loads(frozen)
    return {
        "binding": declaration.binding,
        "revision": declaration.revision,
        "definition": definition,
    }


class RevokedDeclarationLeaseError(RuntimeError):
    """A child that outlived its run read the run's prepared Router rows.

    WHY RuntimeError: the aggregate endpoints map OSError and ValueError to
    ``benchmark_unavailable``; a late child must fail as itself, never as an unavailable Benchmark
    and never as a Router-free v1 result.
    """

    def __init__(self) -> None:
        super().__init__("the run's Router definition lease has ended")


@dataclass(slots=True)
class DeclarationLease:
    declarations: DefinitionSet | None
    revoked: bool = False
    failed: bool = False


_LEASE: ContextVar[DeclarationLease | None] = ContextVar("router_definition_lease", default=None)


@contextmanager
def declaration_lease(declarations: DefinitionSet) -> Iterator[DeclarationLease]:
    """Hold ``declarations`` as the run's lease; ``world.bind_declarations`` is the only caller."""

    if _LEASE.get() is not None:
        raise RuntimeError("a Router definition lease is already bound")
    lease = DeclarationLease(declarations)
    token = _LEASE.set(lease)
    try:
        yield lease
    finally:
        # INVARIANT: copied child contexts retain this cell, so revoke before token reset.
        lease.revoked = True
        lease.declarations = None
        _LEASE.reset(token)


def current_lease() -> DeclarationLease | None:
    """The lease cell this context holds, revoked or not; None when it never held one."""

    return _LEASE.get()


def current_declarations() -> DefinitionSet | None:
    lease = _LEASE.get()
    return None if lease is None or lease.revoked else lease.declarations


def has_declaration_lease() -> bool:
    return _LEASE.get() is not None


def current_prepared_router_definitions() -> list[dict[str, Any]]:
    """The live run's prepared rows; none when this context never held a lease.

    Raises:
        RevokedDeclarationLeaseError: this context inherited a lease that has since ended.
    """

    lease = _LEASE.get()
    if lease is None:
        return []
    # INVARIANT: a revoked cell is a late child, never an unleased call; both read None from
    # ``current_declarations``, so only the cell itself tells them apart.
    # WHY no ``failed`` latch: the root checks it before any late child can run, so it is unseen.
    if lease.revoked or lease.declarations is None:
        raise RevokedDeclarationLeaseError()
    return lease.declarations.prepared_rows()


def result_router_definitions(
    explicit: Sequence[Mapping[str, Any]] | None,
) -> list[dict[str, Any]]:
    """The ``router_definitions`` of one Candidate result, read as a stored result reads them.

    ``explicit`` rows are used as given; ``None`` takes the run's own prepared rows.
    INVARIANT (C15): attached once per result, outside the Benchmark aggregates; the rows are
    validated here, so a row the stored result would refuse is refused before any contract choice.
    """

    if explicit is None:
        # INVARIANT: the shared reader runs before the nested filter, so a child that outlived
        # its run refuses even when it also carries the nesting flag; it never writes a silent v1.
        prepared = current_prepared_router_definitions()
        # WHY: a nested Candidate invocation inherits the outer lease (it can neither rebind nor
        # clear it), but its result is the Candidate's answer, not the run's result.
        explicit = [] if in_candidate_invocation() else prepared
    rows = [*explicit]
    return read_definition_rows(rows) if rows else []


__all__ = [
    "Declaration",
    "DeclarationLease",
    "DefinitionSet",
    "RevokedDeclarationLeaseError",
    "current_declarations",
    "current_lease",
    "current_prepared_router_definitions",
    "declaration_lease",
    "has_declaration_lease",
    "result_router_definitions",
]

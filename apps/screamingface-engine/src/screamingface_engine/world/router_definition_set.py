"""Definition-static Router declarations and their run-local membership lease."""

from __future__ import annotations

from collections.abc import Hashable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal

from screamingface_engine.router_definition import MAX_ROUTERS, canonical, definition_revision
from screamingface_engine.router_vocabulary import ROUTER_BINDING, strict_json
from screamingface_engine.world.errors import RunnerRequestError
from screamingface_engine.world.router_spec import DEFINITION_INVALID
from screamingface_engine.world.router_steps import ROUTER_ADMIT_ROUTE

DispatchKind = Literal[
    "local_expression", "local_read", "iteration_reducer", "code_pointer", "opaque"
]


@dataclass(frozen=True, slots=True)
class CallObservation:
    site: Hashable | None
    path: str | None
    params: tuple[tuple[str, str], ...]
    final_intent: str | None
    raw_intent: str | None
    has_raw_dollar: bool
    dispatch_kind: DispatchKind | None
    dynamic: bool


@dataclass(frozen=True, slots=True)
class Declaration:
    binding: str
    exact_intent: bytes
    canonical_definition: bytes | None
    revision: str | None


@dataclass(frozen=True, slots=True)
class DefinitionSet:
    by_binding: Mapping[str, Declaration]
    manifest: tuple[tuple[str, str], ...]

    def __getitem__(self, binding: str) -> Declaration:
        return self.by_binding[binding]

    def __len__(self) -> int:
        return len(self.by_binding)


@dataclass(frozen=True, slots=True)
class _Candidate:
    binding: str
    exact_intent: bytes
    raw_intent: str | None


@dataclass(slots=True)
class _Lease:
    declarations: DefinitionSet | None
    revoked: bool = False
    failed: bool = False


_EMPTY = DefinitionSet(MappingProxyType({}), ())
_LEASE: ContextVar[_Lease | None] = ContextVar("router_definition_lease", default=None)


def _invalid() -> RunnerRequestError:
    return RunnerRequestError(
        "the run's Router definition set is invalid",
        code=DEFINITION_INVALID,
        permanent=True,
    )


def _literal_candidate(call: CallObservation) -> _Candidate | None:
    if call.path == ROUTER_ADMIT_ROUTE and call.dispatch_kind is None:
        raise RuntimeError("the opt-in URL4 report has no dispatch metadata")
    binding = dict(call.params).get("binding") if len(call.params) == 1 else None
    if (
        call.path != ROUTER_ADMIT_ROUTE
        or call.dispatch_kind != "local_expression"
        or binding is None
        or ROUTER_BINDING.fullmatch(binding) is None
    ):
        return None
    if call.dynamic:
        raise _invalid()
    if call.final_intent is None:
        return None
    if call.site is None or call.has_raw_dollar:
        raise _invalid()
    try:
        exact = call.final_intent.encode("utf-8", errors="strict")
    except UnicodeEncodeError:
        raise _invalid() from None
    return _Candidate(binding, exact, call.raw_intent)


def _declaration(candidate: _Candidate) -> Declaration:
    try:
        envelope = strict_json(candidate.exact_intent.decode("utf-8"))
    except ValueError:
        envelope = None
    definition = envelope.get("definition") if isinstance(envelope, dict) else None
    if not isinstance(definition, dict):
        return Declaration(candidate.binding, candidate.exact_intent, None, None)
    return Declaration(
        candidate.binding,
        candidate.exact_intent,
        canonical(definition),
        definition_revision(definition),
    )


def _candidate_sites(observations: Sequence[CallObservation]) -> dict[Hashable, _Candidate]:
    grouped: dict[Hashable, list[CallObservation]] = {}
    for observation in observations:
        if observation.site is None:
            _literal_candidate(observation)
            continue
        grouped.setdefault(observation.site, []).append(observation)
    sites: dict[Hashable, _Candidate] = {}
    for site, observed in grouped.items():
        candidates = tuple(map(_literal_candidate, observed))
        candidate = next((item for item in candidates if item is not None), None)
        if candidate is not None:
            if any(item != candidate for item in candidates):
                raise _invalid()
            sites[site] = candidate
    return sites


def freeze_declarations(
    observations: Sequence[CallObservation], *, root_malformed: bool = False
) -> DefinitionSet:
    if root_malformed:
        return _EMPTY
    sites = _candidate_sites(observations)
    if len(sites) > MAX_ROUTERS:
        raise _invalid()
    declarations: dict[str, Declaration] = {}
    for candidate in sites.values():
        if candidate.binding in declarations:
            raise _invalid()
        declarations[candidate.binding] = _declaration(candidate)
    frozen = MappingProxyType(dict(declarations))
    manifest = tuple(
        (binding, declaration.revision)
        for binding, declaration in sorted(frozen.items())
        if declaration.revision is not None
    )
    return DefinitionSet(frozen, manifest)


@contextmanager
def bind_declarations(
    declarations: DefinitionSet | None, *, terminal: bool = False
) -> Iterator[None]:
    if declarations is None:
        yield
        return
    if _LEASE.get() is not None:
        raise RuntimeError("a Router definition lease is already bound")
    lease = _Lease(declarations)
    token = _LEASE.set(lease)
    try:
        yield
    finally:
        # INVARIANT: copied child contexts retain this cell, so revoke before token reset.
        lease.revoked = True
        lease.declarations = None
        _LEASE.reset(token)
    if terminal and lease.failed:
        raise _invalid()


def current_declarations() -> DefinitionSet | None:
    lease = _LEASE.get()
    return None if lease is None or lease.revoked else lease.declarations


def current_manifest() -> tuple[tuple[str, str], ...] | None:
    declarations = current_declarations()
    return None if declarations is None else declarations.manifest


def has_declaration_lease() -> bool:
    return _LEASE.get() is not None


def require_live_binding(binding: str) -> None:
    declarations = current_declarations()
    if declarations is None or binding not in declarations.by_binding:
        if (lease := _LEASE.get()) is not None:
            lease.failed = True
        raise _invalid()


def require_member(binding: str, intent: str) -> None:
    lease = _LEASE.get()
    if lease is None:
        return
    if lease.revoked or lease.declarations is None:
        lease.failed = True
        raise _invalid()
    try:
        exact = intent.encode("utf-8", errors="strict")
    except UnicodeEncodeError:
        lease.failed = True
        raise _invalid() from None
    declaration = lease.declarations.by_binding.get(binding)
    if declaration is None or declaration.exact_intent != exact:
        lease.failed = True
        raise _invalid()

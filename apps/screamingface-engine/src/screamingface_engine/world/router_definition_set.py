"""Definition-static Router declarations and their run-local membership lease."""

from __future__ import annotations

from collections.abc import Hashable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal

from screamingface_engine.router_definition import MAX_ROUTERS, canonical, definition_revision
from screamingface_engine.router_definition_lease import (
    Declaration,
    DefinitionSet,
    current_declarations,
    current_lease,
    declaration_lease,
)

# WHY re-exported: the lease moved to a shared leaf so benchmarks/ can read it (C15); world
# callers and tests keep importing these names from here.
from screamingface_engine.router_definition_lease import (
    has_declaration_lease as has_declaration_lease,
)
from screamingface_engine.router_vocabulary import ROUTER_BINDING, strict_json
from screamingface_engine.world.errors import RunnerRequestError
from screamingface_engine.world.router_prepared_input import (
    PreparedDefinition,
    PreparedInputInvalid,
    verified_revision,
)
from screamingface_engine.world.router_spec import DEFINITION_INVALID, RouterSpecError
from screamingface_engine.world.router_spec_ref import RouterSpecRef, definition_reference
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
class _Candidate:
    binding: str
    exact_intent: bytes
    raw_intent: str | None


_EMPTY = DefinitionSet(MappingProxyType({}), ())


_INVALID_SET = "the run's Router definition set is invalid"


class RouterLimitError(RunnerRequestError):
    """One root declares a binding at two sites, or more than `MAX_ROUTERS` sites (C16).

    WHY its own type: every refused set carries one code and message, and `POST /runs` names only
    these two; a runtime intent, a raw ``$`` or a broken claim stays a start it cannot read.
    """

    def __init__(self) -> None:
        super().__init__(_INVALID_SET, code=DEFINITION_INVALID, permanent=True)


def _invalid() -> RunnerRequestError:
    return RunnerRequestError(_INVALID_SET, code=DEFINITION_INVALID, permanent=True)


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
    # INVARIANT (C2, C14): a claimed reference is read by ADMIT's own parser and must name its own
    # site; a broken one refuses the run here, before any input read, never passing as inline.
    reference = _reference(candidate.exact_intent)
    if reference is not None and reference.router != candidate.binding:
        raise _invalid()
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
    # INVARIANT (C9, C16): both limits are judged before any claim is read, so a broken one, which
    # still counts as a site, never hides them wherever it stands.
    bindings = {candidate.binding for candidate in sites.values()}
    if len(sites) > MAX_ROUTERS or len(bindings) != len(sites):
        raise RouterLimitError
    frozen = MappingProxyType(
        {candidate.binding: _declaration(candidate) for candidate in sites.values()}
    )
    return DefinitionSet(frozen, _manifest(frozen))


def _manifest(frozen: Mapping[str, Declaration]) -> tuple[tuple[str, str], ...]:
    return tuple(
        (binding, declaration.revision)
        for binding, declaration in sorted(frozen.items())
        if declaration.revision is not None
    )


def prepared_references(declarations: DefinitionSet) -> Mapping[str, str]:
    """Each scanned reference's ``definition_ref.sha256``, by binding, sorted (C14).

    WHY from the exact intent: the scan already proved each one the closed form naming its own
    binding, so this is the reader's input and nothing an inline declaration carries.

    Raises:
        RunnerRequestError: ``router_definition_invalid``, permanent: no scan made this set.
    """

    found: dict[str, str] = {}
    for binding, declaration in sorted(declarations.by_binding.items()):
        reference = _reference(declaration.exact_intent)
        if reference is not None:
            found[binding] = reference.definition_ref.sha256
    return MappingProxyType(found)


def _reference(exact_intent: bytes) -> RouterSpecRef | None:
    try:
        return definition_reference(exact_intent.decode("utf-8"))
    # WHY ValueError: the UnicodeDecodeError of a non-UTF-8 intent.
    except (RouterSpecError, ValueError):
        raise _invalid() from None


def freeze_prepared(
    declarations: DefinitionSet, verified: Mapping[str, PreparedDefinition]
) -> DefinitionSet:
    """The run's declarations with each verified prepared ``D`` frozen into its binding (C14).

    ``verified`` maps a binding to the reader's `PreparedDefinition` for it
    (`resolve_prepared_definitions`); every other declaration is kept as scanned.

    INVARIANT (C15): the only place a declaration becomes ``prepared``. Each row is rechecked: its
    binding's exact ADMIT intent is the closed reference naming the row's digest, and the row's
    bytes are the canonical ``D`` of that digest with the row's revision.
    INVARIANT: all or nothing; a refusal freezes no binding, and ``declarations`` never changes.

    Raises:
        RunnerRequestError: ``router_definition_invalid``, permanent.
    """

    if not verified:
        return declarations
    frozen = dict(declarations.by_binding)
    for binding, row in sorted(verified.items()):
        declaration = frozen.get(binding)
        if declaration is None or declaration.prepared or row.binding != binding:
            raise _invalid()
        frozen[binding] = _prepared(declaration, row)
    by_binding = MappingProxyType(frozen)
    return DefinitionSet(by_binding, _manifest(by_binding))


def _prepared(declaration: Declaration, row: PreparedDefinition) -> Declaration:
    try:
        reference = definition_reference(declaration.exact_intent.decode("utf-8"))
        revision = verified_revision(row.canonical, row.sha256)
    # WHY ValueError: a malformed digest, and the UnicodeDecodeError of a non-UTF-8 intent.
    except (RouterSpecError, PreparedInputInvalid, ValueError):
        raise _invalid() from None
    if (
        reference is None
        or reference.definition_ref.sha256 != row.sha256
        or revision != row.revision
    ):
        raise _invalid()
    return Declaration(
        declaration.binding,
        declaration.exact_intent,
        row.canonical,
        row.revision,
        prepared=True,
    )


@contextmanager
def bind_declarations(
    declarations: DefinitionSet | None, *, terminal: bool = False
) -> Iterator[None]:
    if declarations is None:
        yield
        return
    with declaration_lease(declarations) as lease:
        yield
    if terminal and lease.failed:
        raise _invalid()


def current_manifest() -> tuple[tuple[str, str], ...] | None:
    # WHY defined here, not re-exported: it reads this module's ``current_declarations``.
    declarations = current_declarations()
    return None if declarations is None else declarations.manifest


def require_live_binding(binding: str) -> None:
    declarations = current_declarations()
    if declarations is None or binding not in declarations.by_binding:
        if (lease := current_lease()) is not None:
            lease.failed = True
        raise _invalid()


def require_member(binding: str, intent: str) -> None:
    lease = current_lease()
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

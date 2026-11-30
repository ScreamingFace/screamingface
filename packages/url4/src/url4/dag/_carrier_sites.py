"""Compiler coordinates and abstract text provenance for carrier inspection."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, cast

from url4.core import context, errors
from url4.dag import node
from url4.dag import nodes as dn
from url4.dag.nodes import _shared, blob, code, web_attach
from url4.dag.semantics.ensemble import interpolate
from url4.io.layer import IOLayer

type AuthoredSite = tuple[tuple[str, str], ...]
DispatchKind = Literal[
    "local_expression", "local_read", "iteration_reducer", "code_pointer", "opaque"
]

BUILTIN_IDS = {id(getattr(dn, k)) for k in dn.__all__ if k.endswith("Node")}
BUILTIN_IDS.update((id(blob.BlobRefNode), id(web_attach.NotStaticNode)))


def _edges(n: node.DagNode) -> list[tuple[tuple[str, str], node.DagNode]]:
    deps = [(("dep", role), child) for role, child in n.deps.items()]
    if type(n) is dn.GuardNode:
        deps.insert(0, (("held", "inner"), n.inner))
    elif type(n) is code.CodeCallNode:
        deps.insert(0, (("held", "sources"), n.sources))
    return deps


@dataclass(frozen=True, slots=True)
class _Edge:
    parent: _Edge | None
    tag: tuple[str, str]


@dataclass(slots=True)
class SiteFrame:
    origin: AuthoredSite
    positions: dict[int, _Edge | None]

    @classmethod
    def index(cls, root: node.DagNode, origin: AuthoredSite) -> SiteFrame:
        # WHY: separate structural order from abstract visitation; shared references get one owner.
        positions: dict[int, _Edge | None] = {}
        pending: list[tuple[node.DagNode, _Edge | None]] = [(root, None)]
        references: list[tuple[node.DagNode, _Edge]] = []
        while pending or references:
            n, edge = pending.pop() if pending else references.pop()
            if id(n) in positions:
                continue
            positions[id(n)] = edge
            for tag, child in reversed(_edges(n)):
                # WHY: an earlier reference must not steal a later source's owning coordinate.
                alias = tag[0] == "dep" and tag[1].startswith(("bind:", "pos:", "wait:"))
                (references if alias else pending).append((child, _Edge(edge, tag)))
        return cls(origin, positions)

    def site(self, n: node.DagNode) -> AuthoredSite:
        parts = []
        edge = self.positions[id(n)]
        while edge is not None:
            parts.append(edge.tag)
            edge = edge.parent
        return (*self.origin, *reversed(parts))


class Sites:
    """Keep distinct text images private; revoke site claims below a varying origin."""

    def __init__(self) -> None:
        self.frame: SiteFrame | None = None
        self._images: dict[AuthoredSite, str] = {}
        self._variants: set[AuthoredSite] = set()

    def observe(self, origin: AuthoredSite, text: str | None) -> None:
        if text is not None and self._images.setdefault(origin, text) != text:
            self._variants.add(origin)

    def at(self, n: node.DagNode, edge: str = "") -> AuthoredSite:
        assert self.frame is not None
        site = self.frame.site(n)
        return (*site, ("fragment", edge)) if edge else site

    def conflicted(self, site: AuthoredSite) -> bool:
        return any(site[: len(origin)] == origin for origin in self._variants)

    def authored_value(self, n: node.DagNode, value: Abstract) -> Abstract:
        if isinstance(value, str) and not isinstance(value, (Bound, Dyn)):
            return Bound(value, None, self.at(n))
        return value


class Dyn(str):
    pass


class Bound(str):
    origin: str | None
    authored: AuthoredSite | None

    def __new__(cls, text: str, origin: str | None, authored: AuthoredSite | None = None) -> Bound:
        obj = super().__new__(cls, text)
        obj.origin, obj.authored = origin, authored
        return obj


type Abstract = node.Payload | Dyn
type Scope = Mapping[str, Abstract]
_F = r"(?:\.[a-zA-Z_]\w*|\[(?:0|[1-9]\d*)\])*"
_ENV_REF = re.compile(rf"\$\$|\$([a-zA-Z_]\w*|[0-9]+)({_F})", re.ASCII)


def _refs(tmpl: str, scope: Scope, strict: bool) -> dict[str, str] | Dyn:
    out: dict[str, str] = {}
    for m in _ENV_REF.finditer(tmpl):
        if (name := m.group(1)) is not None:
            k = "\x00index" if name == "index" and "\x00index" in scope else name
            hit = scope.get("\x00item" if name == "item" else k)
            if isinstance(hit, Dyn) or (hit is None and strict):
                return hit if isinstance(hit, Dyn) else Dyn("unbound_reference")
            if hit is not None:
                out[name] = _shared._as_text(hit)
    return out


def interp(tmpl: str, scope: Scope, strict: bool = False) -> str | Dyn:
    if isinstance(res := _refs(tmpl, scope, strict) if "$" in tmpl else {}, Dyn):
        return res
    try:
        frame = context.Context(bindings=res)
        txt = interpolate(tmpl, frame, strict=strict, bound=strict) if "$" in tmpl else tmpl
    except errors.ScopeError:
        return Dyn("field_path_error")
    m = re.fullmatch(r"\$([A-Za-z_]\w*|[0-9]+)", tmpl, re.ASCII)
    s = scope.get(m[1]) if m and m[1] in res else None
    return Bound(txt, s.origin, s.authored) if isinstance(s, Bound) else txt


def resolve_pure(
    n: node.DagNode, vals: Mapping[str, Abstract], scope: Scope, strict: bool
) -> Abstract:
    dyn = next((v for v in vals.values() if isinstance(v, Dyn)), None)
    if dyn is None and type(n) is dn.StructNode:
        names = {k.split(":")[1]: v for k, v in vals.items()}
        found = _refs(n.raw, {**scope, **names}, strict)
        dyn = found if isinstance(found, Dyn) else None
    if dyn is not None:
        return dyn
    bindings = {k: _shared._as_text(v) for k, v in scope.items() if not isinstance(v, Dyn)}
    ctx = node.ExecutionContext(
        cast(IOLayer, None), scope=context.Context(bindings), strict_fields=strict
    )
    return _run_sync(n, vals, ctx, strict)


def _run_sync(
    n: node.DagNode, vals: Mapping[str, Abstract], ctx: node.ExecutionContext, strict: bool
) -> Abstract:
    coro = n.resolve(vals, ctx)
    tok = node.RDS_STRICT.set(strict)
    try:
        coro.send(None)
    except StopIteration as done:
        return done.value
    except (errors.Url4Error, ValueError) as exc:
        return Dyn(getattr(exc, "code", None) or "pure_error")
    finally:
        coro.close()
        node.RDS_STRICT.reset(tok)
    return Dyn("async_node")

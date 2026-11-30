"""No-I/O executable-carrier inspection with provenance (OME-2068)."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from url4.core import errors, grammar, parser
from url4.core.nodes import Node, RelExpr
from url4.dag import compiler, node
from url4.dag import nodes as dn
from url4.dag._carrier_sites import BUILTIN_IDS, SiteFrame, Sites, interp, resolve_pure
from url4.dag._carrier_sites import Abstract as _Abs
from url4.dag._carrier_sites import AuthoredSite as _Site
from url4.dag._carrier_sites import Bound as _Bound
from url4.dag._carrier_sites import DispatchKind as _Kind
from url4.dag._carrier_sites import Dyn as _Dyn
from url4.dag._carrier_sites import Scope as _Scope
from url4.dag.nodes import _shared, code
from url4.dag.source_scan import holds_holdings_ref as _has_hold

_IterKind = Literal["iteration_body", "iteration_intent", "iteration_reducer"]
CarrierKind = Literal["root", "deferred_group", "call_context", "nested_evaluator"] | _IterKind
_CtxInert = Literal["quoted_text", "prose_context", "holdings_context"]
InertReason = _CtxInert | Literal["non_call_reducer", "non_evaluator_intent"]


@dataclass(frozen=True, slots=True)
class CarrierProvenance:
    kind: CarrierKind
    carrier_id: str
    trail: tuple[CarrierKind, ...] = ()
    evaluator_path: str | None = None


@dataclass(frozen=True, slots=True)
class StaticCall:
    path: str
    params: tuple[tuple[str, str], ...]
    final_intent: str | None
    provenance: CarrierProvenance
    raw_intent: str | None = None
    verbatim_intent: bool = False
    has_raw_dollar: bool = False
    authored_site: _Site | None = field(default=None, kw_only=True, repr=False, compare=False)
    dispatch_kind: _Kind | None = field(default=None, kw_only=True, repr=False, compare=False)


@dataclass(frozen=True, slots=True)
class DynamicCall:
    path: str | None
    cause: str
    provenance: CarrierProvenance
    params: tuple[tuple[str, str], ...] = ()
    authored_site: _Site | None = field(default=None, kw_only=True, repr=False, compare=False)
    dispatch_kind: _Kind | None = field(default=None, kw_only=True, repr=False, compare=False)


@dataclass(frozen=True, slots=True)
class MalformedCarrier:
    error: str
    provenance: CarrierProvenance
    code: str | None = None
    text: str = ""


@dataclass(frozen=True, slots=True)
class InertText:
    text: str
    reason: InertReason
    provenance: CarrierProvenance


CarrierEntry = StaticCall | DynamicCall | MalformedCarrier | InertText


@dataclass(frozen=True, slots=True)
class ExecutionCarrierReport:
    entries: tuple[CarrierEntry, ...]
    root_malformed: bool = False
    static_calls: tuple[StaticCall, ...] = field(init=False)
    dynamic_calls: tuple[DynamicCall, ...] = field(init=False)
    malformed_carriers: tuple[MalformedCarrier, ...] = field(init=False)
    inert_texts: tuple[InertText, ...] = field(init=False)

    def __post_init__(self) -> None:
        s, e = object.__setattr__, self.entries
        s(self, "static_calls", tuple(x for x in e if isinstance(x, StaticCall)))
        s(self, "dynamic_calls", tuple(x for x in e if isinstance(x, DynamicCall)))
        s(self, "malformed_carriers", tuple(x for x in e if isinstance(x, MalformedCarrier)))
        s(self, "inert_texts", tuple(x for x in e if isinstance(x, InertText)))


_Prov = CarrierProvenance
_ROW_DYN: _Scope = {"\x00item": _Dyn("iteration_item"), "\x00index": _Dyn("iteration_index")}
_PURE = (dn.StructNode, dn.GatherNode, dn.InlineCollectionNode, dn.ExpandNode, dn.JoinNode)
_HANDLED = (dn.TextNode, dn.BindingNode, dn.RelUrlNode, dn.LazyExprNode, dn.MapNode, dn.ReduceNode)


@dataclass(slots=True)
class _St:
    scope: _Scope
    prov: _Prov
    rds: bool = False


class _Inspector:
    def __init__(
        self, ev: Mapping[str, frozenset[str]], reg: compiler.LoweringRegistry, sites: bool
    ) -> None:
        self._evals, self._reg, self._seq = ev, reg, 0
        self._sites = Sites() if sites else None
        self._out: list[CarrierEntry] = []
        self._inert, self._memo = dict[int, str](), dict[int, _Abs]()
        self._exp, self._active = set[tuple[str, str]](), set[tuple[str, str]]()
        self._observed: set[tuple[str, _Site, str]] = set()

    def inspect(self, expr: Any, base: _Scope, bare_ok: bool) -> ExecutionCarrierReport:
        if self._exec(expr, _St(base, _Prov("root", "root", ("root",))), bare_ok) is None:
            return ExecutionCarrierReport(tuple(self._out), True)
        exp, out, origin = {o for _, o in self._exp}, self._out, self._inert.get
        kept = (e for i, e in enumerate(out) if origin(i) not in exp)
        return ExecutionCarrierReport(tuple(map(self._fenced, kept) if self._sites else kept))

    def _fenced(self, entry: CarrierEntry) -> CarrierEntry:
        if self._sites and isinstance(entry, StaticCall | DynamicCall):
            if entry.authored_site is not None and self._sites.conflicted(entry.authored_site):
                return replace(entry, authored_site=None)
        return entry

    def _site(self, n: node.DagNode, edge: str = "") -> _Site | None:
        return None if self._sites is None else self._sites.at(n, edge)

    def _emit(self, n: node.DagNode, call: StaticCall | DynamicCall, kind: _Kind) -> None:
        if self._sites is not None:
            site = None if kind == "opaque" else self._site(n)
            call = replace(call, authored_site=site, dispatch_kind=kind)
        self._out.append(call)

    def _child(self, p: _Prov, k: CarrierKind) -> _Prov:
        self._seq += 1
        return _Prov(k, f"{p.carrier_id}/{k}:{self._seq}", (*p.trail, k), p.evaluator_path)

    def _exec(
        self, tgt: Any, st: _St, bare: bool, ip: _Prov | None = None, origin: _Site = ()
    ) -> _Abs | None:
        if self._sites is not None:
            self._sites.observe(origin, tgt if isinstance(tgt, str) else None)
        try:
            g = compiler.compile_expression(tgt, registry=self._reg, bare_root_ok=bare)
        except (errors.Url4Error, ValueError, RecursionError) as exc:
            rec = errors.ErrorCode.MALFORMED_SOURCE if isinstance(exc, RecursionError) else None
            raw = tgt if isinstance(tgt, str) else ""
            self._out.append(MalformedCarrier(str(exc), st.prov, getattr(exc, "code", rec), raw))
            return None
        prev, self._memo = self._memo, {}
        frame = self._sites.frame if self._sites is not None else None
        try:
            if self._sites is not None:
                self._sites.frame = SiteFrame.index(g.sink, origin)
            return self._eval(g.sink, st, ip)
        finally:
            self._memo = prev
            if self._sites is not None:
                self._sites.frame = frame

    def _frame(self, ds: Mapping[str, node.DagNode], st: _St) -> _Scope:
        b = {k.split(":")[1]: self._eval(d, st) for k, d in ds.items() if k[:4] in ("bind", "pos:")}
        return {**st.scope, **b} if b else st.scope

    def _eval(self, n: node.DagNode, st: _St, ip: _Prov | None = None) -> _Abs:
        if (nid := id(n)) in self._memo:
            return self._memo[nid]
        cls = type(n)
        if any(cls is builtin for builtin in _HANDLED):
            val = getattr(self, f"_h_{cls.__name__}")(n, st)
        elif type(n) is code.CodeCallNode:
            val = self._h_code(n, st, ip)
        elif any(cls is builtin for builtin in _PURE):
            val = self._h_pure(n, st, ip)
        elif type(n) is dn.GuardNode:
            val = self._eval(n.inner, _St(self._frame(n.deps, st), st.prov, st.rds))
        else:
            # WHY: an opaque resolver can dispatch beyond its declared dependencies.
            ist, ds = _St(st.scope, ip or st.prov, st.rds), n.deps
            skip = cls is dn.RemoteFetchNode and type(ds.get("intent")) is dn.TextNode
            vals = {
                k: self._eval(d, ist if k == "intent" else st)
                for k, d in ds.items()
                if k != "intent" or not skip
            }
            if id(cls) not in BUILTIN_IDS:
                self._emit(n, DynamicCall(None, "custom_node", ist.prov), "opaque")
            val = vals["inner"] if cls is dn.BarrierNode else _Dyn(cls.__name__)
        self._memo[nid] = self._sites.authored_value(n, val) if self._sites else val
        return self._memo[nid]

    def _h_pure(self, n: node.DagNode, st: _St, ip: _Prov | None) -> _Abs:
        ist = _St(st.scope, ip or st.prov, st.rds)
        vals = {k: self._eval(d, ist if k == "intent" else st) for k, d in n.deps.items()}
        return resolve_pure(n, vals, st.scope, st.rds)

    def _h_TextNode(self, n: dn.TextNode, st: _St) -> _Abs:
        val = interp(n.template, self._frame(n.deps, st), st.rds)
        txt = n.template if isinstance(val, _Dyn) else str(val)
        self._out.append(InertText(txt, "quoted_text", st.prov))
        return val

    def _h_BindingNode(self, n: dn.BindingNode, st: _St) -> _Abs:
        dep, new = n.deps["value"], id(n.deps["value"]) not in self._memo
        if isinstance(val := self._eval(dep, st), str) and not isinstance(val, _Dyn):
            if not isinstance(val, _Bound) or val.origin is None:
                self._seq += 1
                site = val.authored if isinstance(val, _Bound) else self._site(n)
                val = _Bound(val, f"bind:{n.name}@{st.prov.carrier_id}:{self._seq}", site)
            if new and type(dep) is dn.TextNode and val.origin is not None:
                self._inert[len(self._out) - 1] = val.origin
        return val

    def _h_RelUrlNode(self, n: dn.RelUrlNode, st: _St) -> _Abs:
        pv = interp(n.path, self._frame(n.deps, st), st.rds)
        if not n.is_expr:
            d = DynamicCall(None, "dynamic_path", st.prov)
            call = d if isinstance(pv, _Dyn) else StaticCall(str(pv), (), None, st.prov)
            self._emit(n, call, "local_read")
            return _Dyn("local_call")
        cp = self._child(st.prov, "call_context")
        if n.ctx_slots is not None:
            for d in (d for k, d in n.deps.items() if k.startswith("ctx:")):
                self._eval(d, _St(st.scope, cp, st.rds))
        elif n.context and n.context.strip():
            r: InertReason = "holdings_context" if _has_hold(n.context) else "prose_context"
            self._out.append(InertText(n.context, r, cp))
        self._emit_expr(n, pv, st)
        return _Dyn("local_call")

    def _intent(self, n: dn.RelUrlNode, st: _St) -> tuple[_Abs | None, str | None]:
        if type(dep := n.deps.get("intent")) is dn.TextNode:
            v = interp(dep.template, self._frame(dep.deps, st), st.rds)
            return v, str(v) if n.verbatim_intent and not isinstance(v, _Dyn) else dep.template
        return (None if dep is None else self._eval(dep, st)), None

    def _emit_expr(self, n: dn.RelUrlNode, pv: str | _Dyn, st: _St) -> None:
        iv, raw = self._intent(n, st)
        ps = tuple(_shared._wire_params(n.params))
        if isinstance(pv, _Dyn) or isinstance(iv, _Dyn):
            c = "dynamic_path" if isinstance(pv, _Dyn) else "dynamic_intent"
            call = DynamicCall(None if isinstance(pv, _Dyn) else str(pv), c, st.prov, ps)
            self._emit(n, call, "local_expression")
            return
        p, fin = str(pv), None if iv is None else str(_shared._as_text(iv))
        call = StaticCall(p, ps, fin, st.prov, raw, n.verbatim_intent, "$" in (raw or fin or ""))
        self._emit(n, call, "local_expression")
        if fin is not None and call.path in self._evals:
            self._recurse(n, call, iv if isinstance(iv, _Bound) else None, fin)
        elif fin is not None and not call.verbatim_intent:
            self._out.append(InertText(fin, "non_evaluator_intent", st.prov))

    def _recurse(self, n: dn.RelUrlNode, call: StaticCall, bound: _Bound | None, text: str) -> None:
        orig = bound.origin if bound is not None else None
        key = (call.path, text)
        authored = bound.authored if bound is not None else None
        seen = (call.path, authored, text) if authored is not None and orig is not None else None
        if key in self._active:
            if self._sites is not None:
                self._emit(n, DynamicCall(None, "recursive_carrier", call.provenance), "opaque")
            return
        if seen is not None:
            if seen in self._observed:
                return
            self._observed.add(seen)
        elif orig is not None and (call.path, orig) in self._exp:
            return
        if orig is not None:
            self._exp.add((call.path, orig))
        p, self._seq = call.provenance, self._seq + 1
        cid = orig or f"{p.carrier_id}/eval:{self._seq}"
        prov = _Prov("nested_evaluator", cid, (*p.trail, "nested_evaluator"), call.path)
        self._active.add(key)
        try:
            sc: _Scope = {k: _Dyn("runtime_env") for k in self._evals[call.path]}
            local = self._site(n, "intent")
            origin = local if authored is None else (*authored, ("fragment", "linked"))
            self._exec(text, _St(sc, prov), False, origin=origin or ())
        finally:
            self._active.discard(key)

    def _h_LazyExprNode(self, n: dn.LazyExprNode, st: _St) -> _Abs:
        st2 = _St(self._frame(n.deps, st), self._child(st.prov, "deferred_group"), st.rds)
        r = self._exec(n.text, st2, True, origin=self._site(n, "deferred") or ())
        return _Dyn("malformed_carrier") if r is None else r

    def _h_MapNode(self, n: dn.MapNode, st: _St) -> _Abs:
        self._eval(n.deps["collection"], st)
        bp, ip = self._child(st.prov, "iteration_body"), self._child(st.prov, "iteration_intent")
        scope = {**self._frame(n.deps, st), **_ROW_DYN}
        self._exec(n.fragment, _St(scope, bp), True, ip, self._site(n, "row") or ())
        return _Dyn("iteration")

    def _h_ReduceNode(self, n: dn.ReduceNode, st: _St) -> _Abs:
        self._eval(n.deps["rows"], st)
        prov = self._child(st.prov, "iteration_reducer")
        try:
            parsed = grammar.parse(parser.split_intent(n.reducer)[0])
            if isinstance(parsed, RelExpr):
                pv = interp(parsed.path, st.scope, st.rds)
                p = None if isinstance(pv, _Dyn) else str(pv)
                self._emit(n, DynamicCall(p, "iteration_rows", prov), "iteration_reducer")
            else:
                self._out.append(InertText(n.reducer, "non_call_reducer", prov))
        except errors.ParseError as exc:
            self._out.append(MalformedCarrier(str(exc), prov, exc.code, n.reducer))
        return _Dyn("iteration_reducer")

    def _h_code(self, n: code.CodeCallNode, st: _St, ip: _Prov | None) -> _Abs:
        red = len(n.slots) == 1 and n.slots[0].kind == "rows"
        self._eval(n.sources, _St(st.scope, st.prov, not red))
        prov = self._child(st.prov, "iteration_reducer") if red else (ip or st.prov)
        pt, ps = n.pointer, tuple(_shared._wire_params(tuple(n.pointer.params.items())))
        dyn = DynamicCall(None, "dynamic_code_pointer", prov, ps)
        self._emit(n, StaticCall(pt.path, ps, None, prov) if pt.is_static else dyn, "code_pointer")
        return _Dyn("code_call")


def inspect_execution_carriers(
    expression: str | Node,
    *,
    evaluator_routes: Mapping[str, Collection[str]] | Collection[str] = (),
    env: Mapping[str, str] | None = None,
    dynamic_env: Collection[str] = (),
    registry: compiler.LoweringRegistry | None = None,
    bare_root_ok: bool = False,
    include_authored_sites: bool = False,
) -> ExecutionCarrierReport:
    """Inspect without I/O, optionally reporting authored sites and dispatch kinds.

    With ``include_authored_sites=True``, ``authored_site`` is an opaque key. Compare keys only
    for equality within one report, scoped to its exact root, input mode and compiler version.
    ``None`` means the site is unproven and never establishes a shared authored position.
    """
    dyn, rts = frozenset(dynamic_env), evaluator_routes
    ev = {r: frozenset(rts[r]) for r in rts} if isinstance(rts, Mapping) else {r: dyn for r in rts}
    base: _Scope = {n: _Dyn("runtime_env") for n in dyn} | dict(env or {})
    reg = registry or compiler.default_registry()
    return _Inspector(ev, reg, include_authored_sites).inspect(expression, base, bare_root_ok)

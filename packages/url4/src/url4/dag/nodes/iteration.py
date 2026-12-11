"""The collection nodes: expansion and per-row mapping (reduction lives in :mod:`.reduce`)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from dataclasses import dataclass, field

from url4.core.context import Context
from url4.core.errors import CollectionError, ErrorCode
from url4.core.nodes import IterationDirectives
from url4.dag.nodes._at_most_one import at_most_one_payload
from url4.dag.remote_nodes import reraise_remote_refusal
from url4.dag.semantics.collection import parse_collection
from url4.dag.upstream import Enclosing, enclosing, resolving

from url4.dag.node import (  # isort: skip
    DagNode,
    ExecutionContext,
    Payload,
    gather_or_cancel,
)


from url4.dag.nodes._shared import (  # isort: skip
    DEFAULT_MAP_CONCURRENCY,
    _ITEM_KEY,
    _INDEX_KEY,
    _as_text,
    _error_payload,
    _frame,
    _media_type_of,
)


@dataclass(eq=False)
class ExpandNode:
    """``*source`` / ``;expand`` — splice a collection into N sources (§5.3.12).

    Resolves the inner value, parses it into elements, and returns them as a
    ``list[str]`` payload; the enclosing group node flattens the list into
    consecutive source positions (renumbering ``$N``, §5.3.12.4). A resolved
    value that is not a collection fails with ``expansion_not_iterable``.
    """

    deps: Mapping[str, DagNode] = field(default_factory=dict)  # {"inner": node}
    at_most_one: bool = False  # the C19 mark: see :func:`at_most_one_payload`

    async def resolve(self, inputs: Mapping[str, Payload], ctx: ExecutionContext) -> Payload:
        inner = inputs["inner"]
        try:
            elements = parse_collection(_as_text(inner), _media_type_of(inner))
        except CollectionError as exc:
            raise CollectionError(
                f"expansion source is not iterable: {exc}", code=ErrorCode.EXPANSION_NOT_ITERABLE
            ) from exc
        return at_most_one_payload(elements) if self.at_most_one else elements


@dataclass(eq=False)
class MapNode:
    """``src*(body)`` — evaluate ``body`` once per collection row (spec §5.3).

    Returns ``list[str]`` (the internal Map→Collect/Reduce contract) so row
    boundaries survive rows that contain newlines. Each row spawns
    ``({body})!{intent}`` as an independent sub-graph — per-row parsing happens
    here, at resolve time. The row value is bound into the spawned scope (not
    substituted into the expression text), so ``$item`` resolves at the leaves
    and a row containing ``(``/``!`` can't corrupt the re-parse.

    Spec semantics: an empty collection resolves to zero rows (success,
    §5.3.9); ``iteration.slice`` selects the half-open element range before
    evaluation; ``iteration.on_error`` picks the per-row failure policy —
    ``collect`` (default) embeds error objects, ``skip`` omits failed rows,
    ``fail`` aborts the whole map on the first error (§5.3.6).
    """

    body: str
    intent: str | None = None
    directives: IterationDirectives = field(default_factory=IterationDirectives)
    deps: Mapping[str, DagNode] = field(default_factory=dict)  # {"collection": node}

    async def resolve(self, inputs: Mapping[str, Payload], ctx: ExecutionContext) -> Payload:
        items = self._items(inputs["collection"])
        if not items:
            return []
        # WHY the frame is built ONCE here, not per row: it is row-invariant (the enclosing
        # group's bindings), and it is what makes an outer `$name` visible inside the body —
        # the same reference-edges-become-a-scope-frame move `LazyExprNode` makes. Without it
        # the body's parent scope is the run scope, so a sibling binding is unreachable and
        # substitutes verbatim.
        frame = _frame(inputs, ctx)
        # `concurrency <= 0` (only reachable by constructing the directives
        # directly — the surface `;iteration.concurrency` syntax rejects n < 1)
        # means "use the default", not "unbounded": a falsy directive must never
        # silently disable the bound.
        concurrency = self.directives.concurrency
        if concurrency is None or concurrency <= 0:
            concurrency = DEFAULT_MAP_CONCURRENCY
        sem = asyncio.Semaphore(concurrency)
        # Row-invariant: built once here rather than per row, since it is also
        # the spawn cache key and would otherwise be re-concatenated and
        # re-hashed len(items) times.
        expr = self.fragment
        # A7: each kept row adds its captured-error count; a failed map adds none.
        error_counts: list[int] = []
        if self.directives.on_error == "fail":
            results = await self._run_all(items, expr, sem, ctx, frame, error_counts)
        else:
            outer = enclosing()
            rows = [
                self._row(row, expr, sem, ctx, frame, error_counts, outer)
                for row in enumerate(items)
            ]
            raw = await asyncio.gather(*rows, return_exceptions=True)
            reraise_remote_refusal(raw)  # INVARIANT (F1b): a refused remote node is never a row
            skip = self.directives.on_error == "skip"
            results = self._skip(raw) if skip else self._collect(raw, error_counts)
        ctx.record_collected_errors(sum(error_counts))
        return results

    @property
    def fragment(self) -> str:
        """The text each row spawns (the spawn hook's cache key; the same for every row)."""
        return f"({self.body})!{self.intent}" if self.intent else f"({self.body})"

    def _items(self, collection: Payload) -> list[str]:
        # An inline parenthesized collection (§5.3.11) arrives pre-materialized as
        # a real element list from InlineCollectionNode — used verbatim, one row
        # per element. A fetched/URI collection arrives as body text parsed by
        # declared or sniffed content type (§5.3.7).
        # WHY the slice rides into the parser as its window: only the kept rows are
        # re-serialised, so `cases*(…)` over 2 rows of a 330 MB file stays near one copy.
        window = self.directives.slice
        if not isinstance(collection, list):
            text = _as_text(collection)
            return parse_collection(text, _media_type_of(collection), window=window)
        return collection if window is None else collection[window[0] : window[1]]

    async def _run_all(
        self,
        items: list[str],
        expr: str,
        sem: asyncio.Semaphore,
        ctx: ExecutionContext,
        frame: Context,
        error_counts: list[int],
    ) -> list[str]:
        # The first failing row cancels its in-flight siblings.
        outer = enclosing()
        rows = (
            self._row(row, expr, sem, ctx, frame, error_counts, outer) for row in enumerate(items)
        )
        return await gather_or_cancel(rows)

    async def _row(
        self,
        row: tuple[int, str],
        expr: str,
        sem: asyncio.Semaphore,
        ctx: ExecutionContext,
        frame: Context,
        error_counts: list[int],
        outer: Enclosing,
    ) -> str:
        # WHY: the body is spawned verbatim (with $item still in it) and the row is
        # bound into scope, so arbitrary row data never enters the re-parse.
        # INVARIANT: the row shadows `frame` rather than merging into it — an enclosing binding
        # named `item` must never capture the row, which is why the row key is NUL-prefixed and
        # `_body_ref_edges` refuses to wire the reserved row names.
        # INVARIANT: numbering happens after slicing and before concurrent scheduling.
        index, item = row
        scope = Context(bindings={_ITEM_KEY: item, _INDEX_KEY: str(index)}, parent=frame)
        row_ctx = ctx.row_scoped()
        # WHY `outer` (`url4.dag.upstream`): rows give no text to each other, so each row starts
        # from the label that the iteration had before any row ran. A row that waits for the
        # semaphore would otherwise read the routes that earlier rows called.
        async with sem:
            with resolving((), outer):
                result = await row_ctx.spawn(expr, scope)
        error_counts.append(row_ctx.collected_errors)
        return result

    def _skip(self, raw: list) -> list[str]:
        # skip omits failed elements (spec §5.3.6); control-flow signals
        # (CancelledError, KeyboardInterrupt — BaseException but not Exception)
        # are never a row outcome and must propagate.
        results: list[str] = []
        for item in raw:
            if isinstance(item, BaseException) and not isinstance(item, Exception):
                raise item
            if not isinstance(item, Exception):
                results.append(item)
        return results

    def _collect(self, raw: list, error_counts: list[int]) -> list[str]:
        results: list[str] = []
        for item in raw:
            # collect captures per-row *errors* as data; control-flow signals
            # propagate exactly as in _skip.
            if isinstance(item, BaseException) and not isinstance(item, Exception):
                raise item
            if isinstance(item, Exception):
                error_counts.append(1)
                results.append(json.dumps(_error_payload(item)))
            else:
                results.append(item)
        return results

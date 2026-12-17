"""Upstream routes: which endpoint calls produced the text that a call works on.

# FEATURE: data-flow labels for endpoint handlers.
# STORY: as the host of a node, I must treat one model call differently when its input can hold
#   the result of a given route (a private data source, for example), and only that call.

A node's result is plain text, so the text cannot say where it came from. The graph can: every
input of a step arrives through its ``deps``. The executor therefore keeps, for each step, the
set of endpoint paths that its result can derive from, and binds a flow for the step that is
resolving. A handler reads its label with :func:`current_upstream_routes`.

The label of a call is the union of three sets:

- received: the labels of the ``deps`` of its step (the values that the step receives);
- called: the endpoint paths called so far under its step, by the step itself or by a run
  nested in it (a row, a fragment, a handler that evaluates an expression);
- inherited: the label of the code that started the run of its step, read one time, when that
  run started (:func:`enclosing`).

# INVARIANT: for text that stays in one process, the label can be too wide and is never too
#   narrow. Text reaches a step in four ways, and each one carries its label:
#   1. through ``deps``: the received set;
#   2. from the code that started its run (the scope of a spawn, the expression text and the
#      environment of a nested ``run``): the inherited set. That code fixes these inputs before
#      the run starts, so one read at the start is complete;
#   3. from a call that the step makes, or that a run under it makes: the called set;
#   4. from a fetch that url4 made before the run started and gives back later
#      (``RunFiles.take_prefetched``): the kept label of that fetch is recorded on the step.
# INVARIANT: a route is recorded before its handler runs, so a failed call labels its step too.
# INVARIANT: no label crosses to another node. A remote call gets no label and returns none.
# WHY the inherited set is read one time and not at each call: two rows of an iteration, or two
#   branches of a nested run, do not give text to each other. A live read would give one branch
#   the routes of a sibling that happened to call first, so the label would depend on timing.
# Where the label is too wide: calls that one step makes at the same time share the flow of that
#   step (the elements of a broadcast, the rows of a code call), so one of them can read a route
#   that a sibling call recorded first. A handler that evaluates expressions one after the other
#   gives the routes of the earlier ones to the later ones.
# WHY a mutable object in a ContextVar: a task copies its creator's context, but the copy
#   points at the same object. A call recorded in a nested task is thus visible to the step
#   that started the task.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar, Token
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:  # types only: the node module does not import this one
    from url4.dag.node import DagNode, ExecutionContext, Payload

__all__ = ["current_upstream_routes"]


class Enclosing(NamedTuple):
    """What a new step gets from the code that starts it: that code's flow, and its label then."""

    flow: _Flow | None
    routes: frozenset[str]


# A step that nothing encloses: the first step of a top-level run, or a fetch made for a run
# before it starts.
DETACHED = Enclosing(None, frozenset())


class _Flow:
    """The routes of one resolving step."""

    __slots__ = ("called", "inherited", "parent", "received")

    def __init__(self, received: frozenset[str], outer: Enclosing) -> None:
        self.received = received
        self.inherited = outer.routes
        self.parent = outer.flow
        self.called: set[str] = set()

    def own(self) -> frozenset[str]:
        """The label of this step's result: what it received plus what was called under it."""
        return self.received | self.called if self.called else self.received

    def routes(self) -> frozenset[str]:
        """The label of a call that this step makes now."""
        return self.inherited | self.received | self.called

    def note(self, path: str) -> None:
        """Record a call to ``path`` on this step and on each step that encloses it."""
        flow: _Flow | None = self
        while flow is not None:
            flow.called.add(path)
            flow = flow.parent


_FLOW: ContextVar[_Flow | None] = ContextVar("url4_upstream_flow", default=None)


def current_upstream_routes() -> frozenset[str]:
    """The endpoint paths whose results the running call can hold text from.

    Inside a handler it has the handler's own path, the paths behind the values that the call
    received, the paths called so far under its step, and the label that the starter of its
    run had when the run started. Empty outside a handler call.
    """
    flow = _FLOW.get()
    return frozenset() if flow is None else flow.routes()


def enclosing() -> Enclosing:
    """The flow of the running step and its label now, for a run or a step that it starts."""
    flow = _FLOW.get()
    return DETACHED if flow is None else Enclosing(flow, flow.routes())


def note_route(path: str) -> None:
    """Record that text from the endpoint ``path`` reached the resolving step.

    A no-op when no step resolves.
    """
    flow = _FLOW.get()
    if flow is not None:
        flow.note(path)


@contextmanager
def resolving(
    received: Iterable[frozenset[str]], outer: Enclosing | None = None
) -> Iterator[_Flow]:
    """Bind the flow of one step while it resolves; ``received`` are the labels of its deps.

    ``outer`` is what started the step. When it is not given, the running step is the starter.
    """
    flow = _Flow(_union(received), enclosing() if outer is None else outer)
    token = _FLOW.set(flow)
    try:
        yield flow
    finally:
        _FLOW.reset(token)


@contextmanager
def calling(path: str) -> Iterator[None]:
    """Record a call to the endpoint ``path`` for the time its handler runs.

    WHY a flow of its own when no step resolves (a direct call, an HTTP request): the handler can
    evaluate an expression and then make a call with the result. Its own code needs a label too.
    """
    flow = _FLOW.get()
    if flow is not None:
        flow.note(path)
        yield
        return
    with resolving(()) as root:
        root.note(path)
        yield


class RunLabels:
    """The labels of the steps of one run. An ``Executor`` has one, and resolves each step with it.

    # INVARIANT: a label is written before the task of its node returns, so a consumer that has
    #   the value also has the label. A node is alive while a consumer can ask for it (the root
    #   and the ``deps`` of its consumers pin it), so its id is not reused before then.
    # WHY a label stays when the memo of the executor releases its node: the last consumer reads
    #   the label after the release. A label is one reference to a set that most nodes share.
    # INVARIANT: one starter for each run. The label of a memoised node holds no inherited
    #   routes, so a second root under a different starter would read labels that are too
    #   narrow. ``run()`` and the spawn hooks build a new ``Executor`` for each run.
    """

    __slots__ = ("_outer", "_routes")

    def __init__(self) -> None:
        self._routes: dict[int, frozenset[str]] = {}  # id of a node -> the label of its result
        self._outer = DETACHED

    def start(self) -> None:
        """Read what started the run. One read, before any step: see the WHY of the module."""
        self._outer = enclosing()

    async def resolve(
        self, node: DagNode, values: Sequence[Payload], ctx: ExecutionContext
    ) -> Payload:
        """Resolve ``node`` with the flow of its step bound, and keep the label of its result.

        ``values`` are the results of ``node.deps``, in the order of ``node.deps``. Each dep
        resolved before this call, so each dep has a label.
        """
        received = (self._routes[id(dep)] for dep in node.deps.values())
        with resolving(received, self._outer) as flow:
            result = await node.resolve(dict(zip(node.deps, values, strict=True)), ctx)
        self._routes[id(node)] = flow.own()
        return result


class _RowFlow(_Flow):
    """The flow of a row that has its turn. It keeps the token that unbinds it."""

    __slots__ = ("token",)
    token: Token[_Flow | None]


class RowSemaphore(asyncio.Semaphore):
    """The turns of the rows of one iteration. The row that has a turn has a flow of its own.

    Each flow starts from the label that the iteration has when this semaphore is made, so make
    it before a row runs. Rows give no text to each other: a row that waits for its turn would
    otherwise read the routes that earlier rows called.

    # WHY the flow is made when the row gets its turn, and not when the row is made: an
    #   iteration makes all its rows before one of them runs. Label objects for each waiting
    #   row are memory for each row of a long run (3 KiB for each Case of a 2,000-Case
    #   benchmark, measured), and the host of a run can have a memory limit for each row.
    """

    def __init__(self, value: int) -> None:
        super().__init__(value)
        self._outer = enclosing()  # one read, before any row: see the WHY of the module

    async def __aenter__(self) -> None:
        await self.acquire()
        flow = _RowFlow(frozenset(), self._outer)
        flow.token = _FLOW.set(flow)

    async def __aexit__(self, *exc_info: object) -> None:
        try:
            flow = _FLOW.get()
            if not isinstance(flow, _RowFlow):  # a flow bound under the row was not unbound
                raise RuntimeError("a row gives back its turn under a flow that is not its own")
            _FLOW.reset(flow.token)
        finally:
            self.release()


def _union(labels: Iterable[frozenset[str]]) -> frozenset[str]:
    """The union of ``labels``. It gives back one of them when that one has all the others, so
    most steps of a run share a small number of set objects."""
    merged: frozenset[str] = frozenset()
    for label in labels:
        if not label <= merged:
            merged = label if merged <= label else merged | label
    return merged

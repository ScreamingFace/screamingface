"""Upstream routes: the label that says which endpoint calls a call's text can come from.

FEATURE: `url4.current_upstream_routes()` (module `url4.dag.upstream`).
INVARIANT defended: the label of a call has each route that its input can derive from, and it
does not have a route of a step that is before the call, beside it, or in another run.

Each test uses one node with a small set of endpoints. `/source` stands for a data source.
`/model`, `/other` and `/late` record, by their intent, the label at the time of the call.
"""

from __future__ import annotations

import asyncio
import json
import tracemalloc
from contextlib import ExitStack
from urllib.parse import quote_plus

import pytest

from url4 import current_upstream_routes
from url4.dag._run import run
from url4.dag.upstream import RowSemaphore, note_route, resolving
from url4.io.layer import FetchRequest, FetchResult
from url4.io.static import StaticIOLayer
from url4.peer import dispatch_direct
from url4.peer.server import Request, Url4Node
from url4.wire.subrequest import encode_subrequest

pytestmark = pytest.mark.asyncio

SOURCE = "/source"


def _node() -> tuple[Url4Node, dict[str, frozenset[str]]]:
    """A node, and the label that each recording call saw, by the intent of the call."""
    node = Url4Node("t", default_processor="/model")
    seen: dict[str, frozenset[str]] = {}
    source_called = asyncio.Event()

    @node.endpoint(SOURCE)
    async def source(request: Request) -> str:
        source_called.set()
        seen["source"] = current_upstream_routes()
        return f"documents of {request.context}"

    @node.endpoint("/model")
    async def model(request: Request) -> str:
        seen[request.intent] = current_upstream_routes()
        return f"answer to {request.intent}"

    @node.endpoint("/other")
    async def other(request: Request) -> str:
        seen[request.intent] = current_upstream_routes()
        return "other answer"

    @node.endpoint("/late")
    async def late(request: Request) -> str:
        # WHY the wait: this call runs at the same time as a sibling that calls the source, and
        # it must read its own label after the sibling's call is recorded.
        await source_called.wait()
        seen[request.intent] = current_upstream_routes()
        return "late answer"

    @node.endpoint("/nest")
    async def nest(request: Request) -> str:
        inner = await node.evaluate(f"{SOURCE}(a/b)!'q'")
        seen["nest"] = current_upstream_routes()
        return f"nested {inner.text}"

    return node, seen


async def _labels(expression: str) -> dict[str, frozenset[str]]:
    node, seen = _node()
    await node.evaluate(expression)
    return seen


# --- outside a run ------------------------------------------------------------------------------


async def test_the_label_is_empty_outside_a_run() -> None:
    note_route(SOURCE)  # no run: nothing to record on

    assert current_upstream_routes() == frozenset()


# --- the label follows the data -----------------------------------------------------------------


async def test_a_handler_has_its_own_route_in_the_label() -> None:
    seen = await _labels(f"{SOURCE}(a/b)!'q'")

    assert seen["source"] == {SOURCE}


async def test_a_call_that_receives_the_source_result_has_the_source_in_its_label() -> None:
    seen = await _labels(f"/model({SOURCE}(a/b)!'q')!'summarize'")

    assert seen["summarize"] == {SOURCE, "/model"}


async def test_a_second_hop_keeps_the_source_in_its_label() -> None:
    seen = await _labels(f"/other(/model({SOURCE}(a/b)!'q')!'first')!'second'")

    assert SOURCE in seen["first"]
    assert seen["second"] == {SOURCE, "/model", "/other"}


async def test_a_named_value_carries_the_label_to_the_call_that_reads_it() -> None:
    seen = await _labels(
        f"(q:0.0:/model('user text')!'rewrite', d:0.0:{SOURCE}(a/b)!'$q', "
        "a:0.0:/model('$d')!'answer')!'$a'"
    )

    assert SOURCE in seen["answer"]


async def test_the_default_reduce_of_a_fan_out_has_the_labels_of_all_its_sources() -> None:
    seen = await _labels(f"(/model({SOURCE}(a/b)!'q')!'with', /other('plain')!'beside')!'combine'")

    reduce_label = next(label for intent, label in seen.items() if "combine" in intent)
    assert {SOURCE, "/model", "/other"} <= reduce_label


async def test_each_row_of_an_iteration_and_its_reduce_have_the_source_in_the_label() -> None:
    seen = await _labels(f"('a/b', 'c/d')*(/model({SOURCE}($item)!'q')!'per-row')!'reduce-rows'")

    assert SOURCE in seen["per-row"]
    reduce_label = next(label for intent, label in seen.items() if "reduce-rows" in intent)
    assert SOURCE in reduce_label


async def test_a_run_nested_in_a_handler_labels_the_handler_and_the_calls_after_it() -> None:
    """The handler's own code can move the inner result, so the handler's step gets the label."""
    seen = await _labels("/model(/nest('x')!'go')!'after'")

    assert SOURCE in seen["nest"]
    assert SOURCE in seen["after"]


# --- the label does not go where the data does not go -------------------------------------------


async def test_a_call_before_the_source_does_not_have_the_source_in_its_label() -> None:
    seen = await _labels(
        f"(q:0.0:/model('user text')!'rewrite', d:0.0:{SOURCE}(a/b)!'$q', "
        "a:0.0:/model('$d')!'answer')!'$a'"
    )

    assert seen["rewrite"] == {"/model"}


async def test_a_call_beside_the_source_does_not_have_the_source_in_its_label() -> None:
    seen = await _labels(
        f"(a:0.0:/model({SOURCE}(a/b)!'q')!'with', b:0.0:/late('plain')!'beside')!'$a $b'"
    )

    assert SOURCE in seen["with"]
    assert seen["beside"] == {"/late"}


async def test_an_expression_without_the_source_has_no_source_label() -> None:
    seen = await _labels("/model(/other('x')!'a')!'b'")

    assert seen["a"] == {"/other"}
    assert seen["b"] == {"/other", "/model"}


async def test_a_later_run_on_the_same_node_does_not_keep_the_label() -> None:
    node, seen = _node()
    await node.evaluate(f"/model({SOURCE}(a/b)!'q')!'first run'")

    await node.evaluate("/model('plain')!'second run'")

    assert SOURCE in seen["first run"]
    assert seen["second run"] == {"/model"}


async def test_two_runs_at_the_same_time_do_not_share_a_label() -> None:
    node, seen = _node()

    await asyncio.gather(
        node.evaluate(f"/model({SOURCE}(a/b)!'q')!'with'"),
        node.evaluate("/late('plain')!'alone'"),
    )

    assert SOURCE in seen["with"]
    assert seen["alone"] == {"/late"}


async def test_a_failed_source_call_still_labels_the_step_that_made_it() -> None:
    """The route is recorded before the handler runs: a label can be too wide, never too narrow."""
    node = Url4Node("t")
    seen: list[frozenset[str]] = []

    @node.endpoint(SOURCE)
    async def source(request: Request) -> str:
        raise RuntimeError("the source is down")

    @node.endpoint("/wrap")
    async def wrap(request: Request) -> str:
        with pytest.raises(Exception, match="the source is down"):
            await node.evaluate(f"{SOURCE}(a/b)!'q'")
        seen.append(current_upstream_routes())
        return "no documents"

    await node.evaluate("/wrap('x')!'go'")

    assert seen == [{"/wrap", SOURCE}]


# --- the flow object ----------------------------------------------------------------------------


async def test_a_nested_flow_reads_and_records_through_its_enclosing_flows() -> None:
    with resolving([frozenset({"/a"})]) as outer:
        with resolving([frozenset({"/b"}), frozenset({"/c"})]) as inner:
            note_route("/d")
            assert current_upstream_routes() == {"/a", "/b", "/c", "/d"}
        assert inner.own() == {"/b", "/c", "/d"}
        assert current_upstream_routes() == {"/a", "/d"}
    assert outer.own() == {"/a", "/d"}
    assert current_upstream_routes() == frozenset()


async def test_a_task_started_under_a_flow_records_on_that_flow() -> None:
    """A task copies the context of its creator, and the copy points at the same flow."""
    with resolving([]) as flow:

        async def call() -> None:
            note_route("/late")

        await asyncio.create_task(call())
        assert current_upstream_routes() == {"/late"}
    assert flow.own() == {"/late"}


async def test_a_step_reads_the_label_of_its_starter_one_time() -> None:
    """A route that the starter records later does not go into the label of the step."""
    with resolving([frozenset({"/a"})]) as outer:
        with resolving([]) as inner:
            outer.note("/sibling")
            assert current_upstream_routes() == {"/a"}
        assert inner.own() == frozenset()
        assert current_upstream_routes() == {"/a", "/sibling"}


async def test_a_step_with_one_input_shares_the_label_object_of_that_input() -> None:
    """One set object for a chain of steps: the label costs one reference for each step."""
    label = frozenset({"/a", "/b"})

    with resolving([frozenset({"/a"}), label, frozenset()]) as flow:
        assert flow.own() is label


# --- runs nested in a step -----------------------------------------------------------------------


_NESTED = f"(a:0.0:/model({SOURCE}(a/b)!'q')!'with', b:0.0:/late('plain')!'beside')!'$a $b'"


def _wrapping_node() -> tuple[Url4Node, dict[str, frozenset[str]]]:
    """The node of `_node` plus two handlers that evaluate expressions in their own code."""
    node, seen = _node()

    @node.endpoint("/wrap")
    async def wrap(request: Request) -> str:
        inner = await node.evaluate(_NESTED)
        seen["wrap"] = current_upstream_routes()
        return inner.text

    @node.endpoint("/twice")
    async def twice(request: Request) -> str:
        first = await node.evaluate(f"{SOURCE}(a/b)!'q'")
        second = await node.evaluate("/model('x')!'after the first'")
        return first.text + second.text

    return node, seen


async def test_a_call_beside_the_source_in_a_nested_run_does_not_have_the_source() -> None:
    """The same result as at the top level: the label does not depend on which branch is first."""
    node, seen = _wrapping_node()

    await node.evaluate("/wrap('x')!'go'")

    assert seen["with"] == {"/wrap", "/model", SOURCE}
    assert seen["beside"] == {"/wrap", "/late"}
    assert SOURCE in seen["wrap"]


async def test_a_second_run_of_a_handler_has_the_routes_of_its_first_run() -> None:
    """The handler's code can put the first result into the second expression."""
    node, seen = _wrapping_node()

    await node.evaluate("/twice('x')!'go'")

    assert seen["after the first"] == {"/twice", SOURCE, "/model"}


async def test_a_row_does_not_have_the_routes_of_an_earlier_row() -> None:
    """Rows give no text to each other. With one row at a time, row 2 starts after row 1 called
    the source, and its first step still has no source in its label."""
    node = Url4Node("t", default_processor="/model")
    calls: list[tuple[str, str, frozenset[str]]] = []

    @node.endpoint(SOURCE)
    async def source(request: Request) -> str:
        calls.append(("source", request.context, current_upstream_routes()))
        return "documents"

    @node.endpoint("/model")
    async def model(request: Request) -> str:
        calls.append((request.intent, request.context, current_upstream_routes()))
        return "answer"

    await node.evaluate(
        "('a/b', 'c/d')*(q:0.0:/model('$item')!'rewrite', "
        f"d:0.0:{SOURCE}(a/b)!'$q', a:0.0:/model('$d')!'answer')!'$a';iteration.concurrency=1"
    )

    rewrites = [(context, label) for intent, context, label in calls if intent == "rewrite"]
    assert rewrites == [("a/b", {"/model"}), ("c/d", {"/model"})]
    # The second row started after the first row called the source: the order proves it.
    order = [intent for intent, _, _ in calls]
    assert order.index("source") < len(order) - 1 - order[::-1].index("rewrite")
    assert all(SOURCE in label for intent, _, label in calls if intent == "answer")


async def test_a_handler_that_is_called_directly_has_a_label() -> None:
    """A direct call has no step around it, so the call binds a flow for the handler's code."""
    node, seen = _wrapping_node()

    await dispatch_direct(node, encode_subrequest("/wrap", "x", "go"))

    assert seen["with"] == {"/wrap", "/model", SOURCE}
    assert seen["beside"] == {"/wrap", "/late"}
    assert SOURCE in seen["wrap"]
    assert current_upstream_routes() == frozenset()


# --- guards --------------------------------------------------------------------------------------


async def test_a_guarded_source_labels_the_step_that_reads_it() -> None:
    seen = await _labels(f"/model({SOURCE}(a/b)!'q';optional;retry=2)!'summarize'")

    assert SOURCE in seen["summarize"]


# --- a list that url4 fetches before the run starts ----------------------------------------------

_IMAGE = "https://img.test/photo.png"
_PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"


class _World:
    """Relative calls go to the node; `https` fetches go to a static layer with one image."""

    def __init__(self, node: Url4Node) -> None:
        self._node = node
        self._web = StaticIOLayer({_IMAGE: _PNG}, media_types={_IMAGE: "image/png"})

    def default_route(self) -> str:
        return "/model"

    async def fetch(self, target: str, *, relative: bool) -> str:
        return (await self.fetch_ex(FetchRequest(target, relative=relative))).body

    async def fetch_ex(self, request: FetchRequest) -> FetchResult:
        layer = self._node if request.relative else self._web
        return await layer.fetch_ex(request)

    async def fetch_bytes(self, request: FetchRequest) -> object:
        return await self._web.fetch_bytes(request)


async def test_text_that_was_fetched_before_the_run_started_keeps_its_label() -> None:
    """A row body with an image source makes url4 fetch the list at run start, with no step
    resolving. The step that later takes the kept list must get the route that made it."""
    node = Url4Node("t")
    seen: list[frozenset[str]] = []

    @node.endpoint(SOURCE)
    async def source(request: Request) -> str:
        return json.dumps(["document one", "document two"])

    @node.endpoint("/model")
    async def model(request: Request) -> str:
        if request.intent == "per-row":
            seen.append(current_upstream_routes())
        return "ok"

    rows = f"{SOURCE}?q=" + quote_plus("(a/b)!'q'")
    await run(
        f"({rows}*(src={_IMAGE};accept=image/png, /model($item)!'per-row')!'d')!'r'",
        _World(node),
    )

    assert seen == [{SOURCE, "/model"}, {SOURCE, "/model"}]


async def test_an_early_fetch_reads_the_label_of_the_code_that_started_the_run() -> None:
    """A handler reads the source, and then starts a run whose list comes from a model call on
    the documents. url4 makes that call before the run starts; it still has the source."""
    node = Url4Node("t")
    seen: dict[str, frozenset[str]] = {}

    @node.endpoint(SOURCE)
    async def source(request: Request) -> str:
        return "documents"

    @node.endpoint("/model")
    async def model(request: Request) -> str:
        seen[request.intent] = current_upstream_routes()
        return json.dumps(["row one", "row two"]) if request.intent == "list" else "ok"

    world = _World(node)

    @node.endpoint("/start")
    async def start(request: Request) -> str:
        documents = await node.fetch(encode_subrequest(SOURCE, "a/b", "q"), relative=True)
        rows = "/model?q=" + quote_plus(f"({documents})!'list'")
        return await run(
            f"({rows}*(src={_IMAGE};accept=image/png, /model($item)!'per-row')!'d')!'r'", world
        )

    await dispatch_direct(node, encode_subrequest("/start", "x", "go"))

    assert seen["list"] == {"/start", SOURCE, "/model"}
    assert SOURCE in seen["per-row"]


# --- the turns of the rows of an iteration ------------------------------------------------------


async def test_a_row_that_has_its_turn_starts_from_the_label_at_the_start_of_the_iteration() -> (
    None
):
    """A route that is called after the semaphore is made (an earlier row) is not in the label
    of a later row. The row's own calls are in the label of the iteration."""
    with resolving(()):
        note_route("/before")
        turns = RowSemaphore(1)
        note_route("/earlier-row")

        async with turns:
            in_turn = current_upstream_routes()
            note_route("/this-row")
            after_call = current_upstream_routes()

        assert in_turn == {"/before"}
        assert after_call == {"/before", "/this-row"}
        assert current_upstream_routes() == {"/before", "/earlier-row", "/this-row"}


async def test_a_failed_row_gives_back_its_turn_and_its_flow() -> None:
    with resolving(()):
        turns = RowSemaphore(1)
        with pytest.raises(RuntimeError):
            async with turns:
                note_route("/failed-row")
                raise RuntimeError("row")

        assert not turns.locked()
        assert current_upstream_routes() == {"/failed-row"}


async def test_a_turn_that_ends_under_another_flow_is_refused_and_given_back() -> None:
    turns = RowSemaphore(1)
    with ExitStack() as unbound_late:
        with pytest.raises(RuntimeError, match="not its own"):
            async with turns:
                unbound_late.enter_context(resolving(()))

        assert not turns.locked()


async def _waiting_rows_bytes(make_turns: type[asyncio.Semaphore], rows: int) -> int:
    """The traced memory of ``rows`` rows that wait for a turn, while one row has the turn."""
    has_turn, all_wait, done = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def hold(turns: asyncio.Semaphore) -> None:
        async with turns:
            has_turn.set()
            await done.wait()

    async def wait(turns: asyncio.Semaphore, last: bool) -> None:
        if last:
            all_wait.set()  # this row then runs on, without a pause, until it waits for its turn
        async with turns:
            pass

    with resolving(()):
        turns = make_turns(1)
        holder = asyncio.create_task(hold(turns))
        await has_turn.wait()
        before = tracemalloc.get_traced_memory()[0]
        waiting = [asyncio.create_task(wait(turns, index == rows - 1)) for index in range(rows)]
        await all_wait.wait()  # rows start in the order they were made, so each row waits now
        held = tracemalloc.get_traced_memory()[0] - before
        done.set()
        await asyncio.gather(holder, *waiting)
    return held


async def test_a_row_that_waits_for_its_turn_has_no_label_objects() -> None:
    """An iteration makes all its rows before one runs, so the cost of a waiting row is a cost
    for each row of a long run. A waiting row must cost what it costs with a plain semaphore.

    WHY this test: a version that made the flow of a row when the row was made added 3 KiB for
    each Case of a 2,000-Case benchmark run in the Engine.
    """
    rows = 400
    await _waiting_rows_bytes(RowSemaphore, rows)  # the first use at this size, not measured
    await _waiting_rows_bytes(asyncio.Semaphore, rows)
    tracemalloc.start()
    try:
        plain = await _waiting_rows_bytes(asyncio.Semaphore, rows)
        labelled = await _waiting_rows_bytes(RowSemaphore, rows)
    finally:
        tracemalloc.stop()

    per_row = (labelled - plain) / rows
    assert per_row < 64, f"a waiting row holds {per_row:.0f} more bytes than with a plain semaphore"

"""POST /v1/chat/completions and the parts of a recipe that only its run reads (C9, C12, C19).

FEATURE: Router placement. Two kinds of part hide a Router, a C19 mark or a broken recipe from a
check that reads the recipe once:
- the messages, which the run binds to `$input`: a recipe that runs their text can run anything;
- a text that url4 parses only as it lowers a call: the context of a call holds its own sources.
INVARIANT: chat decides both before any work, and an ordinary recipe that only reads `$input`, or
whose context is plain text, still needs no capability and takes no scan slot.
"""

from __future__ import annotations

import pytest
import test_root_get_router_capability as root_get
from _chat_app import body, error, post
from _chat_world import Gateway, chat_store, chat_world, ingest_chat_input, run_turn
from router_admission_starts import MARK
from router_admission_support import BASE, NEITHER, PLACED, UNREADABLE
from router_chat_support import canonical
from test_chat_router_admission import (
    _BOTH,
    _EACH,
    _PLACEMENT_ONLY,
    _ROOT_ONLY,
    _advertise,
    _app,
    _beside,
    _refused,
    _runs,
    _start_use,
    _work,
)

from screamingface_engine.benchmarks.contract import CANDIDATE_ROUTE
from screamingface_engine.benchmarks.ensemble.policy import MEMBER_ROUTE as CORRECTIVE_MEMBER_ROUTE
from screamingface_engine.benchmarks.ensemble.policy import ROLE_ROUTE as CORRECTIVE_ROLE_ROUTE
from screamingface_engine.world.errors import RunnerRequestError
from screamingface_engine.world.router_admission import RouterUse, read_start

pytestmark = pytest.mark.asyncio

# --- the messages -------------------------------------------------------------------------------

_SAID = "$input.messages[0].content"
_OPEN_QUERY = "v1/open?q=%28x%29%21%27c1%27"

RUNS_A_MESSAGE: dict[str, str] = {
    "Candidate": _beside(f"x:0.0:{CANDIDATE_ROUTE}('x')!'{_SAID}'"),
    "Candidate with a param": _beside(
        f"x:0.0:{CANDIDATE_ROUTE}?web_search=false&q=('x')!'{_SAID}'"
    ),
    "corrective member": _beside(f"x:0.0:{CORRECTIVE_MEMBER_ROUTE}('x')!'{_SAID}'"),
    "corrective role": _beside(f"x:0.0:{CORRECTIVE_ROLE_ROUTE}('x')!'{_SAID}'"),
    "whole view of the messages": _beside(f"x:0.0:{CANDIDATE_ROUTE}('x')!'$input'"),
    "recipe with a message in it": _beside(
        f"x:0.0:{CANDIDATE_ROUTE}('x')!'(a:1.0:/prov/a({_SAID})!go)!$$a'"
    ),
    "message by another name": _beside(f"p:0.0:{_SAID}, x:0.0:{CANDIDATE_ROUTE}('x')!'$p'"),
    "iteration": _beside(f"x:0.0:'[1]'*(y:0.0:{CANDIDATE_ROUTE}('x')!'{_SAID}')!'$y'"),
    "context of a call": _beside(f"x:0.0:/prov/a({CANDIDATE_ROUTE}('x')!'{_SAID}')!'go'"),
    "address": _beside(f"x:0.0:/$input/{_OPEN_QUERY}"),
    "address by another name": _beside(f"p:0.0:$input, x:0.0:/$p/{_OPEN_QUERY}"),
}
"""Recipes that run a text of the request's messages as a recipe, or as a route."""

READS_A_MESSAGE: dict[str, str] = {
    "part as a context": f"(model_1:0.0:/prov/a({_SAID})!'')!'$model_1'",
    "part in an instruction": f"(model_1:0.0:/prov/a('x')!'Answer: {_SAID}')!'$model_1'",
    "record": "(model_1:0.0:/prov/a({question: '$input'})!'')!'$model_1'",
    "bound part": f"(p:0.0:{_SAID}, model_1:0.0:/prov/a($p)!'')!'$model_1'",
    "data route": _beside("x:0.0:/data/$input"),
}
"""Ordinary recipes that only read the messages: no text in them asks for a scan."""

READS_BESIDE_A_ROUTE: dict[str, str] = {
    "prompt that quotes a route": _beside(
        f"x:0.0:/prov/a({_SAID})!'What does /ensemble/router/v1/open do?'"
    ),
    "data route beside such a prompt": _beside(
        "x:0.0:/prov/a('hi')!'What does /ensemble/router/v1/open do?', y:0.0:/data/$input"
    ),
    "Candidate of a stated recipe": _beside(
        f"x:0.0:{CANDIDATE_ROUTE}($input)!'(a:1.0:/prov/a($$input)!go)!$$a'"
    ),
}
"""Ordinary recipes that chat scans: the messages reach a Model or a data route, never a recipe."""

SAID_MARK = f"(a:1.0:/prov/a('hi')!'go', *m:1.0:/prov/a('hi')!'go';optional;{MARK})!'$a'"
"""What a caller writes in a message: a recipe with a C19 mark."""


@pytest.mark.parametrize("place", list(RUNS_A_MESSAGE))
async def test_a_recipe_that_runs_a_message_needs_both_capabilities(place: str) -> None:
    ca, _ = _app(())
    for missing in ((), _ROOT_ONLY, _PLACEMENT_ONLY):
        _advertise(ca, missing)
        await _refused(ca, RUNS_A_MESSAGE[place], "recipe_not_supported")
    _advertise(ca, _BOTH)

    await _runs(ca, RUNS_A_MESSAGE[place])


@pytest.mark.parametrize("capabilities", [(), _ROOT_ONLY], ids=["none", "v1"])
async def test_a_mark_that_a_message_states_never_runs_without_placement(
    capabilities: tuple[str, ...],
) -> None:
    """The run evaluates the message, so the message's own mark reaches a Model."""
    model = RUNS_A_MESSAGE["Candidate with a param"]
    messages = [{"role": "user", "content": SAID_MARK}]
    gateway, (store, _) = Gateway({"prov/a": "Paris"}), chat_store()
    ref, reader = ingest_chat_input(store, messages)
    async with chat_world(gateway) as node:
        await run_turn(node, model, ref, reader)
    prompts = [message["content"] for call in gateway.seen for message in call["messages"]]
    assert prompts.count("hi") == 2

    ca, _ = _app(capabilities)
    response = await post(ca.app, body(model=model, messages=messages))

    assert (response.status_code, error(response)["code"]) == (400, "recipe_not_supported")
    assert _work(ca) == (0, 0, 0)


@pytest.mark.parametrize("read", list(READS_A_MESSAGE))
async def test_a_recipe_that_only_reads_a_message_is_never_scanned(read: str) -> None:
    ca, pool = _app(())
    pool.fill()

    await _runs(ca, READS_A_MESSAGE[read])
    assert pool.asked == 0


@pytest.mark.parametrize("read", list(READS_BESIDE_A_ROUTE))
async def test_a_scanned_recipe_that_only_reads_a_message_needs_nothing(read: str) -> None:
    ca, pool = _app(())

    await _runs(ca, READS_BESIDE_A_ROUTE[read])
    assert pool.asked == 1


# --- the raw entries keep their reading ---------------------------------------------------------


@pytest.mark.parametrize("place", list(RUNS_A_MESSAGE))
async def test_only_chat_binds_the_messages(place: str) -> None:
    """`POST /runs` and the root `GET` bind no `$input`: there it is a text like any other."""
    start = RUNS_A_MESSAGE[place]

    assert _start_use(start) is RouterUse.NONE
    assert read_start(start, marked=False, question=False, chat=True).use is RouterUse.PLACED
    app = root_get._app()
    assert (await root_get._get(app, start, **root_get.ASYNC)).status_code == 202


_STARTS = {**BASE, **PLACED, **NEITHER}


@pytest.mark.parametrize("name", [name for name in _STARTS if "$input" not in _STARTS[name]])
async def test_a_start_with_no_input_is_read_alike_in_chat(name: str) -> None:
    start = _STARTS[name]

    in_chat = read_start(start, marked=False, question=False, chat=True)

    assert in_chat == read_start(start, marked=False, question=False)


@pytest.mark.parametrize("name", list(UNREADABLE))
async def test_an_unreadable_start_is_unreadable_in_chat(name: str) -> None:
    with pytest.raises(RunnerRequestError):
        read_start(UNREADABLE[name], marked=False, question=False, chat=True)


# --- the texts that url4 parses late ------------------------------------------------------------

_BAD = "$model_1*(a:0.0:b:0.0:c)!'$a'"
_BAD_GROUP = "(a:0.0:b:0.0:c)!'$a'"


def _nested(depth: int, inner: str) -> str:
    for _ in range(depth):
        inner = f"/prov/b({inner})!'go'"
    return inner


UNREAD: dict[str, str] = {
    "iteration": f"/prov/b({_BAD})!'hi'",
    "iteration of nothing": "/prov/b(()*(a:0.0:b:0.0:c)!'$a')!'hi'",
    "named iteration": f"/prov/b(y:0.0:{_BAD})!'hi'",
    "second source": f"/prov/b('t', y:0.0:{_BAD})!'hi'",
    "guarded source": f"/prov/b({_BAD};optional)!'hi'",
    "group": f"/prov/b({_BAD_GROUP})!'hi'",
    "named group": f"/prov/b(y:{_BAD_GROUP})!'hi'",
    "iteration in a group": f"/prov/b((y:0.0:{_BAD})!'$y')!'hi'",
    "context in a context": f"/prov/b(/prov/c({_BAD})!'go')!'hi'",
    "context in an iteration": f"$model_1*(y:0.0:/prov/c({_BAD})!'go')!'$y'",
    "context in a group source": f"(y:0.0:/prov/c({_BAD})!'go')!'$y'",
    "context of an instruction": f"/prov/b('q')!/prov/c({_BAD})!'go'",
    "context of a row's instruction": f"$model_1*(y:0.0:$item)!/prov/c({_BAD})",
    "context of a reducer": f"($model_1*(y:0.0:$item)!'$y')!/prov/b({_BAD})",
    "query": f"/prov/b?q=({_BAD})!'hi'",
    "context in twenty others": _nested(20, _BAD),
    "group in too many others to read": f"/prov/b({'(y:0.0:' * 200}'q'{")!'$y'" * 200})!'hi'",
    "group answered by a call with no instruction": "(y:0.0:'t')!/prov/c($y)",
    "row answered by a call with no instruction": "$model_1*(y:0.0:$item)!/prov/c($y)",
    "group in a context answered by one": "/prov/b((y:0.0:'t')!/prov/c($y))!'hi'",
    "group answered by an address that is no path": "(y:0.0:'t')!/prov//c",
    "rows in a context answered by one": "/prov/b(($model_1*(y:0.0:$item)!'$y')!/prov/c($y))!'hi'",
}
"""Sources with a part, most in the context of some call, that no run can read. Each is valid URL4
as far as the recipe's own parse goes, and names no Router."""

PLAIN: dict[str, str] = {
    "iteration that reads": "/prov/b($model_1*(y:0.0:$item)!'$y')!'hi'",
    "group that reads": "/prov/b((y:0.0:'t')!'$y')!'hi'",
    "call in a call": _nested(3, "'q'"),
    "text that quotes a broken part": "/prov/b('$model_1*(a:0.0:b:0.0:c)')!'hi'",
    "prose": "/prov/b(What is this: a, b)!'hi'",
    "prose with a parenthesis": "/prov/b(run: f(x) twice)!'hi'",
    # WHY plain: one source that does not read makes the context prose, which ships as it is.
    "prose beside a broken part": f"/prov/b(run: 1, y:0.0:{_BAD})!'hi'",
    "record": "/prov/b({a: '$model_1', b: (x)})!'hi'",
    "group answered by code of the node": "(y:0.0:'t')!/prov/c",
    "group answered by code with a param": "(y:0.0:'t')!/prov/c?a=1",
    "group answered by a call": "(y:0.0:'t')!/prov/c($y)!'go'",
    "rows in a context answered by a call": (
        "/prov/b(($model_1*(y:0.0:$item)!'$y')!/prov/c($y)!'go')!'hi'"
    ),
    # WHY plain: a call sends its instruction as it is, so here an address is only a text.
    "instruction that looks like a call": "/prov/b('q')!/prov/c('x')",
}
"""Sources whose context the run reads whole, or never reads as sources."""


@_EACH
@pytest.mark.parametrize("place", list(UNREAD))
async def test_a_context_that_cannot_be_read_is_invalid(
    place: str, capabilities: tuple[str, ...]
) -> None:
    ca, _ = _app(capabilities)

    await _refused(ca, _beside(f"x:0.0:{UNREAD[place]}"), "recipe_invalid")


@pytest.mark.parametrize("place", list(UNREAD))
async def test_the_start_reading_refuses_the_same_context(place: str) -> None:
    assert _start_use(_beside(f"x:0.0:{UNREAD[place]}")) is None


@pytest.mark.parametrize("place", list(PLAIN))
async def test_a_context_that_reads_is_never_scanned(place: str) -> None:
    model = _beside(f"x:0.0:{PLAIN[place]}")
    assert _start_use(model) is RouterUse.NONE
    ca, pool = _app(())
    pool.fill()

    await _runs(ca, model)
    assert pool.asked == 0


@pytest.mark.parametrize(("depth", "scans"), [(9, 0), (10, 1)])
async def test_only_a_deeply_nested_context_takes_a_scan(depth: int, scans: int) -> None:
    """The test before the scan runs beside other requests, so it reads a few levels only."""
    ca, pool = _app(())

    await _runs(ca, _beside(f"x:0.0:{_nested(depth, "'q'")}"))
    assert pool.asked == scans


async def test_a_context_that_cannot_be_read_beside_a_router_is_invalid() -> None:
    ca, _ = _app(_BOTH)
    model = f"(x:0.0:{UNREAD['group']}, {canonical('vote-gb-two')[1:]}"

    await _refused(ca, model, "recipe_invalid")


async def test_a_full_scan_pool_answers_a_context_only_a_scan_can_judge() -> None:
    ca, pool = _app(())
    pool.fill()

    response = await post(ca.app, body(model=_beside(f"x:0.0:{UNREAD['iteration']}")))

    assert (response.status_code, error(response)["code"]) == (429, "overloaded")
    assert _work(ca) == (0, 0, 0)

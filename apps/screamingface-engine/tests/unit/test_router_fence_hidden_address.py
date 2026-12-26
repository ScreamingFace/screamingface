"""A run that can reach a Router by an address carries message version 4 too (C12).

FEATURE: Router Recipe extension, fleet fence. A start can hide its Router, or its C19 mark, in a
recipe that it gives to the node's own address, to a Benchmark's Candidate route or to a corrective
route, or it can build the address itself from parts. Its text then spells no Router, so a stamp
that looks for one alone sends it as version 2, and an older worker takes a run it cannot finish.
STORY: as an operator who rolls the App and the workers apart, every start that the App admits for
its Router reaches only a worker that has the Router.

INVARIANT: whatever the App reads as a Router start, or cannot read, is version 4; an ordinary start
that names no such address keeps its version and its bytes.
WHY literal versions and routes: an expectation built with the code under test would agree with a
wrong stamp.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any
from urllib.parse import quote, quote_plus

import pytest
from router_admission_support import BASE, NEITHER, PLACED, UNREADABLE
from test_router_spec_version_fence import (
    OLD_MAJORS,
    ORDINARY,
    PREFIX,
    TOPIC,
    _Delivered,
    _quoted,
    _times,
    _version,
)
from test_schedule_time_admission_rest import _Harness, _start

from screamingface_engine import job_env
from screamingface_engine.runner_queue import decode_message, encode_message
from screamingface_engine.world.config import DEFAULT_EVAL_PATH
from screamingface_engine.world.prepared_marker import EXPRESSION_INTENT_ROUTES
from screamingface_engine.world.recipe_routes import needs_reading
from screamingface_engine.world.router_steps import ROUTER_PREFIX

ROUTES = (
    "/v1",
    "/v1/any",
    "/benchmarks/candidate",
    "/ensemble/corrective/v1/member",
    "/ensemble/corrective/v1/role",
    "/ensemble/router/v1/answer",
)
"""Every address that is given a recipe: the node's own in its two forms, and the four routes."""

DRIVER: dict[str, Any] = {"result_prefix": PREFIX, "exclusive": True}
CHAT: dict[str, Any] = {"shape": "chat", "chat_input": "blob:sha256/" + "0" * 64}
SHAPES = [
    pytest.param({}, id="expression"),
    pytest.param(DRIVER, id="driver"),
    pytest.param(CHAT, id="chat"),
]
"""The shapes that run a recipe. A ``direct`` run calls the one handler of a mount."""
ENCODERS = [
    pytest.param(quote_plus, id="plus"),
    pytest.param(lambda text: quote(text, safe=""), id="pct"),
]


def _cuts(route: str) -> list[str]:
    """``route`` cut after each of its characters, the rest left to a reference."""
    return [route[:end] for end in range(1, len(route) + 1)]


# --- what is stamped -------------------------------------------------------------------------


def test_the_fence_names_every_address_that_is_given_a_recipe() -> None:
    """WHY pinned here: the queue module may not import the world, so the texts are written twice.
    A new such route must reach the fence too."""
    stated = {ROUTER_PREFIX, DEFAULT_EVAL_PATH, *EXPRESSION_INTENT_ROUTES}

    assert {*job_env.RECIPE_ADDRESSES, "/ensemble/router/v1/answer"} == stated
    assert set(ROUTES) - {"/v1/any"} == stated - {ROUTER_PREFIX}


@pytest.mark.parametrize("options", SHAPES)
@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize(
    "form",
    [
        pytest.param("{}('x')!'go'", id="call"),
        pytest.param("{}?q=%28x%29", id="address"),
        pytest.param("('x')!{}", id="code-address"),
        pytest.param("(p:0.0:/m('x')!'go', a:1.0:{}($p)!'$p')!'$a'", id="named-call"),
    ],
)
def test_a_start_that_gives_an_address_a_recipe_is_version_4(
    form: str, route: str, options: dict[str, Any]
) -> None:
    assert _version(form.format(route), **options) == "4"


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize(
    "respell",
    [
        pytest.param(_quoted, id="quoted-once"),
        pytest.param(lambda text: _times(_quoted, 3, text), id="quoted-three-levels"),
        pytest.param(lambda text: text.replace("/", "\\/"), id="backslash-in-the-route"),
        pytest.param(lambda text: _quoted(quote_plus(text)), id="encode-then-quote"),
        pytest.param(
            lambda text: _times(lambda t: quote_plus(_quoted(t)), 3, text), id="quote-then-encode"
        ),
        pytest.param(lambda text: quote_plus(text.replace("/", "\\/")), id="encoded-backslashes"),
    ],
)
def test_an_address_that_is_quoted_or_encoded_is_version_4(
    respell: Callable[[str], str], route: str
) -> None:
    # WHY this call around it: `_quoted` puts its text in one that no rule here looks for.
    assert _version(f"/benchmark/run?candidate={respell(f'{route}($p)!$p')}") == "4"


@pytest.mark.parametrize("encode", ENCODERS)
@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("rounds", range(1, 9))
def test_an_encoded_address_is_version_4(
    rounds: int, route: str, encode: Callable[[str], str]
) -> None:
    """As many rounds as url4's own remote-call precheck reads."""
    hidden = f"/benchmark/run?candidate={_times(encode, rounds, f'{route}(x)!go')}"

    assert route not in hidden
    assert _version(hidden) == "4"


@pytest.mark.parametrize("cut", sorted({cut for route in ROUTES for cut in _cuts(route)}))
def test_an_address_that_a_reference_can_complete_is_version_4(cut: str) -> None:
    """The start states ``cut``, and the run fills in the rest: `/v$s` can become `/v1`."""
    assert _version(f"(s:0.0:'x', a:1.0:{cut}$s?q=%28x%29)!'$a'") == "4"
    assert _version(f"/benchmark/run?candidate={quote_plus(f'({cut}$s)!go')}") == "4"


@pytest.mark.parametrize(
    "url4", [*BASE.values(), *PLACED.values()], ids=[*BASE.keys(), *PLACED.keys()]
)
def test_what_the_app_admits_as_a_router_start_is_version_4(url4: str) -> None:
    """The App admits each of these only with a Router capability (`read_start`)."""
    assert (_version(url4), _version(url4, **DRIVER)) == ("4", "4")


@pytest.mark.parametrize("url4", UNREADABLE.values(), ids=UNREADABLE.keys())
def test_what_the_app_cannot_read_is_version_4(url4: str) -> None:
    assert _version(url4) == "4"


@pytest.mark.parametrize("url4", NEITHER.values(), ids=NEITHER.keys())
def test_what_the_app_scans_for_its_text_is_version_4(url4: str) -> None:
    """The stamp errs as far as the App's own text test, and no less."""
    assert not needs_reading(url4) or _version(url4) == "4"


@pytest.mark.parametrize("encode", [str, quote_plus], ids=["plain", "encoded"])
@pytest.mark.parametrize("before", ["n\\", "\u00e9"], ids=["backslash", "letter-outside-ascii"])
def test_what_stands_before_an_address_is_read_as_the_app_reads_it(
    before: str, encode: Callable[[str], str]
) -> None:
    """WHY the backslash: the stamp also reads the start without them, where `n` joins the slash."""
    url4 = f"/m('x')!'{before}/v1'"

    assert needs_reading(url4)
    assert _version(encode(url4)) == "4"


@pytest.mark.parametrize(
    ("url4", "read"),
    [
        ("/ensemble/router/v1/open('x')!'c1'", True),
        ("/m('x')!'expand.at_most_one'", True),
        ("(s:0.0:'1', a:1.0:/v$s?q=%28x%29)!'$a'", False),
        ("/benchmark/run?candidate=%2Fv1%28x%29", False),
    ],
    ids=["route", "mark", "address-from-cut-words", "encoded-address"],
)
def test_the_app_still_scans_only_what_it_scanned(url4: str, read: bool) -> None:
    """The stamp finds more than the App's text test: that one runs beside `classify_root`, and a
    scan that it adds could refuse an ordinary start."""
    assert needs_reading(url4) is read
    assert _version(url4) == "4"


# --- what is not -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url4",
    [
        pytest.param("(a:1.0:/openai/gpt('hi')!'go')!'$a'", id="fusion"),
        pytest.param("/openrouter/v1/chat('hi')!'go'", id="v1-inside-a-route"),
        pytest.param("(w:0.0:https://a.example/v1/x, a:1.0:/m('x')!'go')!'$w'", id="v1-of-a-page"),
        pytest.param("(p:0.0:'7', a:1.0:/data/$p)!'$a'", id="data-of-a-reference"),
        pytest.param("('[1]')*(b:1.0:/benchmarks/cases/$item)!'$b'", id="benchmark-data-of-a-row"),
        pytest.param("(p:0.0:'m', a:1.0:/openrouter/$p('x')!'go')!'$a'", id="model-of-a-reference"),
        pytest.param("(p:0.0:'m', a:1.0:/vote/$p('x')!'go')!'$a'", id="route-that-starts-alike"),
        pytest.param("/m('x')!'$a/$b'", id="two-references-and-a-slash"),
        pytest.param("/benchmarks/score('x')!''", id="another-benchmark-route"),
        pytest.param("/ensemble/corrective/v1/gate('x')!''", id="another-corrective-route"),
        pytest.param("/ensemble/select/v1/keywords('x')!'{}'", id="another-ensemble-route"),
        pytest.param(_times(quote_plus, 9, "(/v1(x)!go)"), id="past-the-decode-bound"),
    ],
)
def test_an_ordinary_run_keeps_its_version(url4: str) -> None:
    assert [_version(url4), _version(url4, **DRIVER)] == ["2", "3"]


@pytest.mark.parametrize(
    "target",
    [
        *(f"{route}?q=%28x%29%21go" for route in ROUTES if ROUTER_PREFIX not in route),
        "/v1/chat/completions?q=(a)!b",
        "/openrouter/a/b?q=(see%20/v1%20and%20/$x)!go",
    ],
)
def test_a_direct_run_is_version_2_at_an_address_that_only_a_recipe_uses(target: str) -> None:
    """WHY: the child of a direct run calls the handler of one Model or data mount and refuses each
    of these recipe addresses (`test_direct_run_executor.py`), so no Router can hide there."""
    assert _version(target, shape="direct") == "2"
    assert _version(target) == "4"


@pytest.mark.parametrize("rounds", range(4))
def test_a_direct_run_that_spells_a_router_is_version_4(rounds: int) -> None:
    spelled = _times(quote_plus, rounds, "/ensemble/router/v1/answer(x)!go")

    assert _version(f"/openrouter/a/b?q={spelled}", shape="direct") == "4"


@pytest.mark.parametrize(
    ("options", "version", "more"),
    [
        ({}, "2", {}),
        (DRIVER, "3", {"URL4_CLOUD_RESULT_PREFIX": PREFIX, "URL4_CLOUD_EXCLUSIVE": "1"}),
    ],
    ids=["plain", "driver"],
)
def test_an_ordinary_message_keeps_its_bytes(
    options: dict[str, Any], version: str, more: dict[str, str]
) -> None:
    url4 = "(p:0.0:'7', a:1.0:/data/$p)!'$a'"
    env = {
        "URL4_CLOUD_EXPRESSION": url4,
        "URL4_CLOUD_EXTRA_MODELS": "",
        "URL4_CLOUD_IO_CONCURRENCY": "4",
        "URL4_CLOUD_JOB_DEADLINE_S": "60",
        "URL4_CLOUD_SPEC_VERSION": version,
        "URL4_CLOUD_STREAM_GRACE_S": "60.0",
        "URL4_CLOUD_TOPIC": "t1",
        **more,
    }

    assert encode_message("t1", url4, 60, **options).decode() == json.dumps(env, sort_keys=True)


def test_the_version_is_the_only_key_the_stamp_changes() -> None:
    hidden = decode_message(encode_message(TOPIC, "/v1('x')!'go'", 60, **DRIVER))
    ordinary = decode_message(encode_message(TOPIC, ORDINARY, 60, **DRIVER))

    changed = {key for key in hidden.keys() | ordinary.keys() if hidden.get(key) != ordinary[key]}
    assert changed == {job_env.EXPRESSION, job_env.SPEC_VERSION}


# --- the worker ------------------------------------------------------------------------------


@pytest.fixture
def old_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    """The versions every worker released before the fence supports."""
    monkeypatch.setattr(job_env, "SUPPORTED_SPEC_MAJORS", OLD_MAJORS)


RUNS = [
    pytest.param("/v1('x')!'go'", {}, id="node-call"),
    pytest.param("/v1/any?q=%28x%29%21go", {}, id="shelf-address"),
    pytest.param("/benchmarks/candidate('x')!'$p'", DRIVER, id="candidate-of-a-run"),
    pytest.param("(s:0.0:'1', a:1.0:/v$s?q=%28x%29)!'$a'", {}, id="address-from-cut-words"),
    pytest.param("(a:1.0:/ensemble/corrective/v1/role('x')!'$input')!'$a'", CHAT, id="chat-role"),
]


@pytest.mark.asyncio
@pytest.mark.usefixtures("old_worker")
@pytest.mark.parametrize(("url4", "options"), RUNS)
async def test_an_older_worker_refuses_it_before_any_child(
    url4: str, options: dict[str, Any]
) -> None:
    run = await _Delivered(encode_message(TOPIC, url4, 60, **options)).supervised()

    assert run.codes == ["unsupported_spec_version"]
    assert (run.launcher.launched, run.begins.proofs, run.message.acks) == ([], [], 1)


@pytest.mark.asyncio
@pytest.mark.parametrize(("url4", "options"), RUNS)
async def test_a_current_worker_runs_it(url4: str, options: dict[str, Any]) -> None:
    """Control: the same message starts one child where the version is known."""
    run = await _Delivered(encode_message(TOPIC, url4, 60, **options)).supervised()

    assert "unsupported_spec_version" not in run.codes
    assert [env[job_env.EXPRESSION] for env, _ in run.launcher.launched] == [url4]


@pytest.mark.asyncio
@pytest.mark.usefixtures("old_worker")
@pytest.mark.parametrize(
    "url4",
    [
        pytest.param("/v1('x')!'go'", id="node-call"),
        pytest.param("(s:0.0:'1', a:1.0:/v$s?q=%28x%29)!'$a'", id="address-from-cut-words"),
    ],
)
async def test_a_hidden_router_sent_to_the_app_is_refused_by_an_older_worker(url4: str) -> None:
    """The whole path of a raw ``GET /?q=``: the App admits and queues it, the worker refuses it."""
    harness = _Harness()
    app = harness.app()
    app.state.settings = app.state.settings.model_copy(
        update={"advertised_capabilities": ["router-v1", "router-placement-v1"]}
    )

    await _start(app, url4, TOPIC)

    (message,) = harness.queue.published
    assert json.loads(message)[job_env.EXPRESSION] == url4
    run = await _Delivered(message).supervised()
    assert (run.codes, run.launcher.launched) == (["unsupported_spec_version"], [])

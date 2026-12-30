"""A run that can hold a Router carries message version 4, which an older worker refuses (C12).

FEATURE: Router Recipe extension, fleet fence. A worker from before the member route, the C18 Gate
readers or the C19 mark would run a placed Router's sources and classifier, then fail or silently
drop its answer. The queue message names the version such a run needs, so that worker refuses it
before any child exists.
STORY: as an operator who rolls the App and the workers apart, a Router run that reaches an older
worker ends in a named refusal with no call made, and every other run is untouched.

INVARIANT: the text test may stamp a run that only quotes a marker, never miss one whose text spells
the call, escaped or percent-encoded up to eight times.
WHY literal versions and bodies: an expectation built with the code under test would agree with a
wrong stamp.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from urllib.parse import quote, quote_plus

import pytest
from router_block_support import block
from router_support import fixed_definition
from test_schedule_time_admission_rest import _Harness, _start
from test_supervisor_launch import _Launcher, _Proc, _Publisher, _worker

from screamingface_engine import job_env
from screamingface_engine.runner_queue import decode_message, encode_message
from screamingface_engine.world import router_steps
from url4.core.at_most_one import with_mark

# The key as url4 itself writes it on a source: the one pair added to an empty chain.
((AT_MOST_ONE_KEY, _),) = with_mark(())

TOPIC = "fence-topic"
PREFIX = "runs/01JD5Z8Q0000000000000000/3"
MEMBER = "/ensemble/router/v1/member?binding=router_1&q=($router_1_block)!''"
MARK = "[a:0.0:($xs*('hi')!'go');expand;expand.at_most_one=true]"
ORDINARY = "/openrouter/openai/gpt-5.5('hi')!'go'"
OLD_MAJORS = frozenset({"1", "2", "3"})


def _version(url4: str, **options: Any) -> str:
    return decode_message(encode_message(TOPIC, url4, 60, **options))[job_env.SPEC_VERSION]


def _times(encode: Callable[[str], str], count: int, text: str) -> str:
    for _ in range(count):
        text = encode(text)
    return text


def _quoted(text: str) -> str:
    """``text`` as the intent of an outer call: one level of url4 quoting."""
    escaped = text.replace("\\", "\\\\").replace("'", "\\'")
    return f"/benchmark/candidate('q')!'{escaped}'"


# --- what is stamped -------------------------------------------------------------------------


def test_the_markers_are_the_ones_the_world_and_the_grammar_use() -> None:
    """WHY pinned here: the queue module may import neither, so the texts are written twice."""
    assert job_env.ROUTER_ROUTE_PREFIX == router_steps.ROUTER_PREFIX
    assert job_env.AT_MOST_ONE_MARKER == AT_MOST_ONE_KEY


def test_every_router_route_is_stamped() -> None:
    routes = [
        value
        for name, value in vars(router_steps).items()
        if name.startswith("ROUTER_") and name.endswith("_ROUTE")
    ]

    assert router_steps.ROUTER_MEMBER_ROUTE in routes
    assert {route: _version(f"{route}('hi')!''") for route in routes} == dict.fromkeys(routes, "4")


@pytest.mark.parametrize(
    "url4",
    [
        pytest.param(block(fixed_definition()), id="standalone"),
        pytest.param(MEMBER, id="member-alone"),
        pytest.param(f"[a:0.0:{ORDINARY}, m:0.0:{MEMBER};required]", id="required-member"),
        pytest.param(f"[a:0.0:{ORDINARY}, m:0.0:{MEMBER};optional]", id="optional-member"),
        pytest.param(MARK, id="mark-without-a-router"),
        pytest.param(_quoted(MEMBER), id="quoted-once"),
        pytest.param(_times(_quoted, 3, MEMBER), id="quoted-three-levels"),
        pytest.param(_times(_quoted, 3, MARK), id="mark-quoted-three-levels"),
        pytest.param(MEMBER.replace("/", "\\/"), id="backslash-in-the-route"),
        pytest.param(MARK.replace(".", "\\\\\\."), id="backslashes-in-the-mark"),
        pytest.param(f"{ORDINARY[:-1]} and quote {MEMBER[:22]}'", id="prose-that-quotes-the-route"),
    ],
)
def test_a_text_that_can_hold_a_router_or_the_mark_is_version_4(url4: str) -> None:
    assert _version(url4) == "4"


@pytest.mark.parametrize("encode", [quote_plus, lambda t: quote(t, safe="")], ids=["plus", "pct"])
@pytest.mark.parametrize("text", [MEMBER, MARK], ids=["route", "mark"])
@pytest.mark.parametrize("rounds", range(1, 9))
def test_a_percent_encoded_marker_is_version_4(
    rounds: int, text: str, encode: Callable[[str], str]
) -> None:
    """As many rounds as url4's own remote-call precheck reads."""
    # WHY the dots too: `quote` leaves an unreserved character as it is, but a caller need not.
    respelled = _times(encode, rounds - 1, encode(text).replace(".", "%2E"))
    hidden = f"/benchmark/run?candidate={respelled}"

    assert AT_MOST_ONE_KEY not in hidden
    assert router_steps.ROUTER_PREFIX not in hidden
    assert _version(hidden) == "4"


@pytest.mark.parametrize(
    "url4",
    [
        pytest.param(_times(lambda t: quote_plus(_quoted(t)), 3, MEMBER), id="quote-then-encode"),
        pytest.param(_quoted(quote_plus(MEMBER)), id="encode-then-quote"),
        pytest.param(quote_plus(MEMBER.replace("/", "\\/")), id="encoded-backslashes"),
        pytest.param(_times(quote_plus, 8, MARK.replace(".", "\\.")), id="eight-rounds-over-one"),
    ],
)
def test_quoting_and_encoding_mixed_is_version_4(url4: str) -> None:
    assert _version(url4) == "4"


# --- a driver's start ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "options",
    [
        {"result_prefix": PREFIX, "exclusive": True},
        {"result_prefix": PREFIX},
        {"exclusive": True},
    ],
    ids=["run-candidate", "prefix-only", "claimed-only"],
)
def test_a_driver_start_of_a_router_is_version_4_and_keeps_its_keys(
    options: dict[str, Any],
) -> None:
    env = decode_message(encode_message(TOPIC, MEMBER, 60, **options))

    assert env[job_env.SPEC_VERSION] == "4"
    assert env.get(job_env.RESULT_PREFIX) == options.get("result_prefix")
    assert job_env.exclusive_from_env(env) is options.get("exclusive", False)
    assert _version(ORDINARY, **options) == "3"


def test_the_version_is_the_only_key_the_stamp_changes() -> None:
    options: dict[str, Any] = {"result_prefix": PREFIX, "exclusive": True, "extra_models": ("m",)}
    router = decode_message(encode_message(TOPIC, MEMBER, 60, **options))
    ordinary = decode_message(encode_message(TOPIC, ORDINARY, 60, **options))

    changed = {key for key in router.keys() | ordinary.keys() if router.get(key) != ordinary[key]}
    assert changed == {job_env.EXPRESSION, job_env.SPEC_VERSION}


@pytest.mark.parametrize(
    "options",
    [{"shape": "direct"}, {"shape": "chat", "chat_input": "blob:sha256/" + "0" * 64}],
    ids=["direct", "chat"],
)
def test_every_shape_that_can_hold_a_router_is_stamped(options: dict[str, Any]) -> None:
    assert _version(MEMBER, **options) == "4"
    assert _version(ORDINARY, **options) == "2"


# --- what is not -----------------------------------------------------------------------------


def test_an_ordinary_message_keeps_its_bytes() -> None:
    body = (
        '{"URL4_CLOUD_EXPRESSION": "openai/gpt-5", "URL4_CLOUD_EXTRA_MODELS": "", '
        '"URL4_CLOUD_IO_CONCURRENCY": "4", "URL4_CLOUD_JOB_DEADLINE_S": "60", '
        '"URL4_CLOUD_SPEC_VERSION": "2", "URL4_CLOUD_STREAM_GRACE_S": "60.0", '
        '"URL4_CLOUD_TOPIC": "t1"}'
    )
    assert encode_message("t1", "openai/gpt-5", 60).decode() == body


@pytest.mark.parametrize(
    "url4",
    [
        pytest.param(ORDINARY, id="model-call"),
        pytest.param("[a:0.0:($xs*('hi')!'go');expand]", id="a-plain-expand"),
        pytest.param("/ensemble/select/v1/keywords('x')!'{}'", id="another-ensemble-route"),
        pytest.param("/openrouter/a/b('which router? 100% \\'v1\\'')!'go'", id="prose"),
        pytest.param(_times(quote_plus, 9, MEMBER), id="past-the-decode-bound"),
    ],
)
def test_an_ordinary_run_keeps_its_version(url4: str) -> None:
    assert _version(url4) == "2"
    assert _version(url4, result_prefix=PREFIX, exclusive=True) == "3"


# --- the worker ------------------------------------------------------------------------------


class _Claimed:
    """One queue delivery of ``data``."""

    def __init__(self, data: bytes) -> None:
        self.data = data
        self.metadata = SimpleNamespace(timestamp=datetime.now(UTC), num_delivered=1)
        self.headers = None
        self.acks = 0

    async def ack(self) -> None:
        self.acks += 1

    async def in_progress(self) -> None:
        return None


class _Begins:
    """The App's begin of a prepared run; it answers nothing, since no test may reach it."""

    def __init__(self) -> None:
        self.proofs: list[Any] = []

    async def begin(self, proof: Any) -> Any:
        self.proofs.append(proof)
        raise AssertionError("a refused run was begun")


class _Delivered:
    """What one worker did with ``data``: its children are the only way to any source, classifier,
    model or synthesizer call."""

    def __init__(self, data: bytes) -> None:
        self.message, self.publisher = _Claimed(data), _Publisher()
        self.launcher, self.begins = _Launcher(_Proc(exit_after_s=0.0)), _Begins()

    async def supervised(self) -> _Delivered:
        supervisor: Any = _worker(self.publisher, self.launcher)._supervisor  # noqa: SLF001
        supervisor._prepared = self.begins  # noqa: SLF001 - the seam under test
        await supervisor.supervise(self.message)
        return self

    @property
    def codes(self) -> list[str]:
        return [frame.data.error.code for frame in self.publisher.published if frame.data.error]


@pytest.fixture
def old_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    """The versions every worker released before the fence supports."""
    monkeypatch.setattr(job_env, "SUPPORTED_SPEC_MAJORS", OLD_MAJORS)


RUNS = [
    pytest.param(block(fixed_definition()), {}, id="standalone"),
    pytest.param(f"[a:0.0:{ORDINARY}, m:0.0:{MEMBER};required]", {}, id="member-and-sibling"),
    pytest.param(MARK, {}, id="marked-fusion"),
    pytest.param(MEMBER, {"result_prefix": PREFIX, "exclusive": True}, id="run-candidate"),
    pytest.param(quote_plus(MEMBER), {"shape": "direct"}, id="encoded-direct"),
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
@pytest.mark.usefixtures("old_worker")
@pytest.mark.parametrize("options", [{}, {"result_prefix": PREFIX, "exclusive": True}])
async def test_an_older_worker_still_runs_an_ordinary_run(options: dict[str, Any]) -> None:
    """Control: the refusal above is the version's, not a delivery that never arrived."""
    run = await _Delivered(encode_message(TOPIC, ORDINARY, 60, **options)).supervised()

    assert "unsupported_spec_version" not in run.codes
    assert [env[job_env.EXPRESSION] for env, _ in run.launcher.launched] == [ORDINARY]


@pytest.mark.asyncio
@pytest.mark.parametrize(("url4", "options"), RUNS)
async def test_a_current_worker_runs_it(url4: str, options: dict[str, Any]) -> None:
    """Control: the same message starts one child where the version is known."""
    run = await _Delivered(encode_message(TOPIC, url4, 60, **options)).supervised()

    assert "unsupported_spec_version" not in run.codes
    assert [env[job_env.EXPRESSION] for env, _ in run.launcher.launched] == [url4]


@pytest.mark.asyncio
@pytest.mark.usefixtures("old_worker")
async def test_a_router_sent_to_the_app_is_refused_by_an_older_worker() -> None:
    """The whole path of a raw ``GET /?q=``: the App admits and queues it, the worker refuses it."""
    harness = _Harness()
    url4 = block(fixed_definition())
    app = harness.app()
    app.state.settings = app.state.settings.model_copy(
        update={"advertised_capabilities": ["router-v1", "router-placement-v1"]}
    )

    await _start(app, url4, TOPIC)

    (message,) = harness.queue.published
    assert json.loads(message)[job_env.EXPRESSION] == url4
    run = await _Delivered(message).supervised()
    assert (run.codes, run.launcher.launched) == (["unsupported_spec_version"], [])

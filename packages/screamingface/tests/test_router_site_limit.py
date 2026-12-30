"""One submitted expression declares at most 256 Routers, counted before it is sent (C16).

FEATURE: Router Recipe extension (contracts C9, C16; test plan row 241).
STORY: as a caller, I learn that an expression holds too many Routers before a Run exists.

INVARIANT: a Router counts once per position in the text the Engine executes. A second use of the
same text, an iteration row, a closed gate or an empty iteration does not change the count.
WHY the public Client: each case must show that the request was, or was not, made. A recording
``run_transport`` stands for ``POST /runs`` and a mock HTTP transport for every other request.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from typing import Any, Literal

import httpx
import pytest
from url4 import RelExpr, Text, render

import screamingface as sf
from screamingface._evaluation.candidate import compile_candidate
from screamingface._evaluation.linking import link_candidate

type Mode = Literal["sync", "async"]

LIMIT = 256
MODEL = "openai/gpt-5"
# WHY literal routes: the wire spelling is the oracle, so a wrong product constant fails here.
ADMIT = "/ensemble/router/v1/admit"
CANDIDATE = "/benchmarks/candidate"
MEMBER = "/ensemble/corrective/v1/member"
ROLE = "/ensemble/corrective/v1/role"
ANSWER = "/ensemble/router/v1/answer"
CHAT = ("POST", "/v1/chat/completions")
CAPABILITIES = ("GET", "/v1/capabilities")
BENCHMARK = ("GET", "/v1/benchmarks/b")
MODES: tuple[Mode, Mode] = ("sync", "async")
# WHY a marked intent: a refusal must not repeat any of the caller's text.
CALLER_TEXT = "callertext"


def _sites(count: int, *, reads: str = "$input") -> str:
    return ", ".join(
        f"s{n}:0.0:{ADMIT}?binding=router_{n + 1000}&q=({reads})!'{CALLER_TEXT}'"
        for n in range(count)
    )


def _group(count: int, *, reads: str = "$input") -> str:
    return f"({_sites(count, reads=reads)})!'done'"


def _carrier(route: str, text: str) -> str:
    return render(RelExpr(path=route, context="$input", intent=Text(text)))


def _candidate(*extra: str) -> str:
    """The text of a plain Model Candidate, with ``extra`` source values that nothing reads."""
    text = compile_candidate(sf.Model(MODEL)).url4
    added = "".join(f"extra{n}:0.0:{value}, " for n, value in enumerate(extra))
    return text.replace("(", "(" + added, 1)


def _router() -> sf.Router:
    return sf.Router(
        classifier=sf.RegexClassifier([["a", "x"]]),
        policy=sf.RoutingPolicy(match="exact"),
        select="one",
        candidates={"a": {"model": MODEL}},
        name="r",
    )


def _benchmark(*extra: str, uses: int = 1) -> str:
    calls = [f"use{n}:0.0:{CANDIDATE}(q{n})!'$candidate'" for n in range(uses)]
    calls += [f"extra{n}:0.0:{value}" for n, value in enumerate(extra)]
    return f"({', '.join(calls)})!'$use0'"


def _evaluation(*extra: str, candidate: str | None = None, uses: int = 1) -> str:
    return link_candidate(candidate or _candidate(), _benchmark(*extra, uses=uses)).url4


class _Submitted(Exception):
    """The expression reached ``POST /runs``."""


def _no_run(*_: Any) -> Any:
    raise AssertionError("no Run exists")


class _Sync:
    urls: tuple[str, ...] = ()
    follow_run = cancel_run = staticmethod(_no_run)

    def register_run(self, evaluation: Any, candidates: Any, **options: Any) -> str:
        self.urls = tuple(candidate.url4 for candidate in candidates)
        raise _Submitted

    def close(self) -> None:
        return None


class _Async:
    urls: tuple[str, ...] = ()
    follow_run = cancel_run = staticmethod(_no_run)

    async def register_run(self, evaluation: Any, candidates: Any, **options: Any) -> str:
        self.urls = tuple(candidate.url4 for candidate in candidates)
        raise _Submitted

    async def close(self) -> None:
        return None


class _Engine:
    """A mocked Engine; ``benchmark`` is the expression its one Benchmark serves."""

    def __init__(self, benchmark: str = "") -> None:
        self.requests: list[tuple[str, str]] = []
        self.bodies: list[bytes] = []
        self._benchmark = benchmark

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append((request.method, request.url.path))
        self.bodies.append(request.content)
        body = self._answers().get(request.url.path)
        return httpx.Response(418, json={}) if body is None else httpx.Response(200, json=body)

    def _answers(self) -> dict[str, dict[str, Any]]:
        return {
            "/v1/capabilities": {
                "object": "engine_capabilities",
                "contract": "engine-capabilities-v1",
                "capabilities": ["router-placement-v1", "router-v1"],
            },
            "/v1/benchmarks/b": {
                "schema": "screamingface.benchmark.v1",
                "id": "b",
                "title": "B",
                "description": "d",
                "case_count": 1,
                "url4": self._benchmark,
                "revision": "r",
            },
            "/v1/models": {
                "object": "list",
                "data": [
                    {
                        "id": MODEL,
                        "object": "model",
                        "owned_by": "openai",
                        "supported_parameters": [],
                        "supported_tools": [],
                        "unsupported_parameter_behavior": "reject",
                        "parameter_contract_url": "/v1/model-parameters",
                    }
                ],
            },
            "/v1/model-parameters": {
                "schema_version": 1,
                "contract_id": "c",
                "model": {"id": MODEL, "gateway_provider": "openai", "upstream_id": "u"},
                "context": {"scope": "s", "auth_mode": "none", "revision": "r"},
                "freshness": {"stale": False, "degraded": False},
                "parameters": {},
                "tools": {},
                "transport": {},
            },
        }


def _call(
    mode: Mode, engine: _Engine, act: Callable[[Any], Any]
) -> tuple[Exception | None, tuple[str, ...]]:
    """``act`` on a Client of ``mode``: the error it raised and the texts it submitted."""
    options: dict[str, Any] = {
        "engine_url": "http://engine.test",
        "http_transport": httpx.MockTransport(engine),
        # The Scoreboard knows no score, so a replay runs the url4 it was given.
        "scoreboard_transport": httpx.MockTransport(lambda _: httpx.Response(404)),
        "save_results": False,
    }
    if mode == "sync":
        sync: Any = _Sync()
        with sf.Client(**options, run_transport=sync) as client:
            return _error(lambda: act(client)), sync.urls
    transport: Any = _Async()

    async def run() -> None:
        async with sf.AsyncClient(**options, run_transport=transport) as client:
            await act(client)

    return _error(lambda: asyncio.run(run())), transport.urls


def _error(act: Callable[[], Any]) -> Exception | None:
    try:
        act()
    except Exception as exc:  # the caller asserts the exact type
        return exc
    return None


def _assert_refused(error: Exception | None, count: int) -> None:
    assert isinstance(error, sf.PlanningError), repr(error)
    assert (error.code, error.permanent) == ("router_definition_invalid", True)
    assert re.findall(r"\d+", error.message) == [str(count), str(LIMIT)]
    assert (error.hint, error.details, error.__cause__) == (None, None, None)
    shown = "".join(error._render_traceback_())
    assert not any(word in shown for word in (CALLER_TEXT, "router_1", "/ensemble", "$"))


def _evaluate(url4: str, mode: Mode = "sync", **options: Any) -> tuple[Any, _Engine, Any]:
    engine = _Engine()
    # A replay names its text ``url4``; an ordinary evaluation passes it first.
    first = () if "pinned_cache" in options else (sf.Url4(url4),)
    named = options if first else {**options, "url4": url4}
    error, urls = _call(mode, engine, lambda client: client.evaluate(*first, **named))
    return error, engine, urls


def _assert_sent(url4: str, mode: Mode = "sync", **options: Any) -> None:
    error, _, urls = _evaluate(url4, mode, **options)
    assert isinstance(error, _Submitted), repr(error)
    assert urls == (url4,)


def _assert_not_sent(url4: str, count: int, mode: Mode = "sync", **options: Any) -> None:
    error, engine, urls = _evaluate(url4, mode, **options)
    _assert_refused(error, count)
    assert (engine.requests, urls) == ([], ())


# Each form holds ``count`` Routers in one source value of the outer expression.
FORMS: dict[str, Callable[[int], str]] = {
    "deferred group": _group,
    "nested group": lambda n: f"(inner:0.0:{_group(n)})!'$inner'",
    "two iteration rows": lambda n: f"(('a', 'b')*({_sites(n)})!'$s1')!'z'",
    "empty iteration": lambda n: f"(/rows()!'q'*({_sites(n)})!'$s1')!'z'",
    # Positions count, not names: the Engine refuses the repeated name by itself (C9).
    "one shared binding": lambda n: re.sub(r"router_\d+", "router_1", _group(n)),
    # A declared Router with a broken C2 envelope still counts (C9).
    "broken envelope": lambda n: _group(n).replace(CALLER_TEXT, '{"schema": "router-spec.v1"}'),
    "literal candidate text": lambda n: _carrier(CANDIDATE, _group(n)),
    "corrective member": lambda n: _carrier(MEMBER, _group(n)),
    "corrective role": lambda n: _carrier(ROLE, _group(n)),
    "router answer": lambda n: _carrier(ANSWER, _group(n)),
}


@pytest.mark.parametrize("form", FORMS)
def test_every_executed_position_counts_even_when_nothing_reads_it(form: str) -> None:
    _assert_sent(_evaluation(FORMS[form](LIMIT)))
    _assert_not_sent(_evaluation(FORMS[form](LIMIT + 1)), LIMIT + 1)


# Each value calls the Router's own path and declares no Router: C9 needs one executed expression
# with exactly one literal ``binding=router_N`` and an intent that is known before the run.
UNDECLARED = {
    "plain read": ADMIT,
    "read with a context": f"(a='1')!{ADMIT}",
    "read with a binding": f"(a='1')!{ADMIT}?binding=router_9",
    "iteration reducer": f"(('a', 'b')*(/m($item)!'q')!'$1')!{ADMIT}?binding=router_9",
    "no binding": f"{ADMIT}(fixed)!'x'",
    "binding zero": f"{ADMIT}?binding=router_0&q=(fixed)!'x'",
    "binding with a leading zero": f"{ADMIT}?binding=router_01&q=(fixed)!'x'",
    "another name": f"{ADMIT}?binding=model_1&q=(fixed)!'x'",
    "another key": f"{ADMIT}?name=router_9&q=(fixed)!'x'",
    "one parameter more": f"{ADMIT}?binding=router_9&x=1&q=(fixed)!'x'",
    "binding given twice": f"{ADMIT}?binding=router_9&binding=router_9&q=(fixed)!'x'",
    "raw dollar": f"{ADMIT}?binding=router_9&q=(fixed)!'cost $ 5'",
    "runtime intent": f"(a:0.0:/m(q)!'x', r:0.0:{ADMIT}?binding=router_9&q=(fixed)!'$a')!'$r'",
}


@pytest.mark.parametrize("value", UNDECLARED.values(), ids=UNDECLARED)
def test_a_call_that_declares_no_router_does_not_count(value: str) -> None:
    # INVARIANT: the SDK refuses only what C9 declares; the Engine judges every other call.
    _assert_sent(_evaluation(_group(LIMIT), value))
    _assert_not_sent(_evaluation(_group(LIMIT + 1), value), LIMIT + 1)


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("detach", [False, True])
def test_reads_of_the_router_path_alone_are_sent(mode: Mode, detach: bool) -> None:
    _assert_sent(_evaluation(*[ADMIT] * (LIMIT + 1)), mode, detach=detach)


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize(
    "options",
    [
        pytest.param({}, id="attached"),
        pytest.param({"detach": True}, id="detached"),
        pytest.param({"capture": True, "answer_seed": 3, "use_cache": True}, id="captured"),
    ],
)
def test_a_raw_outer_expression_is_refused_before_any_request(
    mode: Mode, options: dict[str, Any]
) -> None:
    _assert_sent(_evaluation(_group(200), _group(56)), mode, **options)
    _assert_not_sent(_evaluation(_group(200), _group(57)), 257, mode, **options)


@pytest.mark.parametrize("mode", MODES)
def test_a_replay_from_a_kept_copy_is_refused_before_any_request(mode: Mode) -> None:
    pinned = "5f0c4f0e-7a51-4c0c-9a4e-1c1f2f8f9a10"
    _assert_sent(_evaluation(_group(LIMIT)), mode, pinned_cache=pinned)
    _assert_not_sent(_evaluation(_group(LIMIT + 1)), LIMIT + 1, mode, pinned_cache=pinned)


def test_one_candidate_text_used_twice_counts_once() -> None:
    candidate = _candidate(_group(200))
    _assert_sent(_evaluation(_group(56), candidate=candidate, uses=2))
    _assert_not_sent(_evaluation(_group(57), candidate=candidate, uses=2), 257)


@pytest.mark.parametrize("route", [MEMBER, ROLE])
def test_a_corrective_carrier_inside_a_candidate_counts(route: str) -> None:
    # WHY this input name: a compiled member reads it, and only the member's own scope binds it.
    def linked(count: int) -> str:
        text = _group(count, reads="$_sf_recipe_input")
        return _evaluation(candidate=_candidate(_carrier(route, text)))

    _assert_sent(linked(LIMIT))
    _assert_not_sent(linked(LIMIT + 1), LIMIT + 1)


def test_a_compiled_router_adds_one_to_the_outer_count() -> None:
    router = compile_candidate(_router()).url4
    _assert_sent(_evaluation(_group(255), candidate=router, uses=2))
    _assert_not_sent(_evaluation(_group(256), candidate=router, uses=2), 257)


@pytest.mark.parametrize(
    "value",
    [
        pytest.param(_carrier("/" + MODEL, _group(LIMIT + 1)), id="prompt text"),
        pytest.param(render(Text(_group(LIMIT + 1))), id="quoted text"),
        pytest.param(_carrier(CANDIDATE, _group(LIMIT + 1) + ")"), id="text that does not parse"),
    ],
)
def test_text_that_is_not_executed_does_not_count(value: str) -> None:
    _assert_sent(_evaluation(value, _group(LIMIT)))


@pytest.mark.parametrize("detach", [False, True])
@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize(
    ("recipes", "own"),
    [
        pytest.param([sf.Model(MODEL, name="a"), sf.Model(MODEL, name="b")], [0, 0], id="equal"),
        pytest.param([sf.Model(MODEL, name="a"), _router()], [0, 1], id="second holds more"),
        pytest.param([_router(), sf.Model(MODEL, name="a")], [1, 0], id="first holds more"),
    ],
)
def test_a_recipe_is_refused_after_its_benchmark_is_read_and_before_its_run(
    recipes: list[sf.Recipe], own: list[int], mode: Mode, detach: bool
) -> None:
    def evaluate(count: int) -> tuple[Any, _Engine, Any]:
        engine = _Engine(_benchmark(_group(count)))
        error, urls = _call(
            mode, engine, lambda client: client.evaluate(recipes, benchmark="b", detach=detach)
        )
        return error, engine, urls

    # INVARIANT: the limit is per submitted expression; the two hold more than 256 together.
    outer = LIMIT - max(own)
    error, _, urls = evaluate(outer)
    assert isinstance(error, _Submitted), repr(error)
    assert [url4.count(f"{ADMIT}?") for url4 in urls] == [outer + count for count in own]

    error, engine, urls = evaluate(outer + 1)
    _assert_refused(error, LIMIT + 1)
    assert (engine.requests, urls) == ([BENCHMARK], ())


def _chat_text(count: int, *more: str) -> str:
    """A Router Candidate; its block holds ``count - 1`` other Routers and the values ``more``."""
    opening = "(router_1_block:0.0:("
    text = compile_candidate(_router()).url4
    assert opening in text
    sources = [_sites(count - 1)] if count > 1 else []
    sources += [f"more{n}:0.0:{value}" for n, value in enumerate(more)]
    return text.replace(opening, f"{opening}{', '.join(sources)}, ", 1)


def _chat(url4: str, mode: Mode = "sync", action: str = "create") -> tuple[Any, _Engine]:
    engine = _Engine()

    def act(client: Any) -> Any:
        if action == "endpoint":
            return client.chat.endpoint(sf.Url4(url4))
        return client.chat.completions.create("hi", model=sf.Url4(url4))

    return _call(mode, engine, act)[0], engine


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("action", ["create", "endpoint"])
def test_chat_text_is_refused_before_any_request(mode: Mode, action: str) -> None:
    error, engine = _chat(_chat_text(LIMIT), mode, action)
    assert not isinstance(error, sf.PlanningError), repr(error)
    assert engine.requests == ([CAPABILITIES, CHAT] if action == "create" else [CAPABILITIES])

    error, engine = _chat(_chat_text(LIMIT + 1), mode, action)
    _assert_refused(error, LIMIT + 1)
    assert engine.requests == []


def test_chat_does_not_count_calls_that_declare_no_router() -> None:
    # A value in a group of its own stands below the root, where C12 already refuses it.
    others = [value for value in UNDECLARED.values() if not value.startswith("(")]
    for text in (_chat_text(1, *[ADMIT] * LIMIT), _chat_text(LIMIT, *others)):
        _, engine = _chat(text)
        assert engine.requests == [CAPABILITIES, CHAT]

    error, engine = _chat(_chat_text(LIMIT + 1, *others))
    _assert_refused(error, LIMIT + 1)
    assert engine.requests == []


def test_chat_counts_a_literal_candidate_text_inside_the_recipe() -> None:
    _, engine = _chat(_candidate(_carrier(CANDIDATE, _group(LIMIT, reads="fixed"))))
    assert engine.requests == [CHAT]

    error, engine = _chat(_candidate(_carrier(CANDIDATE, _group(LIMIT + 1, reads="fixed"))))
    _assert_refused(error, LIMIT + 1)
    assert engine.requests == []


def test_chat_leaves_a_carrier_that_reads_its_input_to_the_engine() -> None:
    # WHY sent: chat binds ``$input`` when it runs, so this text does not exist before that (C9).
    _, engine = _chat(_candidate(_carrier(CANDIDATE, _group(LIMIT + 1, reads="$input"))))
    assert engine.requests == [CHAT]


def test_chat_counts_the_candidate_it_sends_and_not_the_evaluation_around_it() -> None:
    _, engine = _chat(_evaluation(_group(LIMIT + 1)))
    assert engine.requests == [CHAT]
    assert ADMIT.encode() not in engine.bodies[0]


def test_chat_leaves_text_that_does_not_parse_to_the_engine() -> None:
    _, engine = _chat(_group(LIMIT + 1) + ")")
    assert engine.requests == [CHAT]

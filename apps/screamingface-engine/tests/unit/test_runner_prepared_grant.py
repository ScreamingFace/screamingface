"""Where a warm child's run gets its prepared Router input authority (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs: the grant the worker's begin returned reaches the run's
executor as its authority, from the RUN_SPEC alone.
INVARIANT: a run with a grant opens its authority on the run's own NATS URL with exactly that
grant; a run without one has no authority, so a prepared root is refused before anything runs.
INVARIANT: the grant never enters the run's environment.
"""

from __future__ import annotations

import io
import os
from decimal import Decimal
from typing import Any

import pytest
from test_runner_settlement import _ending, _executor, _Publisher, _Sink

from screamingface_engine import child_protocol, job_env
from screamingface_engine.runner import main

GRANT = "v1.grant-body.grant-mac"
NATS_URL = "nats://nats.test:4222"
RUN_ENV = {
    job_env.TOPIC: "t-prepared",
    job_env.EXPRESSION: "'hi'",
    job_env.RECLAIM_OWNER: "worker",
    job_env.NATS_URL: NATS_URL,
}


class _Opener:
    """Stands in for `prepared_input_opener`: records each opening it is asked for."""

    def __init__(self) -> None:
        self.opened: list[tuple[str, str]] = []
        self.context = object()

    def __call__(self, nats_url: str, grant: str) -> object:
        self.opened.append((nats_url, grant))
        return self.context


def _warm_run(monkeypatch: pytest.MonkeyPatch, grant: str | None) -> tuple[_Opener, dict[str, Any]]:
    """One warm child through `warm_main`, its spec carrying ``grant``; what the executor got."""
    for name, value in RUN_ENV.items():
        monkeypatch.setenv(name, value)
    # WHY set first: the child writes this one itself, and monkeypatch restores what it set.
    monkeypatch.setenv(job_env.IO_CONCURRENCY, "1")
    monkeypatch.delenv(job_env.TRACEPARENT, raising=False)
    read_fd, write_fd = os.pipe()
    monkeypatch.setenv(child_protocol.CONTROL_FD_ENV, str(write_fd))
    spec = child_protocol.encode_spec(dict(RUN_ENV), io_concurrency=1, grant=grant)
    monkeypatch.setattr(main.sys, "stdin", io.TextIOWrapper(io.BytesIO(spec)))
    built: dict[str, Any] = {}

    async def warm_up(environ: Any) -> main.WarmState:
        del environ
        return main.WarmState(publisher=_Publisher(), world_ok=True)

    def build_executor(env: Any, *args: Any, **kwargs: Any) -> Any:
        del args
        built.update(kwargs, environ=dict(env))
        return _executor(Decimal("1"))

    opener = _Opener()
    monkeypatch.setattr(main, "warm_up", warm_up)
    monkeypatch.setattr(main, "build_executor", build_executor)
    monkeypatch.setattr(main, "prepared_input_opener", opener)
    monkeypatch.setattr(main, "span_sink", lambda env: _Sink())
    monkeypatch.setattr(main, "run", _ending("succeeded"))

    with pytest.raises(SystemExit) as exited:
        main.warm_main()

    assert exited.value.code == 0
    os.close(read_fd)
    return opener, built


def test_a_granted_run_opens_its_authority_with_its_grant(monkeypatch: pytest.MonkeyPatch) -> None:
    opener, built = _warm_run(monkeypatch, GRANT)

    assert opener.opened == [(NATS_URL, GRANT)]
    assert built["prepared_inputs"] is opener.context


def test_a_run_without_a_grant_has_no_authority(monkeypatch: pytest.MonkeyPatch) -> None:
    opener, built = _warm_run(monkeypatch, None)

    assert opener.opened == []
    assert built["prepared_inputs"] is None


def test_the_grant_never_enters_the_runs_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    _, built = _warm_run(monkeypatch, GRANT)

    assert GRANT not in built["environ"].values()
    assert GRANT not in os.environ.values()

"""A started run over the Router limits, through the real executor (C9, C16).

FEATURE: Router Recipe extension. The run's own scan names a repeated binding and site 257 before
it opens the prepared input authority or a frozen copy, evaluates URL4 or calls the Gateway, so a
start that reached the queue without a registration costs nothing.
"""

from __future__ import annotations

import dataclasses

import pytest
from router_block_support import SCOPE
from router_limit_support import LIMITED, names, prepared, start
from test_router_capture_guard_integration import _Copies
from test_router_prepared_executor import _execute, _stored
from test_router_prepared_run import _Opener

from screamingface_engine.world import connector
from url4.core.errors import ResolutionError

pytestmark = pytest.mark.asyncio

CAPTURE = dataclasses.replace(SCOPE, capture=True)


@pytest.mark.parametrize("url4", LIMITED.values(), ids=LIMITED.keys())
async def test_a_run_over_a_router_limit_opens_and_calls_nothing(url4: str) -> None:
    gateway, opener = _Copies(), _Opener(_stored())

    run = await _execute(gateway, url4, opener, scope=CAPTURE)

    assert isinstance(run.error, ResolutionError)
    assert (run.error.code, run.error.permanent) == ("router_definition_invalid", True)
    assert run.frames == []
    assert (opener.entered, opener.authority.authorized, opener.authority.reads) == (0, [], [])
    assert (gateway.copies, gateway.calls()) == ([], [])


async def test_a_run_with_256_routers_reads_its_definitions_and_opens_its_copy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(connector, "engine_version", lambda: "9.9.9")
    gateway, opener = _Copies(), _Opener(_stored())

    run = await _execute(
        gateway, start([prepared(name) for name in names(256)]), opener, scope=CAPTURE
    )

    # INVARIANT: the counters above are zero because of the refusal, not the harness.
    assert getattr(run.error, "code", None) != "router_definition_invalid"
    assert opener.entered == 1
    assert opener.authority.reads != []
    assert gateway.copies != []

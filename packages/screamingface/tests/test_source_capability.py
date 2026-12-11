"""SE-7 and SE-8 (units): the capability id of a SyftHub source, and the checks of a run.

FEATURE: SyftHub sources in sf.evaluate (docs/spec/2026-12-03-syfthub-search-route.md, D16.5
and D16.6; docs/plan/2026-12-05-syfthub-search-route.md, U10, PD41 and PD42).
Offline: no request.
"""

from __future__ import annotations

import re

import pytest
from _combine_flow_fixtures import flow_operators
from _router_capability_fixtures import router
from test_source_results import _candidate

import screamingface as sf
from screamingface._evaluation.candidate import compile_candidate
from screamingface._evaluation.capability_requirements import (
    SYFTHUB_SOURCE,
    capabilities_for,
    chat_capabilities,
)
from screamingface._evaluation.source_run import (
    SOURCE_NO_CAPTURE,
    SOURCE_NO_REPLAY,
    SOURCE_TOKEN_NEEDED,
    check_source_run,
    has_source,
)

M = "openai/gpt-4o-mini"
SOURCE = sf.DataSource("syfthub/nasa/news", query=sf.REQUEST)


def test_the_capability_id_is_the_engine_id() -> None:
    assert SYFTHUB_SOURCE == "syfthub-source-v1"


def test_capabilities_for_adds_the_source_id_only_for_a_source() -> None:
    assert capabilities_for(("model",), frozen_copy=False) == frozenset()
    assert capabilities_for(("model",), frozen_copy=True) == frozenset()
    assert capabilities_for(("model",), frozen_copy=False, source=True) == {SYFTHUB_SOURCE}
    assert capabilities_for(("router",), frozen_copy=True, source=True) == {
        "router-v1",
        "classify-frozen-copy-v1",
        SYFTHUB_SOURCE,
    }
    assert capabilities_for(("router",), frozen_copy=False) == {"router-v1"}


@pytest.mark.parametrize(
    "recipe",
    [
        sf.Model(M, context=[SOURCE]),
        sf.Fanout([sf.DataSource("syfthub/nasa/news", query="what happened"), sf.Model(M)])
        >> sf.Synthesize(M),
        SOURCE >> sf.Model(M),
    ],
)
def test_chat_capabilities_finds_a_source_in_the_metadata(recipe: sf.Recipe) -> None:
    assert chat_capabilities(compile_candidate(recipe, operators=flow_operators()).url4) == {
        SYFTHUB_SOURCE
    }


def test_chat_capabilities_asks_nothing_for_text_with_no_source_metadata() -> None:
    hand_written = (
        "(model_1:0.0:/anthropic/claude-haiku-4-5(/syfthub(nasa/news)!'$input')!'Answer: $input')"
        "!'$model_1'"
    )
    assert chat_capabilities(hand_written) == frozenset()
    assert chat_capabilities("openrouter/a") == frozenset()
    assert chat_capabilities(compile_candidate(sf.Model(M)).url4) == frozenset()
    assert chat_capabilities(compile_candidate(router()).url4) == {"router-v1"}


def test_has_source_reads_the_operations() -> None:
    assert has_source(_candidate(sf.Model(M, context=[SOURCE]))) is True
    assert has_source(_candidate(sf.Model(M))) is False


def test_a_run_with_no_source_passes_every_check() -> None:
    assert (
        check_source_run([_candidate(sf.Model(M))], source_auth=None, capture=True, replay=True)
        is False
    )


def test_a_source_with_a_token_passes() -> None:
    plain = _candidate(sf.Model(M))
    sourced = _candidate(sf.Model(M, context=[SOURCE]))
    assert check_source_run([plain, sourced], source_auth="h:v", capture=False) is True


def test_the_checks_raise_in_the_order_of_pd41() -> None:
    sourced = [_candidate(sf.Model(M, context=[SOURCE]))]
    with pytest.raises(ValueError, match=re.escape(SOURCE_TOKEN_NEEDED)):
        check_source_run(sourced, source_auth=None, capture=False)
    with pytest.raises(ValueError, match=re.escape(SOURCE_NO_CAPTURE)):
        check_source_run(sourced, source_auth="h:v", capture=True)
    with pytest.raises(ValueError, match=re.escape(SOURCE_TOKEN_NEEDED)):
        check_source_run(sourced, source_auth=None, capture=True)
    with pytest.raises(ValueError, match=re.escape(SOURCE_NO_REPLAY)):
        check_source_run(sourced, source_auth=None, capture=False, replay=True)

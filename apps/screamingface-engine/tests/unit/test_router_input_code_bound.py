"""A prepared-input code never travels on an upstream row (contracts C4, C11; Unit 6).

FEATURE: Router Recipe extension, Unit 6 prepared inputs. STORY: as a Router author, a branch,
selector or classifier failure can never claim that my prepared question was unavailable or
invalid; only the Engine's own input reader says that, at phase ``input``.

INVARIANT: on the upstream-row path (`bounded_code`) ``router_input_unavailable`` and
``router_input_invalid`` read as ``upstream_error``, with the row's own permanence.
INVARIANT: the exclusion is private to that path: no shared code set grows, and the per-Case
fold and declared-code union keep their members.
"""

from __future__ import annotations

import json

import pytest
from router_support import (
    SELECTOR_MODEL,
    accepted,
    error_row,
    failed_call,
    fixed_definition,
    llm_definition,
    rows,
    text,
)
from test_router_decide import _SELECTOR, _decide, _scored

from screamingface_engine.benchmarks.failure_classes import UPSTREAM_FALLBACK_CODE
from screamingface_engine.error_text import (
    ENGINE_ERROR_CODES,
    ENGINE_RESERVED_CODES,
    ROUTER_CODES,
)
from screamingface_engine.world.router_evidence import RowFailure, bounded_code, read_error_row
from screamingface_engine.world.router_prepared_input import INPUT_INVALID, INPUT_UNAVAILABLE

_INPUT_CODES = (INPUT_UNAVAILABLE, INPUT_INVALID)


@pytest.mark.parametrize("code", _INPUT_CODES)
def test_an_input_code_is_bounded_to_upstream_error(code: str) -> None:
    assert bounded_code(code) == UPSTREAM_FALLBACK_CODE


@pytest.mark.parametrize("code", sorted(ROUTER_CODES))
def test_a_router_code_is_still_bounded_to_upstream_error(code: str) -> None:
    assert bounded_code(code) == UPSTREAM_FALLBACK_CODE


@pytest.mark.parametrize(
    "code", ["aigateway_http_503", "model_not_found", "router_input_missing", "invalid_params"]
)
def test_any_other_bounded_code_is_kept(code: str) -> None:
    # WHY `router_input_missing`: only the two reserved reader codes are excluded, not a prefix.
    assert bounded_code(code) == code


@pytest.mark.parametrize("code", _INPUT_CODES)
@pytest.mark.parametrize("retryable", [False, True], ids=["permanent", "transient"])
def test_an_error_row_carrying_an_input_code_reads_as_upstream_error(
    code: str, retryable: bool
) -> None:
    failure = read_error_row(error_row(code, retryable=retryable))

    assert failure == RowFailure(UPSTREAM_FALLBACK_CODE, permanent=not retryable)


def test_the_exclusion_widens_no_shared_code_set() -> None:
    # INVARIANT (C11): the reader codes stay outside the Engine's error and reserved sets, and the
    # Router's own code set is unchanged.
    assert not set(_INPUT_CODES) & ENGINE_ERROR_CODES
    assert not set(_INPUT_CODES) & ENGINE_RESERVED_CODES
    assert ROUTER_CODES == {
        "router_definition_invalid",
        "router_unsupported",
        "router_evidence_invalid",
    }


@pytest.mark.parametrize("code", _INPUT_CODES)
@pytest.mark.parametrize("permanent", [True, False], ids=["permanent", "transient"])
def test_a_scoring_classifier_failure_never_carries_an_input_code(
    code: str, permanent: bool
) -> None:
    failed = text({"failed": {"code": code, "permanent": permanent}})

    draft = _scored(fixed_definition(), failed)

    assert draft["failure"] == {
        "phase": "classify",
        "code": UPSTREAM_FALLBACK_CODE,
        "permanent": permanent,
    }


@pytest.mark.parametrize("code", _INPUT_CODES)
def test_a_failed_selector_call_never_carries_an_input_code(code: str) -> None:
    # WHY no attempt fact: with none, the recorded outcome's code is the one bounded (C8).
    refused = failed_call(_SELECTOR, SELECTOR_MODEL, code, attempted=False)

    draft = _decide(accepted(llm_definition()), rows(error_row(code)), *refused)

    assert draft["failure"] == {
        "phase": "classify",
        "code": UPSTREAM_FALLBACK_CODE,
        "permanent": True,
    }


@pytest.mark.parametrize("code", _INPUT_CODES)
def test_a_failed_selector_attempt_fact_never_carries_an_input_code(code: str) -> None:
    failed = failed_call(_SELECTOR, SELECTOR_MODEL, "upstream_error", fact_code=code)

    draft = _decide(accepted(llm_definition()), rows(error_row("upstream_error")), *failed)

    assert draft["failure"]["code"] == UPSTREAM_FALLBACK_CODE
    assert json.dumps(draft).count(code) == 0

"""Paid E2E for the E4b part 3 signal sources (recipes PRD RC#8, RC#9).

FEATURE: the declared logprob source reads the reply logprobs of a live OpenRouter model.
STORY: as a researcher, I run the README logprob recipe on the pinned model and see a finite value.
WHY paid: only a live OpenRouter call proves that the pinned model returns logprobs.
WHY no live refusal test (removed 2026-12-01, run 46635339913): it needed a model the gateway
catalog does not mark as refusing logprobs but which refuses them when called. OpenRouter's catalog
now lists logprobs per model, so the SDK's free parameter check refuses such a model before the
run starts. The run-time refusal (``logprobs_unsupported``) stays proven for free by the Engine's
``test_logprobs_unsupported_mapping.py`` and the gateway's
``test_openrouter_parameter_refusal_code.py``.
Runs only on the paid button (tests/conftest.py deselects tests/paid otherwise).
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Final

import pytest
from conftest import PaidStack

if TYPE_CHECKING:
    import screamingface as _sf

pytestmark = pytest.mark.paid

# Unit 1 ledger (docs/work/2026-10-15-e4b-signal-sources.md, "Unit 1 note"):
PINNED_LOGPROB_MODEL: Final = "openrouter/openai/gpt-4o-mini"
_BENCHMARK: Final = "inspect-gsm8k"  # short answers: the cheapest board with one Case
_PARAMS: Final[dict[str, int | float]] = {"max_tokens": 1024, "temperature": 0.0}


def _logprob_fusion(model: str) -> _sf.Recipe:
    import screamingface as sf

    return sf.Fanout(
        [sf.Model(model=model, params=_PARAMS)], signals={"lp": sf.Logprob("mean")}
    ) >> sf.ArgMax("lp")


def _evaluate_one_case(paid_stack: PaidStack, model: str, report_name: str) -> _sf.CaseResult:
    import screamingface as sf

    with sf.Client(engine_url=paid_stack.engine_url) as client:
        try:
            report = client.evaluate(
                _logprob_fusion(model), benchmark=_BENCHMARK, limit=1, progress=False
            )
        except sf.ScreamingFaceError as exc:
            pytest.fail(f"{model}: the run did not reach the model call — {exc}", pytrace=False)
    reports = paid_stack.log_dir / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    report.export(reports / f"{report_name}.json")  # debug evidence, as the smoke does
    cases = report.candidates.only.cases
    assert len(cases) == 1
    return cases[0]


def test_pinned_openrouter_model_returns_logprobs(paid_stack: PaidStack) -> None:
    case = _evaluate_one_case(paid_stack, PINNED_LOGPROB_MODEL, "signal_sources_pinned")

    assert [failure.code for failure in case.failures] == []
    combine = next(op.combine for op in case.operations or () if op.combine is not None)
    value = combine.members[0].signals["lp"]
    assert value is not None and math.isfinite(value) and value <= 0.0  # RC-3
    assert combine.declared == {"lp": {"source": "logprob", "form": "mean"}}

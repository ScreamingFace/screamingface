"""The idle limit of an open frozen copy is 8 days (OME-2141).

WHY this file exists: a Candidate of a detached Run runs up to 7 days (OME-2085). The sweep
marks an open copy `abandoned` when the copy gets no new entry for the idle time. If the idle
time is shorter than the longest Candidate, the sweep abandons the copy of a Candidate that is
still in progress. These tests keep the settings default above that limit, and keep the chart
value equal to the settings default.
Spec: docs/spec/2026-12-07-frozen-copy-idle-detached-candidate.md.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from aigateway.config import Settings

_APP_ROOT = Path(__file__).resolve().parents[2]
_CHART = _APP_ROOT / "charts" / "aigateway"
_IDLE_VAR = "AIGW_FROZEN_COPY_OPEN_IDLE_SECONDS"
# WHY: the longest Candidate of a detached Run is the 7-day Run deadline plus the driver's
# backstop and the worker's stop margins. The Engine keeps a record of such a run for its
# deadline + 1 h (`_DEADLINE_RECORD_SLACK`, OME-2085); the idle time must be longer than that.
_LONGEST_DETACHED_CANDIDATE_SECONDS = 7 * 86_400 + 3600


def _settings(**values: object) -> Settings:
    # WHY: _env_file=None stops a developer .env file from changing the result; the dict spread
    # keeps pyright quiet about the pydantic-settings init keyword (house pattern:
    # test_frozen_copy_sweep_settings.py).
    return Settings(**{"_env_file": None, **values})


def _default_idle_seconds(monkeypatch: pytest.MonkeyPatch) -> int:
    monkeypatch.delenv(_IDLE_VAR, raising=False)
    return _settings().frozen_copy_open_idle_seconds


def test_the_idle_default_is_8_days(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _default_idle_seconds(monkeypatch) == 691_200


def test_the_idle_default_is_longer_than_the_longest_detached_candidate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _default_idle_seconds(monkeypatch) > _LONGEST_DETACHED_CANDIDATE_SECONDS


def test_the_chart_idle_value_equals_the_settings_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    values = yaml.safe_load((_CHART / "values.yaml").read_text())
    chart_idle = values["config"]["frozenCopySweep"]["openIdleSeconds"]
    assert chart_idle == _default_idle_seconds(monkeypatch)

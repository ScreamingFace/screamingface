"""The upload's three settings: the store's budget, a run's file lifetime, the in-flight budget.

FEATURE: Case files by blob reference (OME-1970, PR 4).
INVARIANT: the store can always hold the largest file the upload route accepts, and the
in-flight budget can always admit one largest upload's reservation.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from aigateway.config import Settings
from aigateway.core.blob_limits import (
    ENTRY_OVERHEAD_BYTES,
    MAX_BLOB_UPLOAD_BYTES,
    SCOPE_OVERHEAD_BYTES,
    base64_length,
    upload_reservation_bytes,
)

# The smallest legal store: one largest upload's base64 plus one file's and one run's
# bookkeeping.
SMALLEST_STORE = base64_length(MAX_BLOB_UPLOAD_BYTES) + ENTRY_OVERHEAD_BYTES + SCOPE_OVERHEAD_BYTES


def test_the_defaults_hold_two_largest_files_for_one_run_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("AIGW_BLOB_STORE_MAX_BYTES", raising=False)
    monkeypatch.delenv("AIGW_BLOB_SCOPE_TTL_SECONDS", raising=False)

    settings = Settings()

    # Two largest files of one run: 2 × (20,000,000 + 1,024) + 1,024 = 40,003,072, plus room.
    assert settings.blob_store_max_bytes == 40_100_000
    assert (
        settings.blob_store_max_bytes
        >= 2 * (base64_length(MAX_BLOB_UPLOAD_BYTES) + ENTRY_OVERHEAD_BYTES) + SCOPE_OVERHEAD_BYTES
    )
    # 16 h run deadline + 20 min, the Engine's run capability lifetime (OME-2130).
    assert settings.blob_scope_ttl_seconds == 58_800


def test_both_settings_read_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AIGW_BLOB_STORE_MAX_BYTES", "64000000")
    monkeypatch.setenv("AIGW_BLOB_SCOPE_TTL_SECONDS", "3600")

    settings = Settings()

    assert settings.blob_store_max_bytes == 64_000_000
    assert settings.blob_scope_ttl_seconds == 3600


def test_a_store_smaller_than_one_largest_file_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AIGW_BLOB_STORE_MAX_BYTES", str(SMALLEST_STORE - 1))

    with pytest.raises(ValidationError, match="AIGW_BLOB_STORE_MAX_BYTES"):
        Settings()


def test_a_store_of_exactly_one_largest_file_is_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AIGW_BLOB_STORE_MAX_BYTES", str(SMALLEST_STORE))

    assert Settings().blob_store_max_bytes == SMALLEST_STORE


@pytest.mark.parametrize("name", ["AIGW_BLOB_STORE_MAX_BYTES", "AIGW_BLOB_SCOPE_TTL_SECONDS"])
def test_a_non_positive_value_is_refused(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    monkeypatch.setenv(name, "0")

    with pytest.raises(ValidationError):
        Settings()


@pytest.mark.parametrize(
    ("size", "encoded"), [(0, 0), (1, 4), (3, 4), (4, 8), (15_000_000, 20_000_000)]
)
def test_base64_length_is_four_characters_per_started_three_bytes(size: int, encoded: int) -> None:
    assert base64_length(size) == encoded


# --- the in-flight budget (review of #2067) ------------------------------------------------------

# The smallest legal in-flight budget: one largest upload's reservation.
SMALLEST_INFLIGHT = upload_reservation_bytes(MAX_BLOB_UPLOAD_BYTES)


def test_the_in_flight_default_runs_one_largest_upload_beside_smaller_ones(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("AIGW_BLOB_UPLOAD_INFLIGHT_MAX_BYTES", raising=False)

    budget: int = Settings().blob_upload_inflight_max_bytes

    assert budget == 60_000_000
    # One largest upload reserves 40,565,536; a second would need 81,131,072.
    assert SMALLEST_INFLIGHT <= budget < 2 * SMALLEST_INFLIGHT


def test_the_in_flight_budget_reads_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AIGW_BLOB_UPLOAD_INFLIGHT_MAX_BYTES", "90000000")

    assert Settings().blob_upload_inflight_max_bytes == 90_000_000


def test_an_in_flight_budget_below_one_largest_reservation_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # WHY: the largest legal upload could then never be admitted, only ever answered 503.
    monkeypatch.setenv("AIGW_BLOB_UPLOAD_INFLIGHT_MAX_BYTES", str(SMALLEST_INFLIGHT - 1))

    with pytest.raises(ValidationError, match="AIGW_BLOB_UPLOAD_INFLIGHT_MAX_BYTES"):
        Settings()


def test_an_in_flight_budget_of_exactly_one_largest_reservation_is_accepted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AIGW_BLOB_UPLOAD_INFLIGHT_MAX_BYTES", str(SMALLEST_INFLIGHT))

    assert Settings().blob_upload_inflight_max_bytes == SMALLEST_INFLIGHT


def test_one_largest_reservation_covers_the_measured_peak() -> None:
    # 15,000,000 bytes peaked at 40,000,138 bytes (tracemalloc, 30 Nov 2026): 2.667 per byte.
    assert SMALLEST_INFLIGHT == 40_565_536
    assert SMALLEST_INFLIGHT > 40_000_138

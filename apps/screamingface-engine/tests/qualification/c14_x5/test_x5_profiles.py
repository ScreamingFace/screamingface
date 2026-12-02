"""FEATURE: C14 X5 M1 freezes one ClaimFence protocol before fault schedules use it."""

from __future__ import annotations

import inspect
from collections.abc import Callable
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest
from x5_fence import (
    REFUSAL_PRIORITY,
    CapabilityBase,
    ClaimFence,
    InMemoryClaimFence,
    RefusalClass,
)


def _signature(method: Callable[..., object]) -> str:
    """Normalize future-annotation quotes without hiding spelling differences."""
    return str(inspect.signature(method)).replace("'", "")


def _as_frozen_protocol(fence: InMemoryClaimFence) -> ClaimFence:
    """Static assignment makes concrete drift a Pyright error, not only a runtime assertion."""
    return fence


def test_shared_protocol_has_exact_signatures_values_and_priority() -> None:
    expected = {
        "begin": (
            "(self, cap: CapabilityBase, claim_id: UUID, worker: str) -> ClaimGrant | ClaimRefusal"
        ),
        "release": (
            "(self, grant: ClaimGrant, router_binding: str, kind: PreparedKind) "
            "-> VerifiedInput | ClaimRefusal"
        ),
        "terminal": "(self, run_id: str, candidate: int, reason: str) -> None",
        "sweep": "(self, now: datetime) -> None",
    }

    for owner in (ClaimFence, InMemoryClaimFence):
        assert {name: _signature(getattr(owner, name)) for name in expected} == expected
    assert [item.value for item in RefusalClass] == [
        "superseded",
        "terminal",
        "expired",
        "revoked",
        "unavailable",
    ]
    assert REFUSAL_PRIORITY == (
        RefusalClass.TERMINAL,
        RefusalClass.SUPERSEDED,
        RefusalClass.EXPIRED,
        RefusalClass.REVOKED,
        RefusalClass.UNAVAILABLE,
    )


def test_capability_is_immutable() -> None:
    capability = CapabilityBase("run", 0, "refs", "cutoff", "inc", "key", "signature")

    with pytest.raises(FrozenInstanceError):
        setattr(capability, "run_id", "changed")


def test_m1_layout_has_no_package_or_basename_collision() -> None:
    directory = Path(__file__).parent
    technical = {
        "x5_ledger.py",
        "x5_oracles.py",
        "x5_fence.py",
        "x5_fence_controls.py",
        "test_x5_oracles.py",
        "test_x5_fence_contract.py",
        "test_x5_profiles.py",
    }
    assert not (directory / "conftest.py").exists()
    assert technical <= {path.name for path in directory.glob("*.py")}
    tests_root = directory.parents[1]
    assert list(tests_root.rglob("__init__.py")) == []
    candidates = tuple(directory.glob("*.py"))
    assert all(path.name.startswith(("x5_", "test_x5_")) for path in candidates)
    for path in candidates:
        assert len(list(tests_root.rglob(path.name))) == 1


def test_m1_files_stay_within_individual_and_combined_caps() -> None:
    directory = Path(__file__).parent
    caps = {
        "x5_ledger.py": 120,
        "x5_oracles.py": 240,
        "x5_fence.py": 360,
        "x5_fence_controls.py": 240,
        "test_x5_oracles.py": 300,
        "test_x5_fence_contract.py": 420,
        "test_x5_profiles.py": 150,
    }
    counts = {name: len((directory / name).read_text().splitlines()) for name in caps}
    assert all(counts[name] <= cap for name, cap in caps.items())
    assert sum(counts.values()) <= 1_830

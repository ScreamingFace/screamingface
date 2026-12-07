"""The gateway sizes its Case-file memory from its own container's memory limit (OME-2004, PR 3).

FEATURE: Case files by blob reference (OME-1970) share one memory total and one dispatch byte
budget. Both defaults were measured for the chart's 512 Mi pod.
STORY: as an operator, I give the gateway's pod 2 Gi and the gateway uses it, without anyone
editing an environment's values file (the owner has no access to the infrastructure repo).
INVARIANT under test: the limit is read from cgroup v2 ``memory.max``; 512 Mi derives exactly
today's measured defaults; an explicit environment value always wins; no readable limit keeps the
defaults; a limit too small for one call at the cap refuses startup instead of falling back to a
total bigger than the pod.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

import pytest

from aigateway.core import container_limits
from aigateway.core.blob_limits import (
    DEFAULT_BLOB_MEMORY_MAX_BYTES,
    DEFAULT_DISPATCH_INFLIGHT_MAX_BYTES,
    DEFAULT_RESOLVED_REQUEST_MAX_BYTES,
    dispatch_memory_bytes,
    smallest_blob_memory_total,
)
from aigateway.core.container_limits import (
    BlobMemorySizing,
    MemoryLimitTooSmallError,
    SizingSource,
    read_memory_limit_bytes,
    size_blob_memory,
)

MI: int = 1024 * 1024
GI: int = 1024 * MI
TI: int = 1024 * GI


def _memory_max(tmp_path: Path, content: str) -> Path:
    """A stand-in for ``/sys/fs/cgroup/memory.max`` holding ``content``, as the kernel writes it."""
    path: Path = tmp_path / "memory.max"
    path.write_text(content, encoding="ascii")
    return path


class _Warnings(logging.Handler):
    """Keep every warning's message, so a test can read what the gateway logged."""

    def __init__(self) -> None:
        """An empty message list."""
        super().__init__(level=logging.WARNING)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        """Keep the rendered message."""
        self.messages.append(record.getMessage())


def _sized(limit_bytes: int | None, **explicit: int) -> BlobMemorySizing:
    """Size the two values for ``limit_bytes`` at the default resolved-size cap."""
    return size_blob_memory(
        limit_bytes=limit_bytes,
        explicit_memory_max_bytes=explicit.get("memory"),
        explicit_dispatch_max_bytes=explicit.get("dispatch"),
        resolved_request_max_bytes=DEFAULT_RESOLVED_REQUEST_MAX_BYTES,
    )


# --- reading the limit -------------------------------------------------------------------------


def test_a_numeric_memory_max_is_the_limit_in_bytes(tmp_path: Path) -> None:
    # Docker `--memory 512m` writes 536870912 and a newline.
    assert read_memory_limit_bytes(_memory_max(tmp_path, "536870912\n")) == 536_870_912


@pytest.mark.parametrize(
    "content",
    [
        "max\n",  # no limit set
        "lots\n",  # garbage
        "",  # empty
        "0\n",  # no memory at all is not a limit a gateway can run in
        "-5\n",
    ],
)
def test_no_usable_limit_reads_as_none(tmp_path: Path, content: str) -> None:
    assert read_memory_limit_bytes(_memory_max(tmp_path, content)) is None


def test_a_missing_memory_max_reads_as_none(tmp_path: Path) -> None:
    # WHY: a laptop, cgroup v1, or a pod without a limit has no such file.
    assert read_memory_limit_bytes(tmp_path / "absent" / "memory.max") is None


def test_an_unreadable_memory_max_reads_as_none(tmp_path: Path) -> None:
    # A directory where the file should be raises IsADirectoryError, an OSError, like EACCES.
    assert read_memory_limit_bytes(tmp_path) is None


def test_a_limit_above_the_machines_memory_is_clamped_to_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # WHY: Kubernetes accepts a limit bigger than the node. Sized from 1 TiB, the total would be
    # 989,339,281,177 bytes the node does not have.
    monkeypatch.setattr(container_limits, "physical_memory_bytes", lambda: 16 * GI)
    # WHY a handler on the module's own logger, not ``caplog``: `logs.configure` turns off
    # propagation on the ``aigateway`` logger, so its records may never reach the root logger.
    warnings: _Warnings = _Warnings()
    module_logger: logging.Logger = logging.getLogger(container_limits.__name__)
    module_logger.addHandler(warnings)
    try:
        limit: int | None = read_memory_limit_bytes(_memory_max(tmp_path, f"{TI}\n"))
    finally:
        module_logger.removeHandler(warnings)

    assert limit == 17_179_869_184
    assert len(warnings.messages) == 1
    assert "1,099,511,627,776" in warnings.messages[0]
    assert "17,179,869,184" in warnings.messages[0]


def test_a_limit_within_the_machines_memory_is_read_as_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(container_limits, "physical_memory_bytes", lambda: 16 * GI)

    assert read_memory_limit_bytes(_memory_max(tmp_path, f"{2 * GI}\n")) == 2 * GI


@pytest.mark.parametrize(("page_bytes", "pages"), [(-1, -1), (-1, 4096), (4096, -1), (0, 4096)])
def test_an_indeterminate_sysconf_leaves_the_cgroup_limit_intact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, page_bytes: int, pages: int
) -> None:
    # WHY (review of #2223): `os.sysconf` returns -1 for a value it cannot determine, without
    # raising, and -1 x -1 = 1 read as a 1-byte machine, clamping a 2 Gi limit to 1 byte.
    answers: dict[str, int] = {"SC_PAGE_SIZE": page_bytes, "SC_PHYS_PAGES": pages}
    monkeypatch.setattr(container_limits.os, "sysconf", answers.__getitem__)

    assert container_limits.physical_memory_bytes() is None
    assert read_memory_limit_bytes(_memory_max(tmp_path, f"{2 * GI}\n")) == 2 * GI


def test_an_unknown_machine_memory_leaves_the_limit_unclamped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # WHY fail open: a platform without `os.sysconf` keeps the behaviour from before the clamp.
    monkeypatch.setattr(container_limits, "physical_memory_bytes", lambda: None)

    assert read_memory_limit_bytes(_memory_max(tmp_path, f"{TI}\n")) == TI


# --- deriving the two values --------------------------------------------------------------------


def test_512_mi_derives_exactly_the_measured_defaults() -> None:
    # WHY: 262,000,000 / 40,000,000 were measured safe at 512 Mi (OME-1970 PR 6, #2164); the
    # derivation must not move a 512 Mi pod off them.
    sizing: BlobMemorySizing = _sized(512 * MI)

    assert sizing.memory_max_bytes == DEFAULT_BLOB_MEMORY_MAX_BYTES == 262_000_000
    assert sizing.dispatch_max_bytes == DEFAULT_DISPATCH_INFLIGHT_MAX_BYTES == 40_000_000
    assert sizing.memory_source is SizingSource.LIMIT
    assert sizing.limit_bytes == 536_870_912


def test_2_gi_derives_a_total_for_seven_calls_at_the_cap() -> None:
    # 2,147,483,648 - 274,870,912 reserve - 161,061,274 (10% of the 1,610,612,736 above 512 Mi,
    # rounded up) = 1,711,551,462; dispatch floor(1,711,551,462 / 7.7) = 222,279,410.
    sizing: BlobMemorySizing = _sized(2 * GI)

    assert sizing.memory_max_bytes == 1_711_551_462
    assert sizing.dispatch_max_bytes == 222_279_410
    assert sizing.memory_source is SizingSource.LIMIT
    assert sizing.dispatch_source is SizingSource.TOTAL
    # Seven calls at the 30,000,000-byte cap fit both (measured at 2 Gi: 7 at once, 924.3 MiB).
    assert 7 * dispatch_memory_bytes(30_000_000) <= sizing.memory_max_bytes
    assert 7 * 30_000_000 <= sizing.dispatch_max_bytes


def test_4_gi_derives_a_larger_total() -> None:
    sizing: BlobMemorySizing = _sized(4 * GI)

    assert sizing.memory_max_bytes == 3_644_286_745
    assert sizing.dispatch_max_bytes == 473_283_992


def test_no_readable_limit_keeps_the_defaults() -> None:
    sizing: BlobMemorySizing = _sized(None)

    assert sizing.limit_bytes is None
    assert sizing.memory_max_bytes == 262_000_000
    assert sizing.dispatch_max_bytes == 40_000_000
    assert sizing.memory_source is SizingSource.DEFAULT
    assert sizing.dispatch_source is SizingSource.DEFAULT


@pytest.mark.parametrize("limit_bytes", [2 * GI, 4 * GI, 64 * GI])
def test_a_derived_dispatch_budget_never_asks_for_more_than_its_total(limit_bytes: int) -> None:
    # INVARIANT: above the 40,000,000 floor, the budget's calls charged 7.7 x fit the total, so
    # the dispatch budget never admits calls the total must then hold back.
    sizing: BlobMemorySizing = _sized(limit_bytes)

    assert sizing.dispatch_max_bytes > DEFAULT_DISPATCH_INFLIGHT_MAX_BYTES
    assert dispatch_memory_bytes(sizing.dispatch_max_bytes) <= sizing.memory_max_bytes


@pytest.mark.parametrize("limit_bytes", [535_872_960, 512 * MI, 2 * GI, 64 * GI])
def test_a_derived_dispatch_budget_always_admits_one_call_at_the_cap(limit_bytes: int) -> None:
    # INVARIANT (the startup validator's, kept for derived values): a request the chat route
    # accepts at the resolved-size cap can always be admitted to dispatch.
    assert _sized(limit_bytes).dispatch_max_bytes >= DEFAULT_RESOLVED_REQUEST_MAX_BYTES


# --- explicit values win ------------------------------------------------------------------------


def test_explicit_values_win_over_the_limit() -> None:
    sizing: BlobMemorySizing = _sized(2 * GI, memory=300_000_000, dispatch=45_000_000)

    assert sizing.memory_max_bytes == 300_000_000
    assert sizing.dispatch_max_bytes == 45_000_000
    assert sizing.memory_source is SizingSource.ENV
    assert sizing.dispatch_source is SizingSource.ENV


def test_an_explicit_total_alone_sizes_the_dispatch_budget_from_that_total() -> None:
    # The values prod would set by hand at 2 Gi: 1,700,000,000 → floor(/ 7.7) = 220,779,220.
    sizing: BlobMemorySizing = _sized(512 * MI, memory=1_700_000_000)

    assert sizing.memory_max_bytes == 1_700_000_000
    assert sizing.memory_source is SizingSource.ENV
    assert sizing.dispatch_max_bytes == 220_779_220
    assert sizing.dispatch_source is SizingSource.TOTAL


def test_an_explicit_dispatch_budget_alone_keeps_the_derived_total() -> None:
    sizing: BlobMemorySizing = _sized(2 * GI, dispatch=45_000_000)

    assert sizing.memory_max_bytes == 1_711_551_462
    assert sizing.memory_source is SizingSource.LIMIT
    assert sizing.dispatch_max_bytes == 45_000_000
    assert sizing.dispatch_source is SizingSource.ENV


def test_an_explicit_total_starts_even_in_a_pod_too_small_to_derive_one() -> None:
    # WHY: the operator's value wins; the startup validator has already checked its floor.
    sizing: BlobMemorySizing = _sized(256 * MI, memory=262_000_000)

    assert sizing.memory_max_bytes == 262_000_000


# --- a limit too small --------------------------------------------------------------------------


def test_the_smallest_limit_that_derives_a_total_starts() -> None:
    # 261,002,048 (one call at the cap plus its file) + 274,870,912 reserve = 535,872,960.
    smallest: int = smallest_blob_memory_total(DEFAULT_RESOLVED_REQUEST_MAX_BYTES)

    assert smallest == 261_002_048
    assert _sized(535_872_960).memory_max_bytes == smallest


@pytest.mark.parametrize("limit_bytes", [535_872_959, 511 * MI, 256 * MI, 1])
def test_a_limit_too_small_for_one_call_at_the_cap_refuses_startup(limit_bytes: int) -> None:
    # WHY refuse, not fall back to 262,000,000: that default would let one call at the cap ask for
    # more than the pod holds, and the kernel would OOM-kill the gateway mid-call instead.
    with pytest.raises(MemoryLimitTooSmallError) as refused:
        _sized(limit_bytes)

    message: str = str(refused.value)
    assert f"{limit_bytes:,}" in message
    assert "535,872,960" in message, "names the smallest limit that starts"
    assert "AIGW_BLOB_MEMORY_MAX_BYTES" in message, "names the explicit way out"


def test_a_raised_resolved_size_cap_raises_the_smallest_limit() -> None:
    # A 50,000,000-byte cap: 385,000,000 + 50,000,000 + 2,048 = 435,002,048 of total, so the
    # smallest limit is 729,095,410 (696Mi, the 10% headroom above 512 Mi included) and a 512 Mi
    # pod refuses; 1 Gi derives 745,183,820.
    # The sizing step alone. `Settings` no longer checks the unset defaults against the cap, so an
    # operator who raises only the cap reaches this path too (`test_memory_sizing_wiring.py`).
    def sized(limit_bytes: int) -> BlobMemorySizing:
        """Size for ``limit_bytes`` with the resolved-size cap raised to 50,000,000."""
        return size_blob_memory(
            limit_bytes=limit_bytes,
            explicit_memory_max_bytes=None,
            explicit_dispatch_max_bytes=None,
            resolved_request_max_bytes=50_000_000,
        )

    with pytest.raises(MemoryLimitTooSmallError, match=r"729,095,410 bytes \(696Mi\)"):
        sized(512 * MI)
    assert sized(1 * GI).memory_max_bytes == 745_183_820
    assert sized(1 * GI).dispatch_max_bytes >= 50_000_000


_RECOMMENDED = re.compile(r"give the pod at least ([\d,]+) bytes \((\d+)Mi\)")


@pytest.mark.parametrize("cap", [30_000_000, 30_200_000, 50_000_000, 200_000_000])
def test_the_recommended_limit_starts_and_one_byte_less_refuses(cap: int) -> None:
    # STORY (review of #2223): an operator who raises the resolved-size cap follows the refusal's
    # "give the pod at least X". X must start, and so must its whole-MiB rounding, the unit a pod
    # limit is written in; one byte less must refuse, so X is the least, not merely enough. Before
    # the fix X forgot the 10% headroom above 512 Mi: 709,872,960 at a 50,000,000 cap, refused.
    def sized(limit_bytes: int) -> BlobMemorySizing:
        """Size for ``limit_bytes`` at the resolved-size ``cap``."""
        return size_blob_memory(
            limit_bytes=limit_bytes,
            explicit_memory_max_bytes=None,
            explicit_dispatch_max_bytes=None,
            resolved_request_max_bytes=cap,
        )

    with pytest.raises(MemoryLimitTooSmallError) as refused:
        sized(256 * MI)
    found: re.Match[str] | None = _RECOMMENDED.search(str(refused.value))
    assert found is not None, "the refusal names a limit in bytes and in Mi"
    recommended: int = int(found.group(1).replace(",", ""))
    recommended_mib: int = int(found.group(2))

    assert sized(recommended).memory_max_bytes >= smallest_blob_memory_total(cap)
    assert sized(recommended_mib * MI).memory_max_bytes >= smallest_blob_memory_total(cap)
    assert (recommended_mib - 1) * MI < recommended, "the Mi value is the least whole MiB"
    with pytest.raises(MemoryLimitTooSmallError):
        sized(recommended - 1)

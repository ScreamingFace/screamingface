"""Size the Case-file memory total and the dispatch budget from the pod's own memory limit.

FEATURE: Case files by blob reference (OME-1970) share one memory total (`core/blob_memory.py`,
``AIGW_BLOB_MEMORY_MAX_BYTES``) and one dispatch byte budget (`core/dispatch_budget.py`,
``AIGW_BLOB_DISPATCH_INFLIGHT_MAX_BYTES``). Their defaults were measured for a 512 Mi pod (OME-1970
PR 6, #2164). STORY (OME-2004, PR 3): prod runs the gateway in a 2 Gi pod but nobody here can edit
its values file, so the pod kept the 512 Mi values and ran one call at the resolved-size cap at a
time. The gateway now reads its own container's limit and sizes both values from it.

INVARIANT: an explicit environment value always wins; no readable limit keeps the measured
defaults; a 512 Mi limit derives exactly those defaults; a limit too small for one call at the cap
refuses startup rather than fall back to a total bigger than the pod.
AIDEV-NOTE: cgroup v2 only. A cgroup v1 host has no ``memory.max`` and keeps the defaults. This
module imports nothing from `config.py`; `main.create_app` passes it the settings' values.
AIDEV-NOTE: only the gateway's own process reads the limit (`main.create_app`'s
``read_container_limit``, set by the module's ``app``). An embedder such as the Client SDK's local
runtime shares its container with other services, so the limit is not the gateway's to size from.
"""

from __future__ import annotations

import logging
import math
import os
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from .blob_limits import (
    DEFAULT_BLOB_MEMORY_MAX_BYTES,
    DEFAULT_DISPATCH_INFLIGHT_MAX_BYTES,
    DISPATCH_MEMORY_FACTOR,
    smallest_blob_memory_total,
)

logger = logging.getLogger(__name__)

#: WHY this file: cgroup v2 writes the container's memory limit there, in bytes, or ``max`` when
#: there is none. Docker's ``--memory 2g`` and a Kubernetes ``resources.limits.memory: 2Gi`` both
#: land in it as 2147483648. Read at call time, so tests can point it at a file they write.
CGROUP_V2_MEMORY_MAX_PATH: Path = Path("/sys/fs/cgroup/memory.max")

#: WHY 512 Mi: the chart's pod limit (`charts/aigateway/values.yaml`), where the default memory
#: total of 262,000,000 was measured safe (OME-1970 PR 6, #2164, 1 Dec 2026: calls at the cap with
#: their files stored peaked at 451.5 MiB on arm64 and 485.1 MiB on amd64 run under emulation).
MEMORY_LIMIT_REFERENCE_BYTES: int = 536_870_912

#: The part of the limit the total never gets: 536,870,912 - 262,000,000 = 274,870,912 (262.1 MiB).
#: WHY: it is the room the 512 Mi measurement left outside the total, and it holds the process at
#: rest (measured ~265 MiB with its files stored, about 214 MiB of it anonymous memory on arm64,
#: 243 MiB on amd64) and the page cache, which the kernel counts against the limit too. It does not
#: grow with the limit: a process at rest is the same size in any pod.
MEMORY_LIMIT_RESERVE_BYTES: int = MEMORY_LIMIT_REFERENCE_BYTES - DEFAULT_BLOB_MEMORY_MAX_BYTES

#: The share of the limit above 512 Mi held back as well, in percent, rounded up to the byte.
#: WHY 10: at 512 Mi the amd64 image (emulated) peaked 7.4% above arm64 (485.1 against 451.5 MiB)
#: and the between-wave floor drifted up ~50 MiB over 4 waves of calls at the cap, so memory beyond
#: the total grows with the calls running. 10% covers that drift for the extra calls a bigger pod
#: runs. Measured: 2 Gi with a 1,700,000,000 total ran 7 calls at the cap at once and peaked at
#: 924.3 MiB, 1,123.7 MiB under the limit; the 1,711,551,462 this derives is within 1% of that.
MEMORY_LIMIT_HEADROOM_PERCENT: int = 10

_MIB: int = 1024 * 1024


class SizingSource(StrEnum):
    """Where a sized value came from, as the startup line names it."""

    ENV = "env"
    LIMIT = "derived from the memory limit"
    TOTAL = "derived from the memory total"
    DEFAULT = "default"


@dataclass(frozen=True)
class BlobMemorySizing:
    """The memory total and dispatch budget the gateway runs with, and where each came from.

    Attributes:
        limit_bytes: the container's memory limit as read, or None when none was readable.
        memory_max_bytes: the shared memory total (``AIGW_BLOB_MEMORY_MAX_BYTES``).
        memory_source: where ``memory_max_bytes`` came from.
        dispatch_max_bytes: the dispatch byte budget (``AIGW_BLOB_DISPATCH_INFLIGHT_MAX_BYTES``).
        dispatch_source: where ``dispatch_max_bytes`` came from.
    """

    limit_bytes: int | None
    memory_max_bytes: int
    memory_source: SizingSource
    dispatch_max_bytes: int
    dispatch_source: SizingSource


class MemoryLimitTooSmallError(ValueError):
    """The pod's memory limit cannot hold one call at the resolved-size cap with its file."""


def physical_memory_bytes() -> int | None:
    """The machine's physical memory in bytes, or None when the platform cannot say.

    Inside a container this is the node's memory, not the container's limit.
    e.g. a 16 GiB node: 4,096 bytes a page x 4,194,304 pages = 17,179,869,184.
    """
    try:
        page_bytes: int = os.sysconf("SC_PAGE_SIZE")
        pages: int = os.sysconf("SC_PHYS_PAGES")
    except (AttributeError, OSError, ValueError):
        # WHY fail open: Windows has no `os.sysconf`; the limit is then used unclamped, as before.
        return None
    # WHY check each before multiplying (review of #2223): `os.sysconf` returns -1 for a value it
    # cannot determine, without raising, and -1 x -1 = 1 would read as a 1-byte machine and clamp
    # a valid limit to 1 byte.
    if page_bytes <= 0 or pages <= 0:
        return None
    return page_bytes * pages


def read_memory_limit_bytes(path: Path | None = None, *, warn_on_clamp: bool = True) -> int | None:
    """The container's memory limit in bytes, or None when there is no usable one.

    None covers: no file (a laptop, a cgroup v1 host), a file the process cannot read, ``max``
    (no limit set) and anything that is not a positive whole number.
    A limit above the machine's physical memory is clamped to it, with a warning. WHY: Kubernetes
    accepts a limit bigger than the node; a total sized from it would promise memory the node
    does not have. e.g. ``memory.max`` 1,099,511,627,776 on a 17,179,869,184-byte node reads as
    17,179,869,184.
    ``path`` defaults to `CGROUP_V2_MEMORY_MAX_PATH`, read when called. ``warn_on_clamp=False``
    clamps without the warning, for a caller that reads again on every request (the real-memory
    guard, `container_usage`) and has already warned once.
    """
    target: Path = path if path is not None else CGROUP_V2_MEMORY_MAX_PATH
    try:
        text: str = target.read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError):
        return None
    if not text.isdigit():
        return None
    limit: int = int(text)
    if limit <= 0:
        return None
    physical: int | None = physical_memory_bytes()
    if physical is not None and limit > physical:
        if not warn_on_clamp:
            return physical
        logger.warning(
            "Case-file memory: container limit %s bytes is above the machine's physical memory "
            "%s bytes; sizing from the physical memory",
            f"{limit:,}",
            f"{physical:,}",
        )
        return physical
    return limit


def memory_total_for_limit(limit_bytes: int) -> int:
    """The memory total a pod of ``limit_bytes`` can give the Case files.

    The limit minus the fixed reserve, minus 10% of whatever is above 512 Mi (rounded up). Read
    another way: 262,000,000 at 512 Mi, plus 0.9 of every byte above it; below 512 Mi, the limit
    less the reserve. `smallest_limit_for_total` inverts it.
    e.g. 512 Mi: 536,870,912 - 274,870,912 = 262,000,000, today's measured default.
         2 Gi: 2,147,483,648 - 274,870,912 - 161,061,274 (10% of 1,610,612,736) = 1,711,551,462.
    The result can be negative for a pod below the reserve; the caller refuses it.
    """
    above_reference: int = max(0, limit_bytes - MEMORY_LIMIT_REFERENCE_BYTES)
    # WHY ceiling division: hold back at least 10%, never a byte less.
    headroom: int = -(-above_reference * MEMORY_LIMIT_HEADROOM_PERCENT // 100)
    return limit_bytes - MEMORY_LIMIT_RESERVE_BYTES - headroom


def smallest_limit_for_total(memory_max_bytes: int) -> int:
    """The smallest memory limit whose `memory_total_for_limit` is at least ``memory_max_bytes``.

    Up to the 512 Mi reference, the total plus the reserve. Above it, the 10% headroom is held back
    too, so the part above 512 Mi is divided by 0.9, rounded up (x - ceil(x / 10) >= above exactly
    when x >= ceil(10 x above / 9)).
    e.g. 261,002,048 (the default cap's total) → 535,872,960, under 512 Mi, so no headroom;
         435,002,048 (a 50,000,000-byte cap) → 536,870,912 + ceil(173,002,048 x 10 / 9)
         = 729,095,410, where total + reserve alone would say 709,872,960 and be refused.
    """
    above_reference: int = (
        memory_max_bytes + MEMORY_LIMIT_RESERVE_BYTES - MEMORY_LIMIT_REFERENCE_BYTES
    )
    if above_reference <= 0:
        return memory_max_bytes + MEMORY_LIMIT_RESERVE_BYTES
    kept_percent: int = 100 - MEMORY_LIMIT_HEADROOM_PERCENT
    return MEMORY_LIMIT_REFERENCE_BYTES + -(-above_reference * 100 // kept_percent)


def whole_mib_limit(limit_bytes: int) -> int:
    """``limit_bytes`` rounded up to whole MiB, the unit a pod's memory limit is written in.

    WHY round up: the kernel keeps ``memory.max`` in whole pages and rounds a written value down,
    so a byte-exact limit could land just under the floor; a whole MiB is a whole number of pages.
    e.g. 535,872,960 → 512 (Mi); 729,095,410 → 696 (Mi).
    """
    return -(-limit_bytes // _MIB)


def dispatch_budget_for_total(memory_max_bytes: int) -> int:
    """The dispatch byte budget a memory total can keep busy: total / 7.7, at least 40,000,000.

    e.g. 1,711,551,462 → 222,279,410 (7 calls at the 30,000,000-byte cap); 262,000,000 →
    34,025,974, so the 40,000,000 floor, today's default, which keeps one call at the cap.
    WHY the floor: the measured default; the shared total still bounds memory under it.
    """
    return max(
        DEFAULT_DISPATCH_INFLIGHT_MAX_BYTES,
        math.floor(memory_max_bytes / DISPATCH_MEMORY_FACTOR),
    )


def size_blob_memory(
    *,
    limit_bytes: int | None,
    explicit_memory_max_bytes: int | None,
    explicit_dispatch_max_bytes: int | None,
    resolved_request_max_bytes: int,
) -> BlobMemorySizing:
    """Choose the memory total and the dispatch budget the gateway starts with.

    Stage 1 — the memory total: the explicit value if the environment set one; else derived from
    the limit if one was read; else the 262,000,000 default.
    Stage 2 — refuse a derived total under one call at the cap with its file (the same floor
    `config.py` applies to an explicit value). WHY refuse rather than use the default: the default
    is sized for 512 Mi, so in a smaller pod one call at the cap would ask for more than the pod
    holds and the kernel would OOM-kill the gateway mid-call.
    Stage 3 — the dispatch budget: the explicit value if set; else sized from the total in effect
    (the default total gives the 40,000,000 default).

    e.g. a 2 Gi pod, nothing set: 1,711,551,462 (derived from the limit) and 222,279,410 (derived
    from the memory total); a 256 Mi pod, nothing set: refused, 535,872,960 (512Mi) is the least
    that starts.

    Args:
        limit_bytes: the container's memory limit (`read_memory_limit_bytes`), or None.
        explicit_memory_max_bytes: ``AIGW_BLOB_MEMORY_MAX_BYTES`` when the environment set it.
        explicit_dispatch_max_bytes: ``AIGW_BLOB_DISPATCH_INFLIGHT_MAX_BYTES`` when set.
        resolved_request_max_bytes: the resolved-size cap, which sets the floor of Stage 2.

    Raises:
        MemoryLimitTooSmallError: a derived total under the floor (Stage 2).
    """
    # Stage 1 — the memory total.
    memory_max_bytes: int
    memory_source: SizingSource
    if explicit_memory_max_bytes is not None:
        memory_max_bytes, memory_source = explicit_memory_max_bytes, SizingSource.ENV
    elif limit_bytes is not None:
        memory_max_bytes, memory_source = memory_total_for_limit(limit_bytes), SizingSource.LIMIT
    else:
        memory_max_bytes, memory_source = DEFAULT_BLOB_MEMORY_MAX_BYTES, SizingSource.DEFAULT

    # Stage 2 — a derived total must hold one call at the cap with its file.
    smallest: int = smallest_blob_memory_total(resolved_request_max_bytes)
    if memory_source is SizingSource.LIMIT and memory_max_bytes < smallest:
        # WHY the exact inverse (review of #2223): total + reserve alone forgets the 10% headroom
        # above 512 Mi, so a raised cap was told a limit that is refused again.
        smallest_limit: int = smallest_limit_for_total(smallest)
        raise MemoryLimitTooSmallError(
            f"the container's memory limit ({limit_bytes:,} bytes) leaves a Case-file memory "
            f"total of {memory_max_bytes:,}, below {smallest:,}, the memory of one call at "
            f"AIGW_BLOB_RESOLVED_REQUEST_MAX_BYTES ({resolved_request_max_bytes:,}) with its file "
            f"stored; give the pod at least {smallest_limit:,} bytes "
            f"({whole_mib_limit(smallest_limit)}Mi), or set AIGW_BLOB_MEMORY_MAX_BYTES explicitly"
        )

    # Stage 3 — the dispatch budget.
    # INVARIANT: with the total at or above `smallest` (8.7 x the cap), total / 7.7 is above the
    # cap, so a sized budget always admits one call the chat route accepts.
    dispatch_max_bytes: int
    dispatch_source: SizingSource
    if explicit_dispatch_max_bytes is not None:
        dispatch_max_bytes, dispatch_source = explicit_dispatch_max_bytes, SizingSource.ENV
    else:
        dispatch_max_bytes = dispatch_budget_for_total(memory_max_bytes)
        dispatch_source = (
            SizingSource.DEFAULT if memory_source is SizingSource.DEFAULT else SizingSource.TOTAL
        )

    return BlobMemorySizing(
        limit_bytes=limit_bytes,
        memory_max_bytes=memory_max_bytes,
        memory_source=memory_source,
        dispatch_max_bytes=dispatch_max_bytes,
        dispatch_source=dispatch_source,
    )


__all__ = [
    "CGROUP_V2_MEMORY_MAX_PATH",
    "MEMORY_LIMIT_HEADROOM_PERCENT",
    "MEMORY_LIMIT_REFERENCE_BYTES",
    "MEMORY_LIMIT_RESERVE_BYTES",
    "BlobMemorySizing",
    "MemoryLimitTooSmallError",
    "SizingSource",
    "dispatch_budget_for_total",
    "memory_total_for_limit",
    "physical_memory_bytes",
    "read_memory_limit_bytes",
    "size_blob_memory",
    "smallest_limit_for_total",
    "whole_mib_limit",
]

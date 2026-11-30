"""The gateway image gives freed request bodies back to the OS (OME-2004, PR 2).

FEATURE: OME-2004, the production gateway pod OOM-killed again and again. PR 1 (#2136) freed each
model call's request body when the call ends; glibc's malloc still kept the freed 10-40 MB bodies
in its heap, because it raises its mmap threshold after the first big free. The runtime stage of
the image pins the threshold at 1 MiB, so every block over it is returned to the OS on free.

INVARIANT under test: the stage prod runs (``runtime``) sets ``MALLOC_MMAP_THRESHOLD_=1048576``,
so the pod's memory returns to idle between calls instead of growing to its 512 Mi limit.
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path

DOCKERFILE: Path = Path(__file__).resolve().parents[2] / "Dockerfile"
# 1 MiB: large enough that ordinary small objects stay in the heap (no mmap per dict), small
# enough that every request body, picture or PDF is mmap'ed and returned on free.
THRESHOLD: str = "1048576"


def _runtime_env() -> dict[str, str]:
    """Every ENV key=value of the Dockerfile's ``runtime`` stage, continuation lines joined."""
    text: str = DOCKERFILE.read_text(encoding="utf-8").replace("\\\n", " ")
    stages: list[str] = re.split(r"(?m)^FROM\s+", text)
    runtime: list[str] = [stage for stage in stages if re.match(r"\S+\s+AS\s+runtime\b", stage)]
    assert len(runtime) == 1, "the Dockerfile has exactly one runtime stage"
    env: dict[str, str] = {}
    for line in runtime[0].splitlines():
        if line.startswith("ENV "):
            for pair in shlex.split(line[len("ENV ") :]):
                key, _, value = pair.partition("=")
                env[key] = value
    return env


def test_freed_request_bodies_go_back_to_the_os_in_the_image_prod_runs() -> None:
    # WHY: unset, glibc's dynamic threshold kept every freed 18 MB body in the heap; measured on
    # the full gateway the pod then climbed to its 512 Mi limit across waves of calls.
    assert _runtime_env().get("MALLOC_MMAP_THRESHOLD_") == THRESHOLD

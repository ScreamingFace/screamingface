"""The run-results store: every result of a driver-started run, and each Run's context.

FEATURE: a detached Run (OME-1837), E5 P2 spec D9a, D9b and §4.4. A Client reattaching from any
machine reads each Candidate's result and its Run's context from the Engine for the Run's 30 days.
The artifact bucket cannot hold them: it expires everything after 2 days and takes only checksum
keys.

INVARIANT (D9a): the App builds every key, from the Run, the index and the result's checksum, and
never reads one from a runner. The checksum in a result's key means a second execution of one start
never overwrites the first.

INVARIANT (R13): every object is removed by age, never by name: by the bucket's 31-day lifecycle
rule on S3, by `delete_older_than` in a folder, a day after the Runs' retention, so no object goes
before the rows of its Run. So the S3 adapter never lists and never deletes, and
`artifacts/sigv4.py` keeps its one-object bound.

LAYERING: a shared leaf (`artifacts`). The runner puts results; the App puts contexts and reads.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import IO, Protocol, runtime_checkable

from screamingface_engine.artifacts.ports import ArtifactContent, LocalFile
from screamingface_engine.artifacts.s3 import S3ArtifactStore
from screamingface_engine.artifacts.s3_responses import S3StorageError
from url4.streaming.protocol.signals import ResultArtifact

# WHY this strict: a key is signed unencoded on S3 and joined onto a folder on disk, so only the
# two shapes the App builds may reach either. `run_` + 32 hex is the Run id (`runs/ids.py`).
_RUN = r"runs/run_[0-9a-f]{32}"
_INDEX = r"(?:0|[1-9][0-9]{0,5})"
_KEY = re.compile(rf"^{_RUN}/(?:context|{_INDEX}/[0-9a-f]{{64}})$")
_PREFIX = re.compile(rf"^{_RUN}/{_INDEX}$")

# The first retry's wait, and the longest one (R5).
_FIRST_DELAY_S = 0.5
_MAX_DELAY_S = 10.0
EMPTY_RESULT_SHA256 = hashlib.sha256(b"").hexdigest()
"""The checksum of the empty result each run writes before it spends, as its probe (R5)."""
DEFAULT_RESULT_WRITE_BUDGET_S = 60.0
"""How long a runner retries a refused write before it fails the run (R5)."""

RESULT_STORE_MISSING = "result_store_missing"
"""The code of a run sent with a result prefix to a pool with no run-results store (R5)."""
RESULT_STORE_UNAVAILABLE = "result_store_unavailable"
"""The code of a run whose result the store refused for the whole write budget (R5). Not
permanent: another attempt may find the store back."""
OBJECT_LIFETIME = timedelta(days=31)
"""How long the store keeps an object: the bucket's lifecycle rule (R13). INVARIANT: an object is
written after its Run is created, so none of a younger Run's can have been removed by age."""


def result_prefix(run_id: str, index: int) -> str:
    """Where a Candidate's results go, ``runs/{run_id}/{index}``; the driver sends it."""
    return _checked(_PREFIX, f"runs/{run_id}/{index}")


def result_key(prefix: str, sha256: str) -> str:
    """A result's key: its Candidate's prefix and its checksum."""
    return check_key(f"{_checked(_PREFIX, prefix)}/{sha256}")


def recorded_result_key(run_id: str, index: int, record: object) -> str | None:
    """The key of the result a Candidate's record names (D9a): its prefix and the record's
    `result.sha256`. None when the record names none, or a malformed checksum. INVARIANT: the
    one rule the result route serves by, and the runner's `result_key` stores under."""
    result = record.get("result") if isinstance(record, dict) else None
    digest = result.get("sha256") if isinstance(result, dict) else None
    if not isinstance(digest, str):
        return None
    try:
        return result_key(result_prefix(run_id, index), digest)
    except ValueError:
        return None


def context_key(run_id: str) -> str:
    """Where the Client's context for a Run goes (D9b)."""
    return check_key(f"runs/{run_id}/context")


def check_key(key: str) -> str:
    """``key`` if it is one the App builds; `ValueError` before any I/O otherwise."""
    return _checked(_KEY, key)


def _checked(pattern: re.Pattern[str], key: str) -> str:
    if pattern.fullmatch(key) is None:
        raise ValueError(f"not a run-results key: {key!r}")
    return key


class RunResultStoreUnavailable(RuntimeError):
    """The store refused a result for the whole write budget. INVARIANT (R5): the run then ends
    `failed` with `result_store_unavailable`, which is not permanent. WHY on the class: the
    spool path raises it through the grading code unwrapped, and the run's error reads `code`
    and `permanent` off whatever reaches it."""

    code = RESULT_STORE_UNAVAILABLE
    permanent = False


@runtime_checkable
class RunResultStore(Protocol):
    """Sync, as the artifact ports are: the runner calls `put` where it already holds the result,
    off the event loop, and the App calls it through `asyncio.to_thread`."""

    def put(self, key: str, body: bytes) -> None: ...

    def put_file(self, key: str, handle: IO[bytes], size: int, sha256: str) -> None:
        """Put ``size`` bytes of ``handle`` under ``key``: a result streamed to a temp file."""
        ...

    def open(self, key: str) -> ArtifactContent | None:
        """The object under ``key``, or None when it is absent."""
        ...

    def delete_older_than(self, cutoff: datetime) -> int:
        """Remove what was written before ``cutoff``, where the store has no rule of its own that
        does; the number removed."""
        ...


class S3RunResultStore:
    """`RunResultStore` on a bucket of its own (§8: a 31-day lifecycle rule, and the runner pool's
    write-only key)."""

    def __init__(self, store: S3ArtifactStore) -> None:
        self._store = store

    def put(self, key: str, body: bytes) -> None:
        # One PUT with the known length and the body's sha256, acknowledged before returning.
        self._store.put_object(check_key(key), body)

    def put_file(self, key: str, handle: IO[bytes], size: int, sha256: str) -> None:
        self._store.put_object_file(check_key(key), handle, size, sha256)

    def open(self, key: str) -> ArtifactContent | None:
        content = self._store.object_content(check_key(key))
        if content is None and not self._store.key_absent(key):
            # WHY raised (OME-2198 review): only a confirmed absence may read as a lost result;
            # a missing bucket or a refusal is the store's, and the route answers 503.
            raise S3StorageError(f"the run-results store did not confirm {key} is absent")
        return content

    def delete_older_than(self, cutoff: datetime) -> int:
        """Always 0: the bucket's lifecycle rule removes by age (R13)."""
        return 0


class FilesystemRunResultStore:
    """`RunResultStore` in a folder under the Engine data dir, for local mode (D9a)."""

    def __init__(self, root: Path) -> None:
        self._root = root

    def put(self, key: str, body: bytes) -> None:
        self._written(key, lambda target: target.write(body))

    def put_file(self, key: str, handle: IO[bytes], size: int, sha256: str) -> None:
        handle.seek(0)
        self._written(key, lambda target: shutil.copyfileobj(handle, target))

    def _written(self, key: str, write: Callable[[IO[bytes]], object]) -> None:
        """WHY a rename: a reader never sees a partly written file. WHY the temp file removed on
        a failure (review round 5): a refused write is retried (R5), and each try would leave
        one behind."""
        path = self._root / check_key(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        target = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)  # noqa: SIM115
        try:
            with target:
                write(target)
            os.replace(target.name, path)
        except BaseException:
            Path(target.name).unlink(missing_ok=True)
            raise

    def open(self, key: str) -> ArtifactContent | None:
        path = self._root / check_key(key)
        return LocalFile(path) if path.is_file() else None

    def delete_older_than(self, cutoff: datetime) -> int:
        removed = 0
        before = cutoff.timestamp()
        for path in list(self._root.rglob("*")):
            if path.is_file() and path.stat().st_mtime < before:
                path.unlink(missing_ok=True)
                self._prune(path.parent)
                removed += 1
        return removed

    def _prune(self, folder: Path) -> None:
        """Remove ``folder`` and its parents up to the root while they are empty."""
        while folder != self._root and folder.is_relative_to(self._root):
            try:
                folder.rmdir()
            except OSError:
                return
            folder = folder.parent


@dataclass(frozen=True)
class ResultSink:
    """Where a driver-started run puts its result (R5): its Candidate's prefix, the store, and
    how long a refused write is retried. ``store`` is None on a pool with no run-results store,
    and the run fails `RESULT_STORE_MISSING` before any model call."""

    prefix: str
    store: RunResultStore | None
    budget_s: float = DEFAULT_RESULT_WRITE_BUDGET_S

    def write(self, body: bytes) -> str:
        """Put ``body`` under the prefix and its checksum; the checksum."""
        if self.store is None:
            raise RunResultStoreUnavailable("this pool has no run-results store")
        return write_result(self.store, self.prefix, body, budget_s=self.budget_s)


def write_result(
    store: RunResultStore,
    prefix: str,
    body: bytes,
    *,
    budget_s: float,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> str:
    """Put a run's result under ``prefix`` and its checksum, retried with backoff for up to
    ``budget_s`` (R5); the checksum. `RunResultStoreUnavailable` once the budget is spent."""
    digest = hashlib.sha256(body).hexdigest()
    key = result_key(prefix, digest)
    _retried(lambda: store.put(key, body), key, budget_s=budget_s, sleep=sleep, clock=clock)
    return digest


def _retried(
    put: Callable[[], None],
    key: str,
    *,
    budget_s: float,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> None:
    """``put``, retried with backoff for up to ``budget_s`` (R5)."""
    deadline = clock() + budget_s
    delay = _FIRST_DELAY_S
    while True:
        try:
            put()
            return
        except (S3StorageError, OSError) as exc:
            if clock() + delay > deadline:
                raise RunResultStoreUnavailable(f"could not write {key}: {exc}") from exc
        sleep(delay)
        delay = min(delay * 2, _MAX_DELAY_S)


class RunResultWriter:
    """A `StreamingArtifactWriter` that writes a driver-started run's spilled result straight
    into its Candidate's prefix in the run-results store (E5 P2 spec D9a, memory fix 3).

    WHY: the result never has to exist whole in memory, and a driver-started run's result is
    read from the Run's result route only, so its artifact ticket names the same checksum and is
    never redeemed (spec §4.2).
    """

    def __init__(self, sink: ResultSink) -> None:
        self._sink = sink

    def open_sink(self) -> _RunResultSink:
        if self._sink.store is None:
            raise RunResultStoreUnavailable("this pool has no run-results store")
        return _RunResultSink(self._sink, self._sink.store)


class _RunResultSink:
    """One result written in chunks to an anonymous temp file, then put under its checksum."""

    def __init__(self, sink: ResultSink, store: RunResultStore) -> None:
        self._sink = sink
        self._store = store
        self._file: IO[bytes] = tempfile.TemporaryFile(prefix="sf-run-result-")
        self._digest = hashlib.sha256()
        self._size = 0
        self._finished = False

    def write(self, chunk: bytes) -> None:
        if self._finished:
            raise ValueError("result sink is closed")
        self._file.write(chunk)
        self._digest.update(chunk)
        self._size += len(chunk)

    def commit(self) -> ResultArtifact:
        if self._finished:
            raise ValueError("result sink is closed")
        digest = self._digest.hexdigest()
        key = result_key(self._sink.prefix, digest)
        try:
            _retried(
                lambda: self._store.put_file(key, self._file, self._size, digest),
                key,
                budget_s=self._sink.budget_s,
            )
        finally:
            self.abort()
        return ResultArtifact(id=digest, size_bytes=self._size, sha256=digest)

    def abort(self) -> None:
        self._finished = True
        self._file.close()  # an anonymous TemporaryFile is gone once closed


__all__ = [
    "DEFAULT_RESULT_WRITE_BUDGET_S",
    "EMPTY_RESULT_SHA256",
    "RESULT_STORE_MISSING",
    "RESULT_STORE_UNAVAILABLE",
    "FilesystemRunResultStore",
    "ResultSink",
    "RunResultStore",
    "RunResultWriter",
    "RunResultStoreUnavailable",
    "S3RunResultStore",
    "check_key",
    "context_key",
    "recorded_result_key",
    "result_key",
    "result_prefix",
    "write_result",
]

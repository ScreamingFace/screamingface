"""Task replay: fetch an Imported Benchmark's Cases by calling the eval's own task function.

FEATURE: Task-replay Imported Benchmarks (OME-1273) — evals whose Cases the importer cannot
see come from the eval's own loading code, pinned by a Case Digest.

Think of it as asking the eval to print its question booklet in a clean room, not to run the
test: the eval's task function is called in a fresh child process with empty caches, which
makes it load its dataset exactly as inspect would, and the prepared Cases come back through
a file. Each Sample's prompt is captured from the Task's own solvers, run up to their first
``generate`` (:mod:`screamingface_engine_inspect.capture`). It never calls inspect's
``eval()``: no model, scorer or Judge runs, and nothing is paid for.
Stages, in execution order:

    Stage 1 — parent: write the declaration to a temp file; build the child's environment
              with its own empty inspect_evals and Hugging Face caches (a cache hit would
              skip the fetch, and a stale cache would hide a dead URL) and no model name in
              INSPECT_EVAL_MODEL, so nothing in the child can reach a model.
    Stage 2 — child: import the task module, install the fetch-pin enforcer with the
              declaration's Hub commits and seeds (OME-1460), call the task function with its
              args, take the Task's dataset (after the eval's own filtering, shuffling and
              conversion), and render each Sample by capture, then write it with the shared
              Case writer. WHY enforce at every build, not only at import: a build that let
              the eval fetch unforced would read whatever commit the Hub serves that day.
    Stage 3 — child: write the prepared Cases AND the provenance block (the recorder's
              fetches and forced seeds, the Sample counts, the inspect pins;
              :mod:`screamingface_engine_inspect.replay_provenance`) as JSON to the result
              file. WHY a file and not stdout: evals print while they load.
    Stage 4 — parent: a non-zero exit, a timeout, or a missing or unreadable result is a
              TaskReplayError carrying the child's final error line, so the SKIPPED reason
              names the cause; the stderr tail goes to the build log. The child's output is
              decoded leniently: it only feeds the log and the reason, and one byte that is
              not UTF-8 must not crash the whole image build.
    Stage 5 — Case Preparation (:func:`prepare_replayed_cases`): refuse a different Case
              count, then a different Case Digest; download the row's nltk resources, if
              any, and refuse files that seal differently (OME-1527, R8); write the Cases
              only when all match, otherwise write the SKIPPED marker with the reason. Either
              way the bundle gets
              ``provenance.json`` (before ``cases.json``) and the summary carries the block.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Mapping
from dataclasses import asdict
from pathlib import Path
from typing import Any, NamedTuple

from screamingface_engine.benchmarks.case_ids import (
    CASE_IDS_FILE,
    CASE_IDS_MISMATCH_KEY,
    ID_KINDS,
    CaseIdRow,
    CaseIdTable,
    IdKind,
    decode_case_ids,
)
from screamingface_engine.benchmarks.deployment import UNCONFIRMED_CASES_KEY
from screamingface_engine.benchmarks.nltk_data import (
    NLTK_DATA_DIR,
    NltkDataError,
    download_nltk_data,
)
from screamingface_engine_inspect.capture import (
    ModelRead,
    captured_cases_with_ids,
    model_reads,
    refuse_model_reads,
)
from screamingface_engine_inspect.case_id_files import committed_case_ids_bytes
from screamingface_engine_inspect.case_set import what_moved
from screamingface_engine_inspect.case_source_prefetch import prefetch_case_sources
from screamingface_engine_inspect.case_sources import CaseSourceRecorder
from screamingface_engine_inspect.fetch_pins import FetchPins
from screamingface_engine_inspect.prepare import (
    SKIPPED_MARKER,
    PreparedCase,
    PrepareError,
    TaskReplayCasesSpec,
    _refuse_used_bundle,
    _resolve,
    _write_cases,
    case_digest,
    skip_without_hf_token,
    write_case_ids,
)
from screamingface_engine_inspect.replay_provenance import (
    PROVENANCE_KEY,
    replay_provenance,
    write_provenance,
)

#: Upper bound on one replay. A package's Cases download in minutes; this only stops a
#: stalled fetch from hanging the image build forever.
TASK_REPLAY_TIMEOUT_SECONDS: int = 1800

#: How much of the child's stderr the SKIPPED reason carries.
_STDERR_TAIL_LINES: int = 20


class TaskReplayError(PrepareError):
    """The replay produced no usable Cases. The message says why, in the child's own words."""


class TaskReplay(NamedTuple):
    """What one replay returns: the prepared Cases and where they came from, plus each Case's
    dataset id and their kind (OME-1821; None from a child that sent none)."""

    cases: list[PreparedCase]
    provenance: dict[str, Any]
    sample_ids: list[str | None] | None = None
    id_kind: IdKind | None = None


def replay_environment(cache_root: Path, base: Mapping[str, str]) -> dict[str, str]:
    """The child's environment: the builder's, with every Case Source cache pointed at an
    empty directory under ``cache_root``."""

    env: dict[str, str] = dict(base)
    # INVARIANT: the builder's cached Hugging Face login stays readable (OME-1460, R8).
    # WHY pinned before XDG moves: huggingface_hub reads its token from HF_HOME/token and
    # derives HF_HOME from XDG_CACHE_HOME when HF_HOME is unset, so redirecting XDG below
    # would send it looking in the child's own empty cache, and a gated dataset (xstest)
    # would fail to load for a dev logged in with `hf auth login`. Only the token is kept.
    env["HF_TOKEN_PATH"] = _hf_token_path(base)
    # INVARIANT: on Linux, where images are built, every cache a Case Source fetch reads is
    # redirected, so each replay really fetches. XDG_CACHE_HOME moves inspect_ai's own cache
    # (platformdirs), which its hf_dataset reads back when called without a revision.
    # AIDEV-NOTE: platformdirs honours XDG_CACHE_HOME on macOS too at this pin (4.11), so a
    # dev Mac redirects inspect_ai's cache as Linux does; an earlier note here said otherwise.
    # HF_HOME is left alone on purpose: it also holds a cached login token (kept reachable
    # by HF_TOKEN_PATH above even when HF_HOME is only XDG's default).
    env["XDG_CACHE_HOME"] = str(cache_root / "xdg")
    # INVARIANT: no model is reachable from the child. Capture hands the solvers a stand-in
    # generate, but a solver that calls get_model() itself reads INSPECT_EVAL_MODEL, and the
    # builder's shell may carry one. "none/none" does NOT make get_model() raise: it returns
    # a model named "none", and only that model's generate raises, so capture refuses the
    # Sample by name instead of a real model's words landing inside a Case. A read of the
    # model's name alone is refused by capture's model_reads watch (OME-1602, F3).
    env["INSPECT_EVAL_MODEL"] = "none/none"
    env["INSPECT_EVALS_CACHE_DIR"] = str(_inspect_evals_cache(cache_root))
    env["HF_DATASETS_CACHE"] = str(cache_root / "hf_datasets")
    env["HF_HUB_CACHE"] = str(cache_root / "hf_hub")
    env["HF_MODULES_CACHE"] = str(cache_root / "hf_modules")
    env["HF_XET_CACHE"] = str(cache_root / "hf_xet")
    env["HF_ASSETS_CACHE"] = str(cache_root / "hf_assets")
    return env


def _inspect_evals_cache(cache_root: Path) -> Path:
    """The replay's inspect_evals cache: where its evals' loaders look for their files."""

    return cache_root / "inspect_evals"


def _hf_token_path(base: Mapping[str, str]) -> str:
    """Where huggingface_hub would read the builder's login token, by its own rule.

    HF_TOKEN_PATH if set; else HF_HOME/token; else XDG_CACHE_HOME/huggingface/token; else
    ~/.cache/huggingface/token (huggingface_hub.constants, 1.x).
    """

    if base.get("HF_TOKEN_PATH"):
        return base["HF_TOKEN_PATH"]
    cache_home: str = base.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    hf_home: str = base.get("HF_HOME") or os.path.join(cache_home, "huggingface")
    return os.path.join(os.path.expanduser(hf_home), "token")


def _failure_reason(stderr: str | bytes | None) -> str:
    """The child's last non-empty stderr line, usually its final exception line.

    WHY one line: the reason is baked into the SKIPPED marker and returned to callers at run
    time, so it must name the cause, not dump builder paths; the full tail goes to the log.
    """

    text: str = stderr.decode("utf-8", "replace") if isinstance(stderr, bytes) else stderr or ""
    lines: list[str] = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1] if lines else "no error output"


def _log_child_stderr(task_ref: str, stderr: str | bytes | None) -> None:
    """Copy the tail of the child's stderr into the build log, where the full story belongs."""

    text: str = stderr.decode("utf-8", "replace") if isinstance(stderr, bytes) else stderr or ""
    tail: list[str] = text.strip().splitlines()[-_STDERR_TAIL_LINES:]
    if tail:
        print(f"{task_ref}: replay stderr (last {len(tail)} lines):", file=sys.stderr)
        print("\n".join(tail), file=sys.stderr, flush=True)


def replayed_cases(
    spec: TaskReplayCasesSpec, *, timeout: float = TASK_REPLAY_TIMEOUT_SECONDS
) -> list[PreparedCase]:
    """Call the eval's own task function in a fresh child process; return its prepared Cases.

    The import path's entry point (``import_replay``); Case Preparation calls
    :func:`replay_with_provenance` to keep the provenance too.

    Raises:
        TaskReplayError: the child failed, timed out, or wrote no result.
    """

    return replay_with_provenance(spec, timeout=timeout).cases


def replay_with_provenance(
    spec: TaskReplayCasesSpec, *, timeout: float = TASK_REPLAY_TIMEOUT_SECONDS
) -> TaskReplay:
    """Call the eval's own task function in a fresh child process; return its prepared
    Cases and the provenance block, with the replay's wall time added as ``seconds``.

    Args:
        spec: the Benchmark's Task-replay declaration; ``case_count`` and ``case_digest``
            are NOT checked here, the caller compares them.
        timeout: seconds before a stalled replay is abandoned.

    Returns:
        The prepared Cases, in the order the Task holds its Samples, and their provenance.

    Raises:
        TaskReplayError: the child failed, timed out, or wrote no result.
    """

    # WHY the parent times it: the child can't see its own interpreter start-up.
    started: float = time.monotonic()
    # Stage 1 — declaration file + clean-room environment.
    with tempfile.TemporaryDirectory(prefix="task-replay-") as scratch:
        root: Path = Path(scratch)
        spec_path: Path = root / "spec.json"
        result_path: Path = root / "result.json"
        cache_root: Path = root / "cache"
        spec_path.write_text(json.dumps(asdict(spec)), encoding="utf-8")
        command: list[str] = [
            sys.executable,
            "-m",
            __name__,
            str(spec_path),
            str(result_path),
            str(cache_root),
        ]
        try:
            completed: subprocess.CompletedProcess[str] = subprocess.run(  # noqa: S603 — argv is ours; no shell
                command,
                env=replay_environment(cache_root, os.environ),
                capture_output=True,
                # WHY lenient: this text only feeds the log and the one-line reason. Strict
                # decoding raised UnicodeDecodeError on one Latin-1 byte, which no caller
                # catches, so the whole image build crashed (spec R10).
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            _log_child_stderr(spec.task, exc.stderr)
            raise TaskReplayError(f"{spec.task}: replay timed out after {timeout:g}s") from exc
        # Stage 4 — turn any failure into a one-line named reason; the tail goes to the log.
        if completed.returncode != 0 or not result_path.is_file():
            _log_child_stderr(spec.task, completed.stderr)
            raise TaskReplayError(
                f"{spec.task}: replay failed (exit {completed.returncode}): "
                f"{_failure_reason(completed.stderr)}"
            )
        try:
            loaded: Any = json.loads(result_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            # WHY: a child killed mid-write can exit 0 and leave a cut-off file; that is
            # this Benchmark's failure, not the image build's (spec R10).
            raise TaskReplayError(f"{spec.task}: replay wrote an unreadable result: {exc}") from exc
        return replay_result(spec.task, loaded, started=started)


def replay_result(task_ref: str, loaded: Any, *, started: float) -> TaskReplay:
    """Stage 4 — the child's result.json, checked for shape, as a TaskReplay.

    ``sample_ids`` and ``id_kind`` (OME-1821) are optional, but when sent they must come
    together, one id (or null) per prepared Case and a known kind.

    Raises:
        TaskReplayError: the result is not that shape.
    """

    if not (
        isinstance(loaded, dict)
        and isinstance(loaded.get("prepared"), list)
        and isinstance(loaded.get(PROVENANCE_KEY), dict)
    ):
        raise TaskReplayError(f"{task_ref}: replay wrote a result of the wrong shape")
    result: dict[str, Any] = loaded
    sample_ids: Any = result.get("sample_ids")
    id_kind: Any = result.get("id_kind")
    if (sample_ids is None) != (id_kind is None) or (
        sample_ids is not None
        and not (
            isinstance(sample_ids, list)
            and len(sample_ids) == len(result["prepared"])
            and all(item is None or isinstance(item, str) for item in sample_ids)
            and id_kind in ID_KINDS
        )
    ):
        raise TaskReplayError(f"{task_ref}: replay wrote a result of the wrong shape (sample ids)")
    provenance: dict[str, Any] = {
        **result[PROVENANCE_KEY],
        "seconds": round(time.monotonic() - started, 3),
    }
    return TaskReplay(
        cases=result["prepared"], provenance=provenance, sample_ids=sample_ids, id_kind=id_kind
    )


def prepare_replayed_cases(
    spec: TaskReplayCasesSpec, out: Path, *, benchmark_key: str | None = None
) -> dict[str, Any]:
    """Case Preparation for a Task-replay Benchmark: replay, check the seal, then write.

    Stage 5 of the module docstring. Any refusal or replay failure writes the SKIPPED marker
    instead of Cases, so one broken Case Source never takes the other Benchmarks in the image
    down with it (spec R10); the strict prepare CLI then fails on ``UNCONFIRMED_CASES_KEY``.

    Example: Benchmark ``mgsm_en`` pinned ``case_count=2``; the task now yields 3 Cases →
    SKIPPED, reason "mgsm_en: inspect_evals.mgsm.mgsm:mgsm: the task yielded 3 Cases, pinned
    case count is 2".

    Args:
        spec: the Benchmark's Task-replay declaration.
        out: the empty directory to prepare into.
        benchmark_key: the Benchmark the reason names first, as R10 asks, so a board visitor
            reads the board's key before the inspect task path. Assembly always passes it.

    Returns:
        The summary: ``cases`` and ``case_digest`` on success; on a skip, ``cases`` 0 plus
        ``skipped`` and ``UNCONFIRMED_CASES_KEY`` carrying the reason. A gated Benchmark
        skipped for want of a token carries no ``UNCONFIRMED_CASES_KEY`` (OME-1460, F7).
        Whenever the replay itself finished (success, or a count or digest mismatch), the
        summary also carries ``provenance`` and the bundle holds ``provenance.json``.

    Raises:
        PrepareError: a gated Benchmark with no token and no skip flag (R8), or an ``out``
            that already holds a prepared bundle.
    """

    if spec.needs_hf_token:
        # WHY before the replay: without a token the gated fetch can only fail, and a PR
        # build must say "no secret", not "replay failed" (OME-1460, R8).
        gated: str = ", ".join(sorted(spec.source_pins)) or spec.task
        skipped: dict[str, Any] | None = skip_without_hf_token(gated, out)
        if skipped is not None:
            return skipped
    # WHY refuse before the replay: a used directory keeps its earlier bundle's provenance.json,
    # which a later write would pair with this replay's commits before cases.json refuses.
    _refuse_used_bundle(out)
    _refuse_a_leftover_case_id_table(out)
    provenance: dict[str, Any] | None = None
    try:
        replay: TaskReplay = replay_with_provenance(spec)
        prepared: list[PreparedCase] = replay.cases
        provenance = replay.provenance
        if len(prepared) != spec.case_count:
            raise TaskReplayError(
                f"{spec.task}: the task yielded {len(prepared)} Cases, "
                f"pinned case count is {spec.case_count}"
            )
        digest: str = case_digest(prepared)
        if digest != spec.case_digest:
            raise TaskReplayError(
                f"{spec.task}: Case Digest {digest} does not match the pinned {spec.case_digest}"
                # OME-1492: "same N Cases in another order" or "text changed", when sealed.
                + what_moved(spec, prepared)
            )
        # WHY before cases.json: it is the bundle's completion marker, so the corpus the
        # grading job reads offline must already be there when it lands (OME-1527, R8).
        _prepare_nltk_data(spec, out)
    except TaskReplayError as exc:
        # WHY SKIPPED, not a raise: deployed images keep every other Benchmark (spec R10).
        reason: str = f"{benchmark_key}: {exc}" if benchmark_key else str(exc)
        return _skip_with_provenance(reason, out, provenance)
    # WHY before provenance.json and cases.json: cases.json is the completion marker, so a
    # finished bundle always has its table (OME-1821).
    mismatch: str | None = _write_and_compare_case_ids(spec, out, replay, benchmark_key)
    write_provenance(out, provenance)
    _write_cases(prepared, out)
    return {
        "cases": len(prepared),
        "case_digest": digest,
        "out": str(out),
        PROVENANCE_KEY: provenance,
        # WHY a summary key and not a skip: the Cases are sealed by the digest either way, so
        # the Benchmark still serves; every build fails on the key by name after
        # preparation (D1, owner 2026-12-09).
        **({} if mismatch is None else {CASE_IDS_MISMATCH_KEY: mismatch}),
    }


def _refuse_a_leftover_case_id_table(out: Path) -> None:
    """Refuse an ``out`` already holding a dataset-id table (OME-1821).

    WHY here and not in ``_refuse_used_bundle``: the writer runs that refusal again inside
    ``_write_cases``, after this replay's own ``case_ids.json`` is down.
    """

    if (out / CASE_IDS_FILE).exists():
        raise PrepareError(f"refusing to prepare into non-empty directory {out}")


def _write_and_compare_case_ids(
    spec: TaskReplayCasesSpec, out: Path, replay: TaskReplay, benchmark_key: str | None
) -> str | None:
    """Write ``case_ids.json`` and return how it differs from the committed table, or None.

    Nothing is written when the caller names no Benchmark (the table names its row) or the
    child sent no ids. A difference is also logged as a WARNING.
    """

    if benchmark_key is None:
        return None
    committed_raw: bytes | None = committed_case_ids_bytes(benchmark_key)
    difference: str | None = None
    if replay.sample_ids is None or replay.id_kind is None:
        # PR #2327 review: a COMMITTED table that cannot be compared is a mismatch (the
        # build fails by name); with no committed table, missing ids stay silent.
        if committed_raw is not None:
            difference = "exists, but this build's replay sent no Sample ids to compare"
    else:
        built: CaseIdTable | None = _try_write_case_ids(spec, out, replay, benchmark_key)
        if committed_raw is not None:
            # Owner 2026-12-08: ids that can no longer form a table, against a COMMITTED
            # table, are a mismatch (the build fails by name); with no committed table it stays
            # a warning.
            difference = (
                "exists, but this build's Sample ids can no longer form a table"
                if built is None
                else _table_difference(committed_raw, built)
            )
    mismatch: str | None = (
        None
        if difference is None
        else f"{benchmark_key}: the committed dataset-id table {difference}"
    )
    if mismatch is not None:
        print(f"WARNING: {mismatch}", file=sys.stderr, flush=True)
    return mismatch


def _try_write_case_ids(
    spec: TaskReplayCasesSpec, out: Path, replay: TaskReplay, benchmark_key: str
) -> CaseIdTable | None:
    """Write the table, or None (one WARNING line) when the Sample ids cannot form one.

    WHY not a raise: an empty-string Sample id must not abort the image build for every
    Benchmark; the Cases are sealed by the digest and still serve. ``write_case_ids`` writes
    only after the table is built, so no file is left. Not a mismatch either: the build
    fails only against a COMMITTED table (D1).
    """

    assert replay.sample_ids is not None and replay.id_kind is not None  # noqa: S101
    try:
        return write_case_ids(
            replay.cases,
            replay.sample_ids,
            replay.id_kind,
            out,
            spec=spec,
            benchmark_key=benchmark_key,
        )
    except ValueError as exc:
        print(
            f"WARNING: {benchmark_key}: no dataset-id table written, its Sample ids cannot "
            f"form one: {exc}",
            file=sys.stderr,
            flush=True,
        )
        return None


def _table_difference(committed_raw: bytes, built: CaseIdTable) -> str | None:
    """How the committed table differs from the one just built, or None when they are equal.

    Example: "differs from the one this build made at case 17 (dataset_id)".
    """

    try:
        committed: CaseIdTable = decode_case_ids(committed_raw)
    except ValueError as exc:
        return f"is unreadable: {exc}"
    headers: list[str] = [
        name
        for name in ("benchmark_key", "case_digest", "case_count", "id_kind")
        if getattr(committed, name) != getattr(built, name)
    ]
    if headers:
        name: str = headers[0]
        return f"has {name} {getattr(committed, name)}, this build made {getattr(built, name)}"
    # WHY only after the header check: equal case_count and id_kind mean equal row counts
    # (CaseIdTable enforces it), so the strict zip cannot raise and abort the image build.
    changed: list[tuple[CaseIdRow, CaseIdRow]] = [
        (old_row, new_row)
        for old_row, new_row in zip(committed.rows, built.rows, strict=True)
        if old_row != new_row
    ]
    difference: str | None = None
    if changed:
        old_row, new_row = changed[0]
        fields: list[str] = [
            field
            for field in ("dataset_id", "prompt_sha256", "choice_order_sha256")
            if getattr(old_row, field) != getattr(new_row, field)
        ]
        difference = (
            f"differs from the one this build made at case {new_row.case_id} ({', '.join(fields)})"
        )
    return difference


def _skip_with_provenance(
    reason: str, out: Path, provenance: dict[str, Any] | None
) -> dict[str, Any]:
    """Write the SKIPPED marker, plus the label when the replay got far enough to make one.

    Returns the skip summary: ``cases`` 0, ``skipped`` and ``UNCONFIRMED_CASES_KEY`` carrying
    the reason, and ``provenance`` when there is a block.
    """

    print(f"WARNING: skipping {reason}", file=sys.stderr, flush=True)
    out.mkdir(parents=True, exist_ok=True)
    (out / SKIPPED_MARKER).write_text(reason + "\n", encoding="utf-8")
    skipped_summary: dict[str, Any] = {
        "cases": 0,
        "skipped": reason,
        UNCONFIRMED_CASES_KEY: reason,
        "out": str(out),
    }
    # WHY keep the block on a mismatch: that's exactly when on-call needs the commit
    # and the seed. A child that crashed returned none, so there is nothing to add.
    if provenance is not None:
        write_provenance(out, provenance)
        skipped_summary[PROVENANCE_KEY] = provenance
    return skipped_summary


def _prepare_nltk_data(spec: TaskReplayCasesSpec, out: Path) -> None:
    """Download the row's nltk resources into the bundle and check their seal (OME-1527, R8).

    Nothing happens on a row that declares none. A download that fails, or files that seal
    differently from ``nltk_data_digest``, removes the folder and is a TaskReplayError, so
    the Benchmark goes SKIPPED by name, as a broken Case Digest does; the other Benchmarks
    still build.
    """

    if not spec.nltk_resources:
        return
    corpus: Path = out / NLTK_DATA_DIR
    try:
        digest: str = download_nltk_data(corpus, spec.nltk_resources)
    except NltkDataError as exc:
        # WHY remove: a SKIPPED bundle must not ship half a corpus nobody sealed.
        shutil.rmtree(corpus, ignore_errors=True)
        raise TaskReplayError(f"{spec.task}: {exc}") from exc
    if digest != spec.nltk_data_digest:
        # WHY remove: the image must never carry corpus bytes that failed their seal.
        shutil.rmtree(corpus, ignore_errors=True)
        raise TaskReplayError(
            f"{spec.task}: nltk data {', '.join(spec.nltk_resources)} seals to {digest}, "
            f"not the pinned {spec.nltk_data_digest}"
        )


def fetch_pins_of(spec: TaskReplayCasesSpec) -> FetchPins:
    """What a replay of this declaration forces onto the eval's fetches (OME-1460)."""

    return FetchPins(
        source_pins=dict(spec.source_pins),
        shuffle_seed=spec.shuffle_seed,
        choice_shuffle_seed=spec.choice_shuffle_seed,
    )


def _replay_in_this_process(spec_path: Path, result_path: Path, cache_root: Path) -> None:
    """Stages 2 and 3 — the child's half: call the task function with the fetch pins
    enforced, render its Samples, write the result."""

    fields: dict[str, Any] = json.loads(spec_path.read_text(encoding="utf-8"))
    spec: TaskReplayCasesSpec = TaskReplayCasesSpec(**fields)
    # WHY first: a few evals fetch through a host that rate-limits anonymous builds (SAD:
    # GitHub's contents API, OME-1574); the prefetch fills the empty cache from a host that
    # serves the same checksummed files, so the loader finds them and skips its own call.
    # Before the recorder installs, so the provenance block still names the fetch the eval
    # itself makes, with its sha256 pin. A failed prefetch fails the replay, as before.
    prefetch_case_sources(spec.task, _inspect_evals_cache(cache_root))
    # INVARIANT: the module is imported BEFORE the enforcer installs, so a fetch helper it
    # bound by name at import (gsm8k's `hf_dataset`) is rebound too (R1, R4). The recorder
    # also records every fetch and forced seed; that record becomes the provenance block (OME-1492).
    task_function: Any = _resolve(spec.task)
    recorder: CaseSourceRecorder = CaseSourceRecorder(cache_root)
    recorder.install(fetch_pins_of(spec))
    # WHY watched: a task function that reads the model under test (niah sizes its haystack
    # for the model's tokenizer) would build its Cases for "none" (OME-1602, F3).
    reads: list[ModelRead]
    with model_reads() as reads:
        task: Any = task_function(**(spec.task_args or {}))
    refuse_model_reads(reads, "the task function")
    # WHY count before capture: capture drops the declaration's excluded Samples, and the
    # block reports both sides of that cut.
    yielded: int = len(task.dataset)
    prepared: list[PreparedCase]
    sample_ids: list[str | None]
    id_kind: IdKind
    prepared, sample_ids, id_kind = captured_cases_with_ids(task, spec)
    # WHY built after capture: a solver can fetch a file while rendering a Sample, and that
    # fetch belongs in the record too.
    block: dict[str, Any] = replay_provenance(recorder, spec, yielded=yielded, kept=len(prepared))
    result_path.write_text(
        json.dumps(
            {
                "prepared": prepared,
                PROVENANCE_KEY: block,
                # OME-1821: beside the Cases, never inside them (the Case Digest).
                "sample_ids": sample_ids,
                "id_kind": id_kind,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


__all__ = [
    "TASK_REPLAY_TIMEOUT_SECONDS",
    "TaskReplay",
    "TaskReplayError",
    "fetch_pins_of",
    "prepare_replayed_cases",
    "replay_environment",
    "replay_result",
    "replay_with_provenance",
    "replayed_cases",
]


if __name__ == "__main__":  # pragma: no cover - child-process entrypoint, run via replayed_cases
    _replay_in_this_process(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]))

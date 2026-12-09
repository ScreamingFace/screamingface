"""Prepare every immutable asset bundle required by the built-in Benchmark deployment."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from screamingface_engine.benchmarks.builtins import BUILTIN_DEPLOYMENT
from screamingface_engine.benchmarks.case_ids import CASE_IDS_MISMATCH_KEY
from screamingface_engine.benchmarks.deployment import (
    UNCONFIRMED_CASES_KEY,
    BenchmarkAssetPreparationError,
    BenchmarkAssetSummary,
)
from screamingface_engine.benchmarks.registry import DEFAULT_BENCHMARK_ASSETS_ROOT

#: Set to "1" only by the PR image job: after every bundle is prepared, fail the Benchmark build
#: if any was skipped because its Cases could not be confirmed (they changed, or could not be
#: fetched), so the PR can't merge (OME-1273, spec R11).
FAIL_BENCHMARK_BUILD_ON_UNCONFIRMED_CASES_ENV = (
    "SCREAMINGFACE_FAIL_BENCHMARK_BUILD_ON_UNCONFIRMED_CASES"
)


def prepare_builtin_assets(
    root: Path,
    on_prepared: Callable[[str, BenchmarkAssetSummary], None] | None = None,
    *,
    only: Sequence[str] | None = None,
) -> dict[str, BenchmarkAssetSummary]:
    """Build the built-in deployment's unique assets — all of them, or just those named."""

    return BUILTIN_DEPLOYMENT.prepare_assets(root, on_prepared, only=only)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=DEFAULT_BENCHMARK_ASSETS_ROOT)
    parser.add_argument(
        "--bundle",
        action="append",
        dest="bundles",
        metavar="ID",
        help=(
            "prepare only this bundle, repeat for several; omit to prepare all of them, "
            "as the image build does. Use it to redo just the bundles a failed run left "
            "missing, instead of downloading every dataset again"
        ),
    )
    parser.add_argument(
        "--list-bundles",
        action="store_true",
        help="print every bundle id, one per line, and download nothing",
    )
    parser.add_argument(
        "--for-benchmarks",
        metavar="IDS",
        default="",
        help=(
            "with --list-bundles: print only the bundles these Benchmarks read "
            "(comma-separated Benchmark ids, e.g. 'medxpert,inspect-gsm8k'); blank means "
            "every bundle. A run of one Benchmark then prepares one dataset, not all of them"
        ),
    )
    args = parser.parse_args(argv)

    named: tuple[str, ...] = _named_benchmarks(args.for_benchmarks)
    if named and not args.list_bundles:
        parser.error("--for-benchmarks only narrows --list-bundles; name bundles with --bundle")

    if args.list_bundles:
        # WHY before anything else: a caller deciding WHICH bundles are still missing must be
        # able to ask without touching the asset tree.
        return _list_bundles(named)

    only: tuple[str, ...] | None = tuple(args.bundles) if args.bundles else None
    if only is not None:
        # WHY validated HERE and not by catching the orchestrator's ValueError: a preparer
        # decoding a dataset row raises ValueError too (json.JSONDecodeError subclasses it),
        # so an except around the prepare step would relabel a malformed HF row as an operator typo
        # and discard its traceback — the exact laundering BenchmarkAssetPreparerContractError
        # exists to prevent. A typo is knowable before any download starts; check it there.
        unknown = sorted(set(only) - set(BUILTIN_DEPLOYMENT.asset_bundle_ids))
        if unknown:
            print(f"no such asset bundle(s): {', '.join(unknown)}", file=sys.stderr)
            return 1
    return _prepare(args.root, only)


def _named_benchmarks(raw: str) -> tuple[str, ...]:
    """Split a comma-separated list of Benchmark ids; blank means none were named.

    Worked example: " medxpert, inspect-gsm8k ,medxpert" → ("medxpert", "inspect-gsm8k"). The
    same rule as the paid smoke's own `benchmarks` field, so both read one value the same way.
    """

    pieces: list[str] = [piece.strip() for piece in raw.split(",")]
    return tuple(dict.fromkeys(piece for piece in pieces if piece))


def _list_bundles(named: tuple[str, ...]) -> int:
    """Print the bundle ids, one per line: every bundle, or only the named Benchmarks' own."""

    bundle_ids: tuple[str, ...] | None = (
        _bundles_for(named) if named else BUILTIN_DEPLOYMENT.asset_bundle_ids
    )
    if bundle_ids is None:
        return 1
    for bundle_id in sorted(bundle_ids):
        print(bundle_id)
    return 0


def _bundles_for(named: tuple[str, ...]) -> tuple[str, ...] | None:
    """The bundles the named Benchmarks read, each once; None (and a message) for an unknown id.

    WHY through the registrations, not "the bundle is called like its Benchmark": several
    Benchmarks may share one bundle, and then the two names differ.
    WHY refuse an unknown id: a typo would otherwise list nothing, the caller would prepare
    nothing, and the run would start on an empty asset tree.
    """

    bundle_of: dict[str, str] = {
        registration.benchmark.id: registration.asset_bundle.id
        for registration in BUILTIN_DEPLOYMENT.registrations
    }
    unknown: list[str] = sorted(set(named) - set(bundle_of))
    if unknown:
        print(f"no such Benchmark(s): {', '.join(unknown)}", file=sys.stderr)
        return None
    return tuple(dict.fromkeys(bundle_of[benchmark_id] for benchmark_id in named))


def _prepare(root: Path, only: tuple[str, ...] | None) -> int:
    """Download and write out the selected benchmarks' datasets.

    Prints one JSON audit record per bundle as it lands, so a failure partway still leaves
    a record of everything that completed before it. `only` is None for all of them.
    """

    def emit(bundle: str, summary: BenchmarkAssetSummary) -> None:
        # WHY stream rather than print at the end: a refusal partway through must still leave
        # the completed bundles' evidence in the build log, which is the point of the record.
        record = {"root": str(root), "bundle": bundle, "summary": summary}
        # WHY `default=str` AND the guard: this runs inside the preparation loop, so a record
        # json cannot encode would abort every bundle after this one. `default=` covers values
        # but is NEVER consulted for keys, and cannot rescue a circular or over-deep summary
        # either — so the encoder itself is fenced. A reporting fault must cost fidelity in one
        # record, never the assets the image is being built to carry.
        try:
            line = json.dumps(record, default=str)
        except (TypeError, ValueError, RecursionError) as exc:
            # The bundle still completed; say so, and name the reporting fault instead.
            line = json.dumps(
                {
                    "root": str(root),
                    "bundle": bundle,
                    "summary_unreportable": type(exc).__name__,
                }
            )
        print(line, flush=True)

    try:
        prepared: dict[str, BenchmarkAssetSummary] = prepare_builtin_assets(root, emit, only=only)
    except BenchmarkAssetPreparationError as exc:
        print(f"benchmark asset preparation failed: {exc}", file=sys.stderr)
        return 1
    return _failed_build(
        prepared,
        strict=os.environ.get(FAIL_BENCHMARK_BUILD_ON_UNCONFIRMED_CASES_ENV) == "1",
    )


def _fail_benchmark_build_on_unconfirmed_cases(prepared: dict[str, BenchmarkAssetSummary]) -> int:
    """Strict mode: list every bundle skipped for unconfirmed Cases or holding a stale
    dataset-id table (OME-1821), and fail if there is any."""

    return _failed_build(prepared, strict=True)


def _failed_build(prepared: dict[str, BenchmarkAssetSummary], *, strict: bool) -> int:
    """List every bundle that must fail this build, and return 1 if there is any.

    Unconfirmed Cases fail only a ``strict`` build (the PR image job; dev and release builds
    skip that Benchmark and ship the rest). A dataset-id table mismatch fails EVERY build
    (OME-1821, owner 2026-12-09), the bundle's Cases still written.

    WHY after the loop, not inside the preparer: one run reports every failing bundle, so a
    dependency bump that moves three Benchmarks shows all three in one CI log.
    """

    unconfirmed: dict[str, str] = (
        {
            bundle: str(summary[UNCONFIRMED_CASES_KEY])
            for bundle, summary in prepared.items()
            if UNCONFIRMED_CASES_KEY in summary
        }
        if strict
        else {}
    )
    # FEATURE (OME-1821, D1): a bundle whose rebuilt dataset-id table differs from the one
    # committed in the package. Its Cases are sealed, so it still serves; but the Case Digest
    # does not cover dataset ids, so a stale table must be neither promoted nor shipped
    # (PR #2327 review, finding 2).
    mismatched: dict[str, str] = {
        bundle: str(summary[CASE_IDS_MISMATCH_KEY])
        for bundle, summary in prepared.items()
        if CASE_IDS_MISMATCH_KEY in summary
    }
    for bundle, reason in (*unconfirmed.items(), *mismatched.items()):
        print(f"{bundle}: {reason}", file=sys.stderr)
    if unconfirmed:
        print(
            f"benchmark asset preparation failed: {len(unconfirmed)} bundle(s) have unconfirmed "
            f"Cases ({FAIL_BENCHMARK_BUILD_ON_UNCONFIRMED_CASES_ENV}=1)",
            file=sys.stderr,
        )
    if mismatched:
        # WHY neutral: a replay that sent no ids, or ids that no longer form a table, is not
        # fixed by recommitting; only a table this build made and that is intended may be.
        print(
            f"benchmark asset preparation failed: {len(mismatched)} bundle(s) disagree with "
            "the committed dataset-id table (each reason above). Where this build made the "
            "intended table, commit it with "
            "`just engine map-dataset-ids --bundle <dir> --commit <key>`; where it made none, "
            "fix the replay first. This fails every build (OME-1821).",
            file=sys.stderr,
        )
    return 1 if unconfirmed or mismatched else 0


if __name__ == "__main__":  # pragma: no cover - process entrypoint
    raise SystemExit(main())


__all__ = ["prepare_builtin_assets"]

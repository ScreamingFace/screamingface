"""One deployment declaration drives runtime discovery and image asset preparation."""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from screamingface_engine.benchmarks import prepare as prepare_module
from screamingface_engine.benchmarks.builtins import BUILTIN_DEPLOYMENT, BUILTIN_REGISTRATIONS
from screamingface_engine.benchmarks.definition import Benchmark, BenchmarkDeclaration
from screamingface_engine.benchmarks.deployment import (
    UNCONFIRMED_CASES_KEY,
    BenchmarkAssetBundle,
    BenchmarkAssetPreparationError,
    BenchmarkAssetPreparerContractError,
    BenchmarkDeployment,
    BenchmarkRegistration,
)
from screamingface_engine.benchmarks.medxpert.prepare import PrepareError as MedXpertPrepareError
from screamingface_engine.benchmarks.registry import DEFAULT_BENCHMARK_ASSETS_ROOT
from url4 import Text
from url4.peer.server import Url4Node

# WHY resolved + checked: the workflow guard reads a file OUTSIDE this app. In a standalone
# engine checkout the monorepo siblings are simply absent, and a guard that cannot see its
# subject must say so rather than fail as if the subject were wrong.
REPOSITORY_ROOT = Path(__file__).parents[4].resolve()
BENCHMARKS_PACKAGE = Path(__file__).parents[2] / "src" / "screamingface_engine" / "benchmarks"
# INVARIANT: the family segment is derived from the family packages that exist on disk, so the
# guard matches only what its failure message claims — a family-specific invocation. A bare
# `[a-z0-9_]+` also matched `benchmarks.deployment.prepare_assets`, blaming the orchestrator.
# WHY not bundle ids: this guard matches module paths, and the codebase already separates the
# two (`draco-3pass` is a benchmark id over the `draco` bundle). A family that renamed its
# bundle id away from its package name would silently stop being guarded at all.
FAMILY_PACKAGES = tuple(
    sorted(path.parent.name for path in BENCHMARKS_PACKAGE.glob("*/prepare.py"))
)
# WHY the two non-literal branches: reintroduction does not have to spell a family out. The
# SDK already builds this exact path from a variable (`_runtime/cli.py`), and a shell loop
# (`for b in draco ifeval healthbench`) is the natural way back into a Dockerfile or script.
# A guard that only matches literals would pass green on precisely the shapes most likely to
# return, so a computed family segment counts as a family-specific invocation too.
_COMPUTED_FAMILY = r"\$\{?[A-Za-z_][A-Za-z0-9_]*\}?|\{[A-Za-z_][A-Za-z0-9_]*\}"
_FAMILY_PREPARER = re.compile(
    r"screamingface_engine\.benchmarks\.(?:"
    + "|".join(re.escape(family) for family in FAMILY_PACKAGES)
    + "|"
    + _COMPUTED_FAMILY
    + r")\.prepare\b"
)


def _benchmark(benchmark_id: str) -> Benchmark:
    return Benchmark(
        id=benchmark_id,
        title=benchmark_id,
        description=f"{benchmark_id} description",
        revision="revision-1",
        case_count=1,
        build=lambda _selected: Text("protocol"),
        declaration=BenchmarkDeclaration(
            failure_policy="coverage_declare",
            interaction="single_shot",
            difficulty="easy",
        ),
    )


def test_deployment_prepares_each_shared_bundle_once_in_stable_directories(
    tmp_path: Path,
) -> None:
    calls: list[Path] = []

    def prepare(out: Path) -> dict[str, object]:
        calls.append(out)
        return {"cases": len(calls), "out": str(out)}

    shared = BenchmarkAssetBundle(id="shared", prepare=prepare)
    alpha = BenchmarkAssetBundle(id="alpha", prepare=prepare)
    deployment = BenchmarkDeployment(
        (
            BenchmarkRegistration(_benchmark("one"), asset_bundle=shared),
            BenchmarkRegistration(_benchmark("two"), asset_bundle=shared),
            BenchmarkRegistration(_benchmark("three"), asset_bundle=alpha),
        )
    )

    prepared = deployment.prepare_assets(tmp_path)

    assert tuple(benchmark.id for benchmark in deployment.benchmarks) == (
        "one",
        "three",
        "two",
    )
    assert calls == [tmp_path / "alpha", tmp_path / "shared"]
    assert prepared == {
        "alpha": {"cases": 1, "out": str(tmp_path / "alpha")},
        "shared": {"cases": 2, "out": str(tmp_path / "shared")},
    }
    assert all(path.is_dir() for path in calls)


def test_builtin_prepare_cli_prints_one_auditable_record_per_bundle(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    summaries = {
        "draco": {"cases": 100},
        "healthbench": {"professional_cases": 525, "declared_worst30_cases": 157},
        "ifeval": {"cases": 541, "patched_keys": [146, 179]},
    }

    def prepare(_root: Path, on_prepared: object = None, **_only: object) -> dict[str, object]:
        for bundle, summary in summaries.items():
            if on_prepared is not None:
                on_prepared(bundle, summary)  # type: ignore[operator]
        return summaries

    monkeypatch.setattr(prepare_module, "prepare_builtin_assets", prepare)

    assert prepare_module.main(["--root", str(tmp_path)]) == 0

    records = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert records == [
        {"root": str(tmp_path), "bundle": bundle, "summary": summary}
        for bundle, summary in summaries.items()
    ]


def test_builtin_prepare_cli_reports_declared_refusal_without_traceback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def refuse(_root: Path, _on_prepared: object = None, **_only: object) -> dict[str, object]:
        raise BenchmarkAssetPreparationError("frozen answer key drifted")

    monkeypatch.setattr(prepare_module, "prepare_builtin_assets", refuse)

    assert prepare_module.main(["--root", str(tmp_path)]) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "benchmark asset preparation failed: frozen answer key drifted\n"
    assert "Traceback" not in captured.err


def test_builtin_prepare_cli_does_not_hide_unexpected_failures(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def explode(_root: Path, _on_prepared: object = None, **_only: object) -> dict[str, object]:
        raise AssertionError("programming defect")

    monkeypatch.setattr(prepare_module, "prepare_builtin_assets", explode)

    with pytest.raises(AssertionError, match="programming defect"):
        prepare_module.main(["--root", str(tmp_path)])


def test_a_decode_failure_is_not_relabelled_as_a_bundle_selection_mistake(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A malformed dataset row must surface as itself, traceback intact.

    INVARIANT: five preparers call `json.loads` on dataset rows, and `json.JSONDecodeError`
    subclasses `ValueError` — so an `except ValueError` around the prepare step would print an
    operator-facing "selection failed" line for a dataset fault and swallow the stack,
    sending someone hunting for a typo that does not exist. Unknown bundle ids are caught
    before any preparer runs instead.
    """

    def explode(_root: Path, _on_prepared: object = None, **_only: object) -> dict[str, object]:
        raise json.JSONDecodeError("Expecting value", "", 0)

    monkeypatch.setattr(prepare_module, "prepare_builtin_assets", explode)

    with pytest.raises(json.JSONDecodeError):
        prepare_module.main(["--root", str(tmp_path)])


def test_an_unknown_bundle_id_is_refused_before_any_preparer_runs(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuse(*_args: object, **_kwargs: object) -> dict[str, object]:
        raise AssertionError("a typo must not reach the preparers")

    monkeypatch.setattr(prepare_module, "prepare_builtin_assets", refuse)

    assert prepare_module.main(["--root", str(tmp_path), "--bundle", "ghost"]) == 1
    assert "ghost" in capsys.readouterr().err


@pytest.mark.parametrize(
    "error_type",
    (MedXpertPrepareError,),
)
def test_family_preparation_refusals_share_the_operator_error_boundary(
    error_type: type[Exception],
) -> None:
    assert issubclass(error_type, BenchmarkAssetPreparationError)


def test_conflicting_physical_bundles_cannot_share_a_directory_id() -> None:
    first = BenchmarkAssetBundle(id="shared", prepare=lambda _out: {})
    second = BenchmarkAssetBundle(id="shared", prepare=lambda _out: {})

    with pytest.raises(ValueError, match="conflicting BenchmarkAssetBundles"):
        BenchmarkDeployment(
            (
                BenchmarkRegistration(_benchmark("one"), asset_bundle=first),
                BenchmarkRegistration(_benchmark("two"), asset_bundle=second),
            )
        )


@pytest.mark.parametrize("bundle_id", ("../escape", "nested/path", "UPPER", "-leading"))
def test_asset_bundle_ids_are_safe_directory_names(bundle_id: str) -> None:
    with pytest.raises(ValueError, match="path-safe"):
        BenchmarkAssetBundle(id=bundle_id, prepare=lambda _out: {})


def _installer_bundle_id(registration: BenchmarkRegistration) -> str | None:
    """The bundle directory the benchmark's OWN installer reads, or None when it declares none.

    Two declaration protocols, closest-to-the-installer first (owner-approved
    amendment, 2026-09-16): a table-registered benchmark (benchmarks-as-rows plugins) stamps
    ``ASSET_BUNDLE_ID`` on the installer FUNCTION itself; a home-grown family module
    exports it as a module constant beside the installer — see
    ``benchmarks/gdpval/variant.py``. Either way the value is read from the benchmark itself
    rather than from a second list, and it is the directory the installer actually
    opens at runtime.
    """

    stamped = getattr(registration.benchmark.install, "ASSET_BUNDLE_ID", None)
    if stamped is not None:
        return stamped
    module = sys.modules.get(registration.benchmark.install.__module__)
    return getattr(module, "ASSET_BUNDLE_ID", None)


def _family_package(registration: BenchmarkRegistration) -> str:
    """The family package a benchmark's installer lives in — ``...benchmarks.<family>.<module>``."""

    return registration.benchmark.install.__module__.split(".")[-2]


@pytest.mark.parametrize(
    "registration",
    BUILTIN_DEPLOYMENT.registrations,
    ids=lambda registration: registration.benchmark.id,
)
def test_every_benchmark_is_registered_against_the_bundle_its_installer_reads(
    registration: BenchmarkRegistration,
) -> None:
    """INVARIANT: the deployment prepares the directory the benchmark goes on to open.

    WHY derived rather than a hand-written benchmark->bundle map (OME-1095): the map had to be
    edited for every new benchmark, and it could only ever restate what the registration already
    says. Registering a benchmark against another family's bundle prepares one directory and reads
    another — the benchmark's assets are simply absent at runtime — and that is what this catches
    for a benchmark nobody has written yet.
    """

    declared = _installer_bundle_id(registration)

    assert declared is not None, (
        f"{registration.benchmark.id} installs from "
        f"{registration.benchmark.install.__module__}, which exports no ASSET_BUNDLE_ID; "
        "a benchmark must name the asset directory it reads next to the installer that reads it"
    )
    assert declared == registration.asset_bundle.id, (
        f"{registration.benchmark.id} is registered against bundle "
        f"{registration.asset_bundle.id!r} but its installer reads {declared!r}"
    )


def test_the_bundle_provenance_check_covers_a_benchmark_the_registry_has_never_seen(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The check is a pure function of a registration — it holds no benchmark ids of its own.

    A throwaway benchmark declared here, never added to ``BUILTIN_DEPLOYMENT``, goes through the
    same helper the built-ins do, and the helper both accepts the matched bundle and rejects
    a borrowed one. That is the property this test claims and nothing more: it exercises the
    helper, not a real benchmark's runtime — an actual seventh benchmark is only proven by adding
    one.
    """

    family = ModuleType("screamingface_engine.benchmarks.throwaway.exam")
    family.ASSET_BUNDLE_ID = "throwaway"  # type: ignore[attr-defined]

    def install(_node: Url4Node, _assets: Path) -> None:
        """The benchmark's installer, defined in its family module beside the constant above."""

    install.__module__ = family.__name__
    monkeypatch.setitem(sys.modules, family.__name__, family)
    bundle = BenchmarkAssetBundle(id="throwaway", prepare=lambda _out: {})
    benchmark = replace(_benchmark("throwaway-text"), install=install)

    matched = BenchmarkRegistration(benchmark, asset_bundle=bundle)
    assert _installer_bundle_id(matched) == matched.asset_bundle.id
    assert _family_package(matched) == "throwaway"

    borrowed = BenchmarkRegistration(
        benchmark,
        asset_bundle=BenchmarkAssetBundle(id="someone-elses", prepare=lambda _out: {}),
    )
    assert _installer_bundle_id(borrowed) != borrowed.asset_bundle.id


def test_benchmark_image_invokes_only_the_registered_asset_orchestrator() -> None:
    dockerfile = Path(__file__).parents[2] / "Dockerfile.benchmark"
    body = dockerfile.read_text(encoding="utf-8")

    expected = f"-m screamingface_engine.benchmarks.prepare --root {DEFAULT_BENCHMARK_ASSETS_ROOT}"
    assert expected in body
    # INVARIANT: no family-specific invocation may recreate a second deployment manifest.
    assert _FAMILY_PREPARER.search(body) is None


def test_benchmark_bundles_are_built_on_the_build_machines_cpu_for_every_target() -> None:
    # INVARIANT: the prepare stage runs on $BUILDPLATFORM, so the arm64 image carries the bundles
    # built on amd64. A Case sealed on linux/amd64 (GDP.pdf's JPEG 2000 PDF) cannot be rebuilt
    # byte for byte on arm64, so an arm64 prepare would fail its Case Digest (OME-1875).
    body = (Path(__file__).parents[2] / "Dockerfile.benchmark").read_text(encoding="utf-8")

    assert "FROM --platform=$BUILDPLATFORM ${BASE} AS prepare" in body


def test_benchmark_image_ci_names_the_complete_build() -> None:
    workflow = REPOSITORY_ROOT / ".github" / "workflows" / "screamingface-engine-tests.yml"
    if not workflow.is_file():
        pytest.skip("engine checked out apart from the monorepo; the workflow is absent")
    body = workflow.read_text(encoding="utf-8")

    assert "Build the benchmark image" in body
    assert "Build the DRACO benchmark image" not in body


def test_a_refusal_still_reports_the_bundles_that_already_completed(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """INVARIANT: evidence for a completed prepare survives a later bundle's refusal.

    WHY: bundles prepare in ID order and write real files as they go. Printing only after the
    whole sequence succeeds means an operator reading the build log cannot tell which
    bundles landed — losing exactly the audit trail this unit exists to provide.
    """

    def good(out: Path) -> dict[str, object]:
        return {"cases": 100, "out": str(out)}

    def refuse(_out: Path) -> dict[str, object]:
        raise BenchmarkAssetPreparationError("frozen answer key drifted")

    deployment = BenchmarkDeployment(
        (
            BenchmarkRegistration(
                _benchmark("one"), asset_bundle=BenchmarkAssetBundle(id="alpha", prepare=good)
            ),
            BenchmarkRegistration(
                _benchmark("two"), asset_bundle=BenchmarkAssetBundle(id="beta", prepare=refuse)
            ),
        )
    )
    monkeypatch.setattr(prepare_module, "prepare_builtin_assets", deployment.prepare_assets)

    assert prepare_module.main(["--root", str(tmp_path)]) == 1

    captured = capsys.readouterr()
    records = [json.loads(line) for line in captured.out.splitlines() if line.strip()]
    assert records == [
        {
            "root": str(tmp_path),
            "bundle": "alpha",
            "summary": {"cases": 100, "out": str(tmp_path / "alpha")},
        }
    ]
    assert captured.err == "benchmark asset preparation failed: frozen answer key drifted\n"


def test_the_family_guard_does_not_flag_the_orchestrator_itself() -> None:
    """WHY: the guard's message blames a family-specific invocation, so it must only match one."""

    assert _FAMILY_PREPARER.search("-m screamingface_engine.benchmarks.prepare --root /x") is None
    assert (
        _FAMILY_PREPARER.search("screamingface_engine.benchmarks.deployment.prepare_assets(root)")
        is None
    )
    assert (
        _FAMILY_PREPARER.search("screamingface_engine.benchmarks.registry.prepare_everything()")
        is None
    )
    assert _FAMILY_PREPARER.search("-m screamingface_engine.benchmarks.medxpert.prepare --out /x")


def test_the_family_guard_covers_every_family_preparer_package() -> None:
    """WHY: a guard derived from a mistyped path would match nothing and pass in silence.

    Both sides are derived (OME-1095): the families found on disk must be exactly the
    families the registered benchmarks install from, so a preparer package nobody deploys — or a
    deployed family whose preparer vanished — fails here instead of going unguarded.
    """

    assert FAMILY_PACKAGES
    # WHY STATIC only (OME-1115): plugin-contributed registrations install from their
    # own top-level package, outside the core benchmarks/<family> geography this guard
    # derives from; the per-benchmark bundle-id conformance above still covers them.
    assert set(FAMILY_PACKAGES) == {
        _family_package(registration) for registration in BUILTIN_REGISTRATIONS
    }
    for family in FAMILY_PACKAGES:
        assert _FAMILY_PREPARER.search(f"-m screamingface_engine.benchmarks.{family}.prepare")


def _stale_preparer_deployment() -> BenchmarkDeployment:
    def stale(_out: Path) -> None:
        return None

    return BenchmarkDeployment(
        (
            BenchmarkRegistration(
                _benchmark("one"),
                asset_bundle=BenchmarkAssetBundle(id="alpha", prepare=stale),  # type: ignore[arg-type]
            ),
        )
    )


def test_a_preparer_ignoring_the_summary_contract_fails_by_name(tmp_path: Path) -> None:
    """WHY: a preparer still written against the old `-> None` port should say so by name.

    INVARIANT: it is a *defect*, not an operator refusal, so it must not be a
    `BenchmarkAssetPreparationError` — that class is the CLI's exit-1 channel for dataset and
    answer-key drift, and a wrongly-typed preparer sends an operator hunting for drift that
    does not exist.
    """

    with pytest.raises(BenchmarkAssetPreparerContractError, match="summary mapping"):
        _stale_preparer_deployment().prepare_assets(tmp_path)

    assert not issubclass(BenchmarkAssetPreparerContractError, BenchmarkAssetPreparationError)


def test_a_preparer_contract_defect_reaches_the_operator_as_a_traceback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """INVARIANT: the CLI must not launder a preparer defect into a one-line exit 1."""

    deployment = _stale_preparer_deployment()
    monkeypatch.setattr(prepare_module, "prepare_builtin_assets", deployment.prepare_assets)

    with pytest.raises(BenchmarkAssetPreparerContractError, match="summary mapping"):
        prepare_module.main(["--root", str(tmp_path)])


def test_an_unserializable_summary_value_does_not_abort_the_remaining_bundles(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """INVARIANT: a fault in the audit record must not stop assets from being prepared.

    WHY: the record is printed from inside the preparation loop, so a `json.dumps` refusal on
    the first bundle's summary would leave every later bundle unbaked — the image would ship
    missing assets because of a *reporting* problem.
    """

    def exotic(out: Path) -> dict[str, object]:
        return {"cases": 1, "out": out}

    def plain(out: Path) -> dict[str, object]:
        return {"cases": 2, "out": str(out)}

    deployment = BenchmarkDeployment(
        (
            BenchmarkRegistration(
                _benchmark("one"), asset_bundle=BenchmarkAssetBundle(id="alpha", prepare=exotic)
            ),
            BenchmarkRegistration(
                _benchmark("two"), asset_bundle=BenchmarkAssetBundle(id="beta", prepare=plain)
            ),
        )
    )
    monkeypatch.setattr(prepare_module, "prepare_builtin_assets", deployment.prepare_assets)

    assert prepare_module.main(["--root", str(tmp_path)]) == 0

    records = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert records == [
        {
            "root": str(tmp_path),
            "bundle": "alpha",
            "summary": {"cases": 1, "out": str(tmp_path / "alpha")},
        },
        {
            "root": str(tmp_path),
            "bundle": "beta",
            "summary": {"cases": 2, "out": str(tmp_path / "beta")},
        },
    ]
    assert (tmp_path / "beta").is_dir()


def test_an_unserializable_summary_key_does_not_abort_the_remaining_bundles(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """WHY: `default=` is never consulted for KEYS, so a value-only guard is half a guard."""

    summaries: dict[str, dict[Any, Any]] = {
        "draco": {"cases": 100},
        "healthbench": {Path("professional"): 525},
        "ifeval": {"cases": 541},
    }

    def prepare(_root: Path, on_prepared: object = None, **_only: object) -> dict[str, object]:
        for bundle, summary in summaries.items():
            if on_prepared is not None:
                on_prepared(bundle, summary)  # type: ignore[operator]
        return dict(summaries)

    monkeypatch.setattr(prepare_module, "prepare_builtin_assets", prepare)

    assert prepare_module.main(["--root", str(tmp_path)]) == 0

    records = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [record["bundle"] for record in records] == ["draco", "healthbench", "ifeval"]
    assert records[1]["summary_unreportable"] == "TypeError"
    assert records[2]["summary"] == {"cases": 541}


def test_the_family_guard_matches_a_computed_family_segment() -> None:
    """WHY: reintroduction is likelier as a loop variable than as three literal lines."""

    assert _FAMILY_PREPARER.search("-m screamingface_engine.benchmarks.$b.prepare --out /x")
    assert _FAMILY_PREPARER.search("-m screamingface_engine.benchmarks.${family}.prepare")
    assert _FAMILY_PREPARER.search('f"screamingface_engine.benchmarks.{name}.prepare"')
    # The orchestrator itself still must not match.
    assert _FAMILY_PREPARER.search("-m screamingface_engine.benchmarks.prepare --root /x") is None


def _two_bundle_deployment(calls: list[Path]) -> BenchmarkDeployment:
    """A deployment whose two bundles each record the directory they were prepared into."""

    def prepare(out: Path) -> dict[str, object]:
        calls.append(out)
        return {"cases": 1, "out": str(out)}

    return BenchmarkDeployment(
        (
            BenchmarkRegistration(_benchmark("one"), asset_bundle=_bundle("alpha", prepare)),
            BenchmarkRegistration(_benchmark("two"), asset_bundle=_bundle("beta", prepare)),
        )
    )


def _bundle(bundle_id: str, prepare: Any) -> BenchmarkAssetBundle:
    return BenchmarkAssetBundle(id=bundle_id, prepare=prepare)


def test_preparing_a_named_subset_leaves_every_other_bundle_untouched(tmp_path: Path) -> None:
    """INVARIANT: a resumed prepare must not re-enter a bundle that already completed.

    The imported preparer refuses a non-empty directory by design, so without a way to name
    the bundles still missing, one interrupted prepare forces every sibling to be deleted and
    re-downloaded. Selection is what makes the prepare step resumable.
    """

    calls: list[Path] = []

    prepared = _two_bundle_deployment(calls).prepare_assets(tmp_path, only=("beta",))

    assert calls == [tmp_path / "beta"]
    assert set(prepared) == {"beta"}
    assert not (tmp_path / "alpha").exists()


def test_selecting_a_bundle_the_deployment_never_declared_refuses_by_name(
    tmp_path: Path,
) -> None:
    """A silent no-op would look exactly like a successful prepare in a build log."""

    calls: list[Path] = []

    with pytest.raises(ValueError, match="ghost"):
        _two_bundle_deployment(calls).prepare_assets(tmp_path, only=("beta", "ghost"))

    assert calls == []


def test_prepare_cli_prepares_only_the_bundles_named_on_the_command_line(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}

    def prepare(root: Path, on_prepared: Any = None, *, only: Any = None) -> dict[str, Any]:
        seen["only"] = only
        if on_prepared is not None:
            on_prepared("medxpert", {"cases": 1})
        return {"medxpert": {"cases": 1}}

    monkeypatch.setattr(prepare_module, "prepare_builtin_assets", prepare)

    # A REAL bundle id: main() refuses an undeclared one before any preparer runs, so a
    # made-up name would exercise the refusal rather than the forwarding this test pins.
    assert prepare_module.main(["--root", str(tmp_path), "--bundle", "medxpert"]) == 0

    assert seen["only"] == ("medxpert",)
    records = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [record["bundle"] for record in records] == ["medxpert"]


def test_prepare_cli_lists_bundle_ids_without_preparing_anything(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The recipe asks WHICH bundles exist before deciding which are still missing."""

    def refuse(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        raise AssertionError("--list-bundles must not prepare anything")

    monkeypatch.setattr(prepare_module, "prepare_builtin_assets", refuse)

    assert prepare_module.main(["--list-bundles"]) == 0

    listed = capsys.readouterr().out.split()
    assert listed == sorted(listed)
    assert "medxpert" in listed


def _refuse_to_prepare(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
    """Stand-in for the preparer: listing bundles must never download anything."""
    raise AssertionError("--list-bundles must not prepare anything")


def test_prepare_cli_lists_only_the_bundles_the_named_benchmarks_read(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """INVARIANT: a run of one Benchmark prepares that Benchmark's dataset, not all of them.

    The paid smoke asks this before it downloads. Listing every bundle for a one-Benchmark
    press cost 25 minutes of downloads to grade 2 Cases (run 45538646440).
    """
    monkeypatch.setattr(prepare_module, "prepare_builtin_assets", _refuse_to_prepare)

    status: int = prepare_module.main(
        ["--list-bundles", "--for-benchmarks", " medxpert, ,medxpert"]
    )

    # A REAL Benchmark id, with the spaces, the empty piece and the repeat a person types.
    # (The narrowing itself is pinned on a three-Benchmark deployment in the next test: the
    # Engine without its `benchmarks` extra, as CI runs it, has this one bundle.)
    assert status == 0
    assert capsys.readouterr().out.split() == ["medxpert"]


def test_prepare_cli_lists_a_bundle_two_named_benchmarks_share_once(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """INVARIANT: the bundle comes from the registration, never from the Benchmark's name.

    Two Benchmarks may read one bundle whose id is neither of theirs. Naming both lists that
    bundle once; guessing "bundle id = Benchmark id" would ask for two bundles that do not exist.
    """
    shared = BenchmarkAssetBundle(id="shared", prepare=lambda _out: {})
    deployment = BenchmarkDeployment(
        (
            BenchmarkRegistration(_benchmark("one"), asset_bundle=shared),
            BenchmarkRegistration(_benchmark("two"), asset_bundle=shared),
            BenchmarkRegistration(
                _benchmark("three"),
                asset_bundle=BenchmarkAssetBundle(id="alpha", prepare=lambda _out: {}),
            ),
        )
    )
    monkeypatch.setattr(prepare_module, "BUILTIN_DEPLOYMENT", deployment)
    monkeypatch.setattr(prepare_module, "prepare_builtin_assets", _refuse_to_prepare)

    assert prepare_module.main(["--list-bundles", "--for-benchmarks", "one,two"]) == 0

    assert capsys.readouterr().out.split() == ["shared"]


def test_prepare_cli_refuses_an_unknown_benchmark_and_lists_nothing(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """INVARIANT: a typo fails the listing; it never becomes "nothing to prepare".

    The caller prepares whatever is listed. An empty list with exit 0 would start the run on an
    empty asset tree.
    """
    monkeypatch.setattr(prepare_module, "prepare_builtin_assets", _refuse_to_prepare)

    status: int = prepare_module.main(["--list-bundles", "--for-benchmarks", "medxpert,medxpertt"])

    captured = capsys.readouterr()
    assert status == 1
    assert captured.out == ""
    assert "no such Benchmark(s): medxpertt" in captured.err


@pytest.mark.parametrize("blank", ["", "  ", " , ,"])
def test_prepare_cli_lists_every_bundle_when_no_benchmark_is_named(
    blank: str,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A blank field is "unset", as on the paid smoke button: the whole shelf is listed."""
    monkeypatch.setattr(prepare_module, "prepare_builtin_assets", _refuse_to_prepare)

    assert prepare_module.main(["--list-bundles", "--for-benchmarks", blank]) == 0

    assert capsys.readouterr().out.split() == sorted(BUILTIN_DEPLOYMENT.asset_bundle_ids)


def test_prepare_cli_refuses_named_benchmarks_outside_a_listing(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Naming Benchmarks only narrows the listing; on a prepare it would be silently ignored."""
    monkeypatch.setattr(prepare_module, "prepare_builtin_assets", _refuse_to_prepare)

    with pytest.raises(SystemExit) as refused:
        prepare_module.main(["--root", str(tmp_path), "--for-benchmarks", "medxpert"])

    assert refused.value.code == 2
    assert "--for-benchmarks only narrows --list-bundles" in capsys.readouterr().err


def test_every_benchmark_image_build_passes_the_hugging_face_token_secret() -> None:
    """Gated datasets (xstest_safe, OME-1269) prepare only with the ``hf_token`` BuildKit
    secret, because ``docker build`` never sees a shell's variables. A builder that
    forgets it either fails its prepare by name or skips the benchmark, and the kind lane
    that exercises ``deploy/kind/up.sh`` skips in CI without a cluster — so pin it
    here, for every workflow and script that builds the image (review on PR #1112)."""

    if not (REPOSITORY_ROOT / ".github" / "workflows").is_dir():
        pytest.skip("engine checked out apart from the monorepo; the workflows are absent")
    candidates: list[Path] = [
        *(REPOSITORY_ROOT / ".github" / "workflows").glob("*.yml"),
        *REPOSITORY_ROOT.glob("apps/*/deploy/**/*.sh"),
        *REPOSITORY_ROOT.glob("apps/*/scripts/**/*.sh"),
        *REPOSITORY_ROOT.glob("*/*/justfile"),
    ]
    builds_the_image: re.Pattern[str] = re.compile(r"(file:|-f)\s+\S*Dockerfile\.benchmark")
    builders: list[Path] = [
        path for path in candidates if builds_the_image.search(path.read_text(encoding="utf-8"))
    ]

    # The wiring itself, on code lines only: a comment that merely MENTIONS hf_token
    # must not satisfy the check.
    passes_the_secret: re.Pattern[str] = re.compile(
        r"id=hf_token\b|^\s*hf_token=\$\{\{\s*secrets\.HF_TOKEN_BENCHMARKS\s*\}\}", re.M
    )
    missing: list[str] = [
        str(path.relative_to(REPOSITORY_ROOT))
        for path in builders
        if not passes_the_secret.search(_without_comment_lines(path.read_text(encoding="utf-8")))
    ]
    assert missing == []
    # Four workflows plus the kind script today; a lower count means the scan went blind.
    assert len(builders) >= 5


def _without_comment_lines(text: str) -> str:
    """The file's code lines only — whole-line ``#`` comments dropped."""

    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))


# ── strict mode for unconfirmed Cases (OME-1273, spec R11) ───────────────────


def _prepare_with_unconfirmed_cases(monkeypatch: pytest.MonkeyPatch) -> None:
    """Two bundles skipped for unconfirmed Cases, one prepared normally."""

    summaries: dict[str, object] = {
        "inspect-agieval": {
            "cases": 0,
            UNCONFIRMED_CASES_KEY: "agieval: Case Digest aaa does not match bbb",
        },
        "inspect-gsm8k": {"cases": 1319},
        "inspect-mgsm": {"cases": 0, UNCONFIRMED_CASES_KEY: "mgsm: replay timed out after 1800s"},
    }

    def prepare(
        _root: Path,
        on_prepared: Callable[[str, object], None] | None = None,
        **_only: object,
    ) -> dict[str, object]:
        for bundle, summary in summaries.items():
            if on_prepared is not None:
                on_prepared(bundle, summary)
        return summaries

    monkeypatch.setattr(prepare_module, "prepare_builtin_assets", prepare)


def test_strict_mode_fails_after_preparing_everything_and_names_every_changed_bundle(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The PR that changed Cases can't merge, and its log lists all of them at once."""

    _prepare_with_unconfirmed_cases(monkeypatch)
    monkeypatch.setenv(prepare_module.FAIL_BENCHMARK_BUILD_ON_UNCONFIRMED_CASES_ENV, "1")

    assert prepare_module.main(["--root", str(tmp_path)]) == 1

    captured = capsys.readouterr()
    # INVARIANT: every audit record is still printed before the failure.
    assert len(captured.out.splitlines()) == 3
    assert "inspect-agieval: agieval: Case Digest aaa does not match bbb" in captured.err
    assert "inspect-mgsm: mgsm: replay timed out after 1800s" in captured.err


def test_without_strict_mode_unconfirmed_cases_only_skip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deployed images keep every other Benchmark when one Case Source breaks."""

    _prepare_with_unconfirmed_cases(monkeypatch)
    monkeypatch.delenv(prepare_module.FAIL_BENCHMARK_BUILD_ON_UNCONFIRMED_CASES_ENV, raising=False)

    assert prepare_module.main(["--root", str(tmp_path)]) == 0


def test_only_the_pr_image_job_runs_strict() -> None:
    workflows = REPOSITORY_ROOT / ".github" / "workflows"
    if not workflows.is_dir():
        pytest.skip("engine checked out apart from the monorepo; the workflows are absent")

    pr_job = (workflows / "screamingface-engine-tests.yml").read_text(encoding="utf-8")
    assert "SCREAMINGFACE_FAIL_BENCHMARK_BUILD_ON_UNCONFIRMED_CASES=1" in pr_job
    for deployed in ("dev-build-screamingface-engine.yml", "release-screamingface-engine.yml"):
        body = (workflows / deployed).read_text(encoding="utf-8")
        assert "SCREAMINGFACE_FAIL_BENCHMARK_BUILD_ON_UNCONFIRMED_CASES" not in body, deployed


def test_benchmark_image_forwards_strict_mode_into_case_preparation() -> None:
    body = (Path(__file__).parents[2] / "Dockerfile.benchmark").read_text(encoding="utf-8")

    assert "ARG SCREAMINGFACE_FAIL_BENCHMARK_BUILD_ON_UNCONFIRMED_CASES=" in body
    switch = "SCREAMINGFACE_FAIL_BENCHMARK_BUILD_ON_UNCONFIRMED_CASES"
    assert f'{switch}="${switch}"' in body


def test_strict_mode_ignores_a_gated_benchmark_skipped_for_want_of_a_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """WHY: fork and Dependabot PR builds get no Hugging Face secret, so gated Benchmarks
    (xstest) are skipped there on purpose; strict mode must fail only on unconfirmed Cases."""

    summaries: dict[str, object] = {
        "inspect-xstest_safe": {"cases": 0, "skipped": "gated dataset, no Hugging Face token"},
        "inspect-gsm8k": {"cases": 1319},
    }

    def prepare(
        _root: Path,
        on_prepared: Callable[[str, object], None] | None = None,
        **_only: object,
    ) -> dict[str, object]:
        for bundle, summary in summaries.items():
            if on_prepared is not None:
                on_prepared(bundle, summary)
        return summaries

    monkeypatch.setattr(prepare_module, "prepare_builtin_assets", prepare)
    monkeypatch.setenv(prepare_module.FAIL_BENCHMARK_BUILD_ON_UNCONFIRMED_CASES_ENV, "1")

    assert prepare_module.main(["--root", str(tmp_path)]) == 0

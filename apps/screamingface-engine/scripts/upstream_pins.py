"""OME-1410: print the two upstream bump-guard tables, paste-ready.

    just engine upstream-pins                                          # from the repo root
    uv run --isolated --extra inspect python scripts/upstream_pins.py  # from the Engine

Think of it as the meter reading behind two tests: ``test_upstream_comparability.py`` pins
upstream's per-eval comparability version (``inspect_evals/<eval>/eval.yaml``), and
``test_upstream_scorer_sources.py`` pins a hash of each upstream scorer package. After a
deliberate bump of inspect-ai or inspect-evals, run this and paste the two dicts into those
files. It never writes a file. Nothing here imports an eval: modules are located with
``find_spec`` and ``eval.yaml`` is read as plain data, so an upstream API change cannot break
the guard itself.

Exit status: 0 on success; an unreadable ``eval.yaml`` raises and exits non-zero.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterable, Sequence
from importlib.util import find_spec
from pathlib import Path

import yaml

from screamingface_engine_inspect.benchmarks import (
    BENCHMARKS,
    _cases_declaration,
    grading_references,
)
from screamingface_engine_inspect.local_tasks import (
    INSPECT_EVALS_PREFIX,
    INSPECT_PREFIXES,
    source_digest,
)

#: What upstream writes in ``version:``: comparability number, a dash, an interface letter.
VERSION_PATTERN: re.Pattern[str] = re.compile(r"^\d+-[A-Z]$")


def _module_dir(module_name: str) -> Path:
    """The directory of a module, located without running it."""

    try:
        spec = find_spec(module_name)
    except ModuleNotFoundError:
        spec = None
    if spec is None or spec.origin is None:
        raise ValueError(f"module {module_name!r} cannot be located")
    return Path(spec.origin).parent


def eval_name(reference: str) -> str:
    """The inspect_evals eval directory a ``module:attr`` reference lives in."""

    return reference.partition(":")[0].split(".")[1]


def read_version(eval_yaml: Path) -> str:
    """The full ``version`` string of one eval.yaml; raises when the guard cannot read it."""

    try:
        data: object = yaml.safe_load(eval_yaml.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as error:
        raise ValueError(f"cannot read upstream's version: {eval_yaml}: {error}") from error
    version: object = data.get("version") if isinstance(data, dict) else None
    if not isinstance(version, str) or not VERSION_PATTERN.match(version):
        raise ValueError(
            f"cannot read upstream's version: {eval_yaml} has version {version!r}, "
            f"expected a string like '2-A' (^\\d+-[A-Z]$)"
        )
    return version


def eval_yaml_path(eval_dir_name: str) -> Path:
    """Where ``inspect_evals/<eval>/eval.yaml`` is installed."""

    return _module_dir("inspect_evals") / eval_dir_name / "eval.yaml"


def upstream_eval_names() -> dict[str, str]:
    """Benchmark key -> inspect_evals eval dir, for every row whose Task or grading reference
    is an inspect_evals one (its Task first, else its first inspect_evals scorer)."""

    names: dict[str, str] = {}
    for spec in BENCHMARKS:
        task: str = _cases_declaration(spec.key).task
        refs: list[str] = [task, *grading_references(spec)]
        upstream = [ref for ref in refs if ref.startswith(INSPECT_EVALS_PREFIX)]
        if upstream:
            names[spec.key] = eval_name(upstream[0])
    return names


def comparability_table() -> dict[str, str]:
    """Benchmark key -> upstream's full comparability version, for every upstream row."""

    return {key: read_version(eval_yaml_path(name)) for key, name in upstream_eval_names().items()}


def package_dir_key(reference: str) -> str:
    """The package directory a reference names, relative to site-packages."""

    module_name: str = reference.partition(":")[0]
    directory: Path = _module_dir(module_name)
    top: Path = _module_dir(module_name.partition(".")[0])
    # WHY top.parent when the top package is itself the directory: a module in the top
    # package's own directory yields "inspect_ai", the same rule as _package_dir.
    return directory.relative_to(top.parent).as_posix()


def _scorer_dirs() -> dict[str, list[str]]:
    """Package dir (relative to site-packages) -> the Benchmark keys it grades."""

    graded: dict[str, list[str]] = {}
    for spec in BENCHMARKS:
        for reference in grading_references(spec):
            if reference.startswith(INSPECT_PREFIXES):
                keys = graded.setdefault(package_dir_key(reference), [])
                if spec.key not in keys:
                    keys.append(spec.key)
    return graded


def graded_by(directory: str) -> list[str]:
    """The Benchmark keys an upstream scorer directory grades (for failure messages)."""

    return _scorer_dirs().get(directory, [])


def scorer_source_table() -> dict[str, str]:
    """Package dir relative to site-packages -> ``source_digest`` of it."""

    site: Path = _module_dir("inspect_ai").parent
    return {directory: source_digest(site / directory) for directory in sorted(_scorer_dirs())}


def _render(name: str, table: dict[str, str]) -> str:
    lines: Iterable[str] = (f'    "{key}": "{value}",' for key, value in sorted(table.items()))
    return f"{name}: dict[str, str] = {{\n" + "\n".join(lines) + "\n}\n"


def main(argv: Sequence[str]) -> int:
    """Print both tables as Python dict literals."""

    if argv:
        print("usage: upstream_pins.py", file=sys.stderr)
        return 2
    print(_render("_COMPARABILITY", comparability_table()))
    print(_render("_SCORER_SOURCES", scorer_source_table()), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

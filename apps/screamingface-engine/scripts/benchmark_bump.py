"""OME-1610: print what moving a Benchmark's published revision costs, and the lines to edit.

    just engine benchmark-bump <key>                                # from the repo root
    uv run --isolated --extra inspect python scripts/benchmark_bump.py <key>  # from the Engine

Think of it as the form a developer reads before signing: it shows the id the Benchmark
publishes, the fingerprint its inputs compute now, the WARNING (a move hides every leaderboard
result under the old id) and the hand edits for each of the two paths. It never edits a file:
the move happens by hand, in a reviewed PR, with the owner's sign-off. The rule it prints lives
in ``docs/adding-an-imported-benchmark.md`` ("Changing a Benchmark's published revision").

Exit status: 0 when the key is a Benchmark, 2 when it is not.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from typing import NamedTuple

#: The one Benchmark with no catalogue row: its ids live in its own definition module.
MEDXPERT_KEY: str = "medxpert"
_ENGINE: str = "apps/screamingface-engine"
_ROWS: str = f"{_ENGINE}/src/screamingface_engine_inspect/benchmarks.py"
_MEDXPERT: str = f"{_ENGINE}/src/screamingface_engine/benchmarks/medxpert/definition.py"
_PUBLISHED_PINS: str = f"{_ENGINE}/tests/unit/inspect/test_published_revisions.py"
_MEDXPERT_GOLDEN: str = f"{_ENGINE}/tests/unit/test_medxpert_migration_golden.py"
_EARLY_GRADE_FIXTURE: str = f"{_ENGINE}/tests/fixtures/early_grade_compatibility.json"
_FIXTURE_EDIT: str = 'every {old} becomes {new}: medxpert\'s "revision" and each of its routes'
_ROW_PIN_EDIT: str = '"{key}": "{{new}}",  with a comment naming the old id {{old}} and why'
_FINGERPRINT_PINS: str = f"{_ENGINE}/tests/unit/inspect/test_benchmark_fingerprints.py"
_CHANGELOG: str = f"{_ENGINE}/CHANGELOG.md"
_EXIT_UNKNOWN_KEY: int = 2


class _Ids(NamedTuple):
    """A Benchmark's two ids, and the one line that hand-sets the published one.

    WHY a NamedTuple: the test loads this file by path, outside ``sys.modules``, where a
    dataclass cannot resolve its own module.
    """

    published: str
    fingerprint: str
    #: Where the published id is written, and the line as it reads there.
    home: str
    line: str
    #: Where the published id is pinned in tests: (file, the edit with {old} and {new}).
    #: WHY per Benchmark: test_published_revisions.py reads catalogue rows only, so medxpert's
    #: id is pinned by its migration golden and the early-grade fixture instead.
    published_pins: tuple[tuple[str, str], ...]
    #: False for a new row that sets no ``published_revision`` yet: it serves its fingerprint.
    hand_set: bool = True
    #: The Case Digest the row's Cases compute now (its ``cases_spec``), which a
    #: ``regradable_from`` pair names (OME-1909); None for medxpert, which has no such path yet.
    case_digest: str | None = None


def _ids(key: str) -> _Ids:
    """Read a Benchmark's published id and computed fingerprint; KeyError for an unknown key."""

    if key == MEDXPERT_KEY:
        from screamingface_engine.benchmarks.medxpert import definition

        return _Ids(
            definition.REVISION,
            definition.FINGERPRINT,
            _MEDXPERT,
            'REVISION = "{}"',
            (
                (_MEDXPERT_GOLDEN, '_GOLDEN_REVISION = "{new}"'),
                (_EARLY_GRADE_FIXTURE, _FIXTURE_EDIT),
            ),
        )

    from screamingface_engine_inspect import benchmarks

    imported = benchmarks.imported_benchmark(key)
    spec = next(row for row in benchmarks.BENCHMARKS if row.key == key)
    return _Ids(
        str(imported.benchmark.revision),
        imported.fingerprint,
        f"{_ROWS}, the {key} row",
        'published_revision="{}"',
        ((_PUBLISHED_PINS, _ROW_PIN_EDIT.format(key=key)),),
        hand_set=spec.published_revision is not None,
        case_digest=benchmarks._cases_declaration(key).case_digest,  # noqa: SLF001
    )


def _regradable_step(key: str, ids: _Ids) -> str:
    """The step that lets old entries be re-graded onto the new id: the exact line to add.

    FEATURE OME-1909: a re-grade is refused unless the row lists the old id with its Case
    Digest, so a move that forgets this line strands every old entry. medxpert, the hand-built
    Benchmark, has no ``regradable_from`` path yet, so its old entries need a fresh run.
    """

    if ids.case_digest is None:
        return (
            f"{key} is hand-built and has no regradable_from path yet: its old entries cannot "
            "be re-graded and need a fresh run."
        )
    return (
        f"{ids.home}, only if the Cases did not change (assembly refuses a digest the Cases "
        f"no longer compute; a row that already lists pairs keeps them and adds this one):\n"
        f'      regradable_from=(("{ids.published}", "{ids.case_digest}"),),'
    )


def _revision_history_step(ids: _Ids) -> str:
    """The step that lists the old id as a previous revision and notes the new one.

    FEATURE OME-2001: the leaderboard's revision dropdown shows each previous id with a short
    note, and the Engine refuses a Benchmark that lists a previous id with no note on its
    current one, so a move that forgets either line fails to build.
    """

    return (
        f"{ids.home}, a row that already lists previous ids keeps them and adds this one; the "
        f"note says what changed and whether scores still compare, at most 120 characters:\n"
        f'      previous_revisions=("{ids.published}",),\n'
        f'      revision_notes=(("{ids.fingerprint}", "<what changed>"),),'
    )


def _report(key: str, ids: _Ids) -> str:
    """The WARNING and both checklists, with the exact old and new lines filled in."""

    if not ids.hand_set:
        # WHY first: an unset row serves its fingerprint, so the two ids match, but the row is
        # new and needs its id written down, not told that nothing changed.
        return (
            f"{key} sets no published_revision yet, so it serves its fingerprint "
            f"{ids.fingerprint}. Write the id down by hand, in the PR that adds the row:\n"
            f"  1. {ids.home}:\n      {ids.line.format(ids.fingerprint)}\n"
            f'  2. {_PUBLISHED_PINS}:\n      "{key}": "{ids.fingerprint}",\n'
            f'  3. {_FINGERPRINT_PINS}:\n      "{key}": "{ids.fingerprint}",\n'
        )
    if ids.published == ids.fingerprint:
        return (
            f"{key} publishes {ids.published} and computes the same fingerprint: nothing to "
            f"bump. Its exam has not changed since the id was set (the id: {ids.home}).\n"
        )
    old_line: str = ids.line.format(ids.published)
    new_line: str = ids.line.format(ids.fingerprint)
    # The numbered move checklist: the id's home, then each place a test pins it, then the
    # fingerprint, the CHANGELOG and the team; numbered here because medxpert has two pins.
    steps: list[str] = [f"{ids.home}:\n      {old_line}  ->  {new_line}"]
    steps += [
        f"{path}:\n      {edit.format(old=ids.published, new=ids.fingerprint)}"
        for path, edit in ids.published_pins
    ]
    steps += [
        f'{_FINGERPRINT_PINS}:\n      "{key}": "{ids.fingerprint}",',
        _revision_history_step(ids),
        f"{_CHANGELOG}: one line naming {key}, the old and new id, and why it moved.",
        "Tell the team (a post in the team channel) and name who signed off in the PR body.",
        _regradable_step(key, ids),
        "After the deploy, re-grade every old entry that has a pinned cache onto the new id "
        "(OME-1909); an entry with no pinned cache needs a fresh run.",
    ]
    checklist: str = "".join(f"  {number}. {step}\n" for number, step in enumerate(steps, 1))
    return f"""\
WARNING: moving {key}'s published revision hides every leaderboard result under
{ids.published} until it is re-graded onto the new id (OME-1909), and marks every
submission to it outdated.
Move it when the Cases or the grading change, or for a new Benchmark. A refactor, a code
move or a package bump that leaves every grade the same is NOT a reason to move it.
A move needs the owner's sign-off before it merges. This command edits nothing.

{key}
  publishes (hand-set):        {ids.published}
  computes (fingerprint now):  {ids.fingerprint}

Only code moved, every grade the same? Keep the id. Edit only:
  {_FINGERPRINT_PINS}
      "{key}": "{ids.fingerprint}",

Cases or grading changed, and the owner signed off? Edit by hand, in one PR:
{checklist}"""


def main(argv: Sequence[str]) -> int:
    """Print the report for one Benchmark key; refuse an unknown key with exit status 2."""

    if len(argv) != 1:
        print("usage: benchmark_bump.py <benchmark key>", file=sys.stderr)
        return _EXIT_UNKNOWN_KEY
    key: str = argv[0]
    try:
        ids: _Ids = _ids(key)
    except KeyError:
        print(f"{key!r} is not a Benchmark key (a catalogue row or medxpert)", file=sys.stderr)
        return _EXIT_UNKNOWN_KEY
    print(_report(key, ids), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

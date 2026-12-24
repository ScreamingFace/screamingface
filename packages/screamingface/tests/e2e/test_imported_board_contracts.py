"""Contract tests for the imported Benchmarks' score locks (OME-1243).

These run in the DEFAULT test lane: no docker, no keys, no recordings. They pin the
preparation that the paid recording stands on, so a typo found only after the owner
has paid for the run is not possible:

- both imported Benchmarks are under the replay guard and resolve one bundle in BOTH
  bundle maps (the lane's and the bless tool's),
- a guarded Benchmark with no fixtures skips loudly and never passes,
- the committed candidate file rebuilds the recorded Candidate (one model),
- CI prepares each bundle only when its golden is committed.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import test_boards
from fixtures import slice_snapshot

# FEATURE: score locks for imported Benchmarks, one per grading kind (OME-1243).
IMPORTED_SCORE_LOCKS = ("inspect-paws", "inspect-commonsense_qa")

_E2E_DIR = Path(__file__).resolve().parent
_CANDIDATE_FILE = _E2E_DIR / "fixtures" / "candidates" / "ministral-3b.model.json"
_WORKFLOW = _E2E_DIR.parents[3] / ".github" / "workflows" / "screamingface-e2e-replay.yml"
_GOLDENS = "packages/screamingface/tests/e2e/fixtures/goldens"


@pytest.mark.parametrize("board", IMPORTED_SCORE_LOCKS)
def test_imported_benchmark_is_under_the_replay_guard(board: str) -> None:
    assert board in test_boards.BOARDS


@pytest.mark.parametrize("board", IMPORTED_SCORE_LOCKS)
def test_imported_benchmark_reads_its_own_bundle_in_both_maps(board: str) -> None:
    # An imported Benchmark's bundle has the Benchmark's own id (the Engine's preparer
    # writes `<root>/inspect-<key>`), so the lane and the bless tool must agree on it.
    assert test_boards._ASSET_BUNDLE[board] == board
    assert slice_snapshot._ASSET_BUNDLE[board] == board


def test_every_guarded_benchmark_has_one_bundle_in_both_maps() -> None:
    # INVARIANT: the two maps are mirrors over BOARDS. A Benchmark in one map only
    # replays in the lane and then fails in the bless tool with a KeyError, or the reverse.
    for board in test_boards.BOARDS:
        assert test_boards._ASSET_BUNDLE[board] == slice_snapshot._ASSET_BUNDLE[board]


@pytest.mark.parametrize("board", IMPORTED_SCORE_LOCKS)
def test_imported_benchmark_without_fixtures_skips_loudly(
    board: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Empty fixture folders stand for "the owner has not recorded yet". The honest state
    # is a skip that names the gap, never a pass.
    monkeypatch.setattr(test_boards, "SNAPSHOTS_DIR", tmp_path)
    monkeypatch.setattr(test_boards, "GOLDENS_DIR", tmp_path)
    with pytest.raises(pytest.skip.Exception) as skipped:
        test_boards._require_board_fixtures(board)
    reason = str(skipped.value)
    assert f"board '{board}' has no recorded fixtures yet" in reason
    assert f"{board}.snapshot.gz" in reason
    assert f"{board}.golden.json" in reason


def test_candidate_file_rebuilds_the_recorded_single_model() -> None:
    import screamingface as sf

    spec = json.loads(_CANDIDATE_FILE.read_text(encoding="utf-8"))
    candidate, fields = slice_snapshot.fresh_candidate(spec)
    assert isinstance(candidate, sf.Model)
    assert fields == {"kind": "model", "model": "openrouter/mistralai/ministral-3b-2512"}


def _workflow_step(name: str) -> str:
    """The text of one named step of the replay workflow (to the next step)."""
    text = _WORKFLOW.read_text(encoding="utf-8")
    start = text.index(f"- name: {name}\n")
    end = text.find("\n      - name: ", start + 1)
    return text[start:] if end == -1 else text[start:end]


def test_ci_prepares_each_imported_bundle_only_when_its_golden_is_committed() -> None:
    step = _workflow_step("Prepare the imported score-lock assets")
    for board in IMPORTED_SCORE_LOCKS:
        # WHY both: the step-level `if` skips the step while neither golden exists (no
        # download in CI before the recording), and the per-bundle test keeps a lone
        # golden from downloading the other Benchmark's dataset.
        assert f"'{_GOLDENS}/{board}.golden.json'" in step
        assert board in step.split("run: |", 1)[1]
    assert "!= ''" in step.split("run: |", 1)[0]
    assert '[ -f "$golden" ]' in step


def test_ci_asset_cache_key_moves_when_an_imported_golden_lands() -> None:
    # Else the first run after the recording restores a cache without the new bundle
    # and never saves the prepared one.
    cache = _workflow_step("Cache benchmark assets")
    for board in IMPORTED_SCORE_LOCKS:
        assert f"'{_GOLDENS}/{board}.golden.json'" in cache

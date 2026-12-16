# pyright: reportMissingImports=false
# WHY file-level: the local Task imports inspect_ai, absent in the extra-less typecheck install.
"""BRIGHT reranking as a LOCAL inspect Task: the paper's question, read and scored our way.

FEATURE: BRIGHT reranking Benchmark (`docs/spec/2026-11-20-bright-rerank-task.md`).
STORY: as a researcher comparing rerankers, I ask each model the question BRIGHT's own
`rerank.py` asks, and the number I get per subject is nDCG@10 on the order it returned.

What these tests pin, and why:

- the prompt: a fixture prompt equals what `rerank.py`'s own lines printed (sha256 below);
  the prompt is Benchmark identity;
- the row mapping: gold ids are the target, the number → document id map is private metadata;
- the scorer: a good order earns its nDCG@10, and a reply with no ranking scores 0 and says
  so (spec D5), never the retriever's order;
- the headline: the mean of subject means, not the mean of Cases (spec D8);
- the loader: a candidates file whose sha256 moved is refused.

Runs only with the `inspect` extra installed.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("inspect_ai")

from inspect_ai.dataset import Sample  # noqa: E402
from inspect_ai.model import ChatMessageUser, ModelOutput  # noqa: E402
from inspect_ai.scorer import SampleScore, Score, Target  # noqa: E402
from inspect_ai.solver import TaskState  # noqa: E402

from screamingface_engine_inspect.local_tasks.bright_rerank import bright_rerank  # noqa: E402
from screamingface_engine_inspect.local_tasks.bright_rerank.bright_rerank import (  # noqa: E402
    CANDIDATES_SHOWN,
    RANKED_IDS_ASKED,
    SYSTEM_MESSAGE,
    bright_ndcg10,
    bright_task_mean,
    build_prompt,
    load_candidates,
    samples_from,
)

#: sha256 of the prompt that lines 141-156 of `rerank.py` (`OpenAIModel.rerank`) at
#: xlang-ai/BRIGHT@d99e8391d967d4c2b3a74732530d2309e2fc92b6 build for `_QUERY`, `_PASSAGES`
#: and `topk=10`, from executing those lines themselves on 2026-11-20.
_AUTHORS_FIXTURE_PROMPT_SHA256 = "fc66a4cba8ab61fb6b54bb901c3352bcbeac6b709fb1129053dfef511f5e6b17"

_QUERY = "Why is the sky blue?\nAsked {again}."
_PASSAGES = [
    ("d-7", "First passage.\n\nSecond paragraph\nof it."),
    ("d-2", "Passage {two} with braces."),
    ("d-9", "Third\n\n\npassage."),
]


def _row(task: str = "biology", query_id: str = "0", gold: tuple[str, ...] = ("d-2",)) -> dict:
    return {
        "task": task,
        "id": query_id,
        "query": _QUERY,
        "gold_ids": list(gold),
        "candidates": [{"doc_id": doc_id, "content": text} for doc_id, text in _PASSAGES],
    }


def _jsonl(*rows: dict[str, Any]) -> bytes:
    return "".join(json.dumps(row) + "\n" for row in rows).encode("utf-8")


# ── the prompt: rerank.py's question, byte for byte ─────────────────────────────────────────
def test_a_fixture_prompt_equals_what_rerank_py_builds() -> None:
    """Newlines inside a passage collapse to one space, a newline in the query becomes two
    spaces, and braces in either reach the model as written."""

    prompt: str = build_prompt(_QUERY, [text for _, text in _PASSAGES])

    assert hashlib.sha256(prompt.encode("utf-8")).hexdigest() == _AUTHORS_FIXTURE_PROMPT_SHA256
    assert prompt.startswith(
        "The following passages are related to query: Why is the sky blue?  Asked {again}.\n\n"
        "[1]. First passage. Second paragraph of it.\n\n[2]. Passage {two} with braces.\n\n"
    )


def test_the_prompt_asks_for_ten_ids_and_the_system_line_is_the_papers() -> None:
    # INVARIANT: the Case is scored on its first ten places, so ten ids are what is asked.
    assert RANKED_IDS_ASKED == 10
    assert "output a list of 10 ids" in build_prompt("q", ["p"])
    assert SYSTEM_MESSAGE == "You are a helpful assistant"


# ── rows → Samples ──────────────────────────────────────────────────────────────────────────
def test_a_row_becomes_one_sample_with_gold_as_target_and_the_id_map_private() -> None:
    (sample,) = samples_from(_jsonl(_row(gold=("d-2", "d-404"))), shown=3)

    assert sample.id == "biology-0"
    assert sample.input == build_prompt(_QUERY, [text for _, text in _PASSAGES])
    assert sample.target == ["d-2", "d-404"]
    assert sample.metadata == {"task": "biology", "doc_ids": ["d-7", "d-2", "d-9"]}
    # The document ids are Grading Material: the Candidate sees only the numbers.
    assert "d-7" not in sample.input


def test_rows_keep_file_order_across_subjects() -> None:
    samples = samples_from(
        _jsonl(_row("biology", "0"), _row("biology", "1"), _row("pony", "0")), shown=3
    )

    assert [sample.id for sample in samples] == ["biology-0", "biology-1", "pony-0"]


@pytest.mark.parametrize(
    ("damage", "message"),
    [
        ({"gold_ids": []}, "no gold ids"),
        ({"candidates": []}, "no candidates"),
        (
            {"candidates": [{"doc_id": "d-1", "content": "a"}, {"doc_id": "d-1", "content": "b"}]},
            "repeats a candidate",
        ),
    ],
)
def test_a_damaged_row_is_refused_by_name(damage: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=f"biology-0.*{message}"):
        samples_from(_jsonl({**_row(), **damage}), shown=1)


def test_a_repeated_question_is_refused() -> None:
    with pytest.raises(ValueError, match="biology-0 appears twice"):
        samples_from(_jsonl(_row(), _row()), shown=3)


# ── how many candidates the Candidate sees ──────────────────────────────────────────────────
def test_all_hundred_published_candidates_are_shown() -> None:
    # WHY pinned: this number is in every prompt, so changing it is a new Benchmark whose
    # scores do not sit beside the old ones. 100 is the paper's larger setting (spec D4).
    assert CANDIDATES_SHOWN == 100


def test_only_the_first_shown_candidates_reach_the_prompt_and_the_id_map() -> None:
    """The file lists candidates best first, so the first two are BM25's top two."""

    (sample,) = samples_from(_jsonl(_row(gold=("d-9",))), shown=2)

    assert sample.metadata == {"task": "biology", "doc_ids": ["d-7", "d-2"]}
    assert sample.input == build_prompt(_QUERY, [text for _, text in _PASSAGES[:2]])
    assert "[3]." not in sample.input
    # The gold id BM25 ranked third is cut off, and still counts against the best score.
    assert sample.target == ["d-9"]


def test_a_row_with_fewer_candidates_than_shown_is_refused() -> None:
    # INVARIANT: every Case shows the same number of passages; a short row is a file built
    # with a smaller K, never a Case that quietly gets an easier prompt.
    with pytest.raises(ValueError, match="biology-0 has 3 candidates, fewer than the 4 shown"):
        samples_from(_jsonl(_row()), shown=4)


# ── the scorer ──────────────────────────────────────────────────────────────────────────────
async def _mark(reply: str, gold: list[str], metadata: dict[str, Any] | None) -> Score:
    """inspect's own (state, target) → Score call, as the scorer adapter makes it."""

    state = TaskState(
        model="screamingface/candidate",  # type: ignore[arg-type]  # ModelName is a str alias at runtime
        sample_id="biology-0",
        epoch=1,
        input="q",
        messages=[ChatMessageUser(content="q")],
        output=ModelOutput.from_content(model="screamingface/candidate", content=reply),
        metadata=metadata,
    )
    score: Score | None = await bright_ndcg10()(state, Target(gold))
    assert score is not None, "bright_ndcg10 always returns a Score"
    return score


_METADATA: dict[str, Any] = {"task": "biology", "doc_ids": ["d-7", "d-2", "d-9"]}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("reply", "value"),
    [
        # Passage 2 is the gold one. First place earns everything.
        ("Reasoning...\n```json\n[2, 1, 3]\n```", 1.0),
        # Second place earns 1/log2(3).
        ("```json\n[1, 2, 3]\n```", 0.6309297535714575),
        # Listed, but the gold passage was left out: unranked, as in rerank.py.
        ("```json\n[3, 1]\n```", 0.0),
    ],
)
async def test_the_case_score_is_ndcg_at_10_of_the_returned_order(reply: str, value: float) -> None:
    score: Score = await _mark(reply, ["d-2"], _METADATA)

    assert score.value == pytest.approx(value, abs=1e-12)
    assert score.explanation is None
    assert score.metadata is not None and score.metadata["parsed"] is True


@pytest.mark.asyncio
async def test_a_gold_document_bm25_missed_caps_the_score() -> None:
    # "d-404" is gold but not among the candidates: the best order still scores below 1.
    score: Score = await _mark("```json\n[2]\n```", ["d-2", "d-404"], _METADATA)

    assert score.value == pytest.approx(0.6131471927654584, abs=1e-12)


@pytest.mark.asyncio
async def test_a_reply_with_no_ranking_scores_zero_and_says_so() -> None:
    """Spec D5: rerank.py would keep BM25's order here (which puts the gold passage second and
    would earn 0.63); we credit nothing the Candidate did not write."""

    score: Score = await _mark("I think passage 2 is best.", ["d-2"], _METADATA)

    assert score.value == 0.0
    assert score.explanation == "no ranking found"
    assert score.metadata == {"task": "biology", "parsed": False, "listed": 0}


@pytest.mark.asyncio
async def test_the_score_records_the_numbers_read_and_the_subject() -> None:
    score: Score = await _mark("```json\n[2, 9, 2, 3]\n```", ["d-2"], _METADATA)

    assert score.answer == "[2, 3]"
    assert score.metadata == {"task": "biology", "parsed": True, "listed": 2}


@pytest.mark.asyncio
async def test_a_case_without_its_id_map_is_refused() -> None:
    # INVARIANT: a missing map is a broken Case, never "ranked nothing".
    with pytest.raises(ValueError, match="doc_ids"):
        await _mark("```json\n[1]\n```", ["d-2"], {"task": "biology"})


@pytest.mark.asyncio
async def test_a_case_without_its_subject_is_refused() -> None:
    # INVARIANT: the headline groups by subject, so a Case without one is a broken Case.
    with pytest.raises(ValueError, match="task"):
        await _mark("```json\n[1]\n```", ["d-2"], {"doc_ids": ["d-7", "d-2"]})


# ── the headline: mean of subject means ─────────────────────────────────────────────────────
def _headline(scores: list[SampleScore]) -> float:
    # WHY Any: inspect types a Metric as taking list[Score] or list[SampleScore] by protocol
    # union; the checker cannot tell which this one is.
    compute: Any = bright_task_mean()
    return float(compute(scores)["subject_mean"])


def _run_metrics(scores: list[SampleScore]) -> dict[str, float | int]:
    compute: Any = bright_task_mean()
    return dict(compute(scores))


def _scored(sample_id: str, value: float, task: str | None) -> SampleScore:
    return SampleScore(
        score=Score(value=value),
        sample_id=sample_id,
        sample_metadata=None if task is None else {"task": task},
    )


def test_the_headline_is_the_mean_of_subject_means() -> None:
    """Worked example: biology has three Cases (1, 0, 0 → 1/3), pony has one (1 → 1). The
    paper's average is (1/3 + 1) / 2 = 0.667; a mean over Cases would say 2/4 = 0.5."""

    scores = [
        _scored("biology-0", 1.0, "biology"),
        _scored("biology-1", 0.0, "biology"),
        _scored("biology-2", 0.0, "biology"),
        _scored("pony-0", 1.0, "pony"),
    ]

    assert _headline(scores) == pytest.approx(2 / 3)


def test_the_headline_says_how_many_subjects_and_cases_it_covers() -> None:
    """WHY (PR #2177 second review): the mean of subject means changes its make-up when Cases
    or a whole subject drop out, and the number alone does not show it. A Run over the first
    100 Cases is one subject (biology), not twelve."""

    scores = [
        _scored("biology-0", 1.0, "biology"),
        _scored("biology-1", 0.0, "biology"),
        _scored("pony-0", 1.0, "pony"),
    ]

    assert _run_metrics(scores) == {"subject_mean": pytest.approx(0.75), "subjects": 2, "cases": 3}


def test_a_case_without_its_subject_stops_the_headline() -> None:
    # INVARIANT: a Case with no subject is a broken Case, never its own subject. Counting each
    # as its own group turned the headline into the plain mean over Cases with nothing failing
    # (PR #2177 review, requester's decision 2026-12-07, for the owner to confirm). Until then
    # this test asserted that plain mean, as
    # test_cases_without_metadata_score_as_the_plain_mean.
    scores = [_scored("1", 1.0, "biology"), _scored("2", 0.0, None)]

    with pytest.raises(ValueError, match="Case 2 .*'task'"):
        _headline(scores)


# ── the loader ──────────────────────────────────────────────────────────────────────────────
def _serve(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, data: bytes) -> list[dict[str, Any]]:
    import huggingface_hub

    calls: list[dict[str, Any]] = []
    path: Path = tmp_path / "candidates.jsonl"
    path.write_bytes(data)

    def fake_download(**kwargs: Any) -> str:
        calls.append(kwargs)
        return str(path)

    monkeypatch.setattr(huggingface_hub, "hf_hub_download", fake_download)
    monkeypatch.setattr(bright_rerank, "CANDIDATES_REPO", "owner/bright-bm25-candidates")
    monkeypatch.setattr(bright_rerank, "CANDIDATES_REVISION", "a" * 40)
    monkeypatch.setattr(bright_rerank, "CANDIDATES_SHOWN", 3)
    return calls


def test_the_loader_fetches_the_pinned_file_and_checks_its_hash(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    data: bytes = _jsonl(_row())
    calls = _serve(monkeypatch, tmp_path, data)
    monkeypatch.setattr(bright_rerank, "CANDIDATES_SHA256", hashlib.sha256(data).hexdigest())

    dataset = load_candidates()

    assert [sample.id for sample in dataset] == ["biology-0"]
    assert calls == [
        {
            "repo_id": "owner/bright-bm25-candidates",
            "filename": "candidates.jsonl",
            "revision": "a" * 40,
            "repo_type": "dataset",
        }
    ]


def test_a_candidates_file_whose_hash_moved_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _serve(monkeypatch, tmp_path, _jsonl(_row()))
    monkeypatch.setattr(bright_rerank, "CANDIDATES_SHA256", "0" * 64)

    with pytest.raises(ValueError, match="candidates.jsonl has sha256 .* expected 0000"):
        load_candidates()


def test_a_wrong_hash_is_refused_before_any_row_is_read(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # INVARIANT: the hash check comes first, so a file that is not the pinned one is named
    # as such, not reported as one damaged row.
    _serve(monkeypatch, tmp_path, b"this is not json\n")
    monkeypatch.setattr(bright_rerank, "CANDIDATES_SHA256", "0" * 64)

    with pytest.raises(ValueError, match="candidates.jsonl has sha256 .* expected 0000"):
        load_candidates()


def test_the_loader_never_holds_the_whole_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # INVARIANT: the 246 MB file is hashed in chunks and parsed a line at a time; the loader
    # says why.
    data: bytes = _jsonl(_row(query_id="0"), _row(query_id="1"))
    _serve(monkeypatch, tmp_path, data)
    monkeypatch.setattr(bright_rerank, "CANDIDATES_SHA256", hashlib.sha256(data).hexdigest())

    def refuse(self: Path) -> bytes:
        raise AssertionError(f"{self.name} was read whole")

    monkeypatch.setattr(Path, "read_bytes", refuse)
    monkeypatch.setattr(Path, "read_text", refuse)

    handed: list[object] = []
    build = bright_rerank.samples_from

    def watch(candidates: bytes | Iterable[bytes], *, shown: int) -> list[Sample]:
        handed.append(candidates)
        return build(candidates, shown=shown)

    monkeypatch.setattr(bright_rerank, "samples_from", watch)

    assert [sample.id for sample in load_candidates()] == ["biology-0", "biology-1"]
    # A file opened and `.read()` whole would arrive here as bytes.
    assert handed and not isinstance(handed[0], bytes | str)


def test_rows_are_split_on_newlines_only() -> None:
    # A passage may hold U+2028 or a form feed unescaped; JSON allows both inside a string,
    # and neither ends a JSONL row.
    row = _row()
    row["query"] = "line separator and form\x0cfeed"
    line: bytes = json.dumps(row, ensure_ascii=False).encode("utf-8") + b"\n"

    (sample,) = samples_from(line, shown=3)

    assert "line separator and form\x0cfeed" in str(sample.input)


def test_samples_can_be_built_from_lines_read_one_at_a_time() -> None:
    lines = iter(_jsonl(_row(query_id="0"), _row(query_id="1")).splitlines(keepends=True))

    assert [sample.id for sample in samples_from(lines, shown=3)] == ["biology-0", "biology-1"]

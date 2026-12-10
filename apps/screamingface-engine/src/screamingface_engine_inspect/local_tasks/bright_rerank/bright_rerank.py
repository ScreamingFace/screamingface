# pyright: reportMissingImports=false
# WHY file-level: this module imports the `inspect` extra's packages (inspect_ai,
# huggingface_hub), absent in the default (extra-less) install the typecheck gate runs against;
# it is loaded only behind `inspect_available()`, like every other module in this package.
"""BRIGHT reranking as a LOCAL inspect Task: fixed BM25 candidates, scored by nDCG@10.

FEATURE: BRIGHT reranking Benchmark (`docs/spec/2026-11-20-bright-rerank-task.md`).
STORY: as a researcher, I compare chat models and Fusions as rerankers on BRIGHT's questions
and read one number per run that sits beside the paper's reranking table.

Think of a librarian's shortlist: a keyword search (BM25) has already pulled the candidate
documents for each question, and the Candidate's only job is to put the shortlist in the right
order. We never run the search here; it ran once, offline, and its shortlists are one pinned
file.

Execution order, as the importer and the Engine see it:

    1. `bright_rerank()` → `load_candidates()`: fetch the pinned candidates file, refuse a
       wrong sha256, and turn each row into a Sample whose `input` is `rerank.py`'s prompt
       (the question, then the passages numbered `[1]`, `[2]`, ...), whose `target` is the
       question's gold document ids, and whose metadata maps passage numbers to document ids.
    2. the Candidate answers once per Case, after the paper's one-line system message.
    3. at grading, `bright_ndcg10` reads the last fenced json block in the reply, maps its
       numbers to document ids and scores the order by nDCG@10. A reply whose last block is
       not a list scores 0.
    4. the Headline Score is `bright_task_mean`: the mean over subjects of each subject's mean.

INVARIANT: `PROMPT_TEMPLATE`, `PASSAGE_TEMPLATE` and `SYSTEM_MESSAGE` are Benchmark identity
(inside the Case Digest); an edit to any of them is a new Benchmark.
`tests/unit/inspect/test_local_task_bright_rerank.py` pins the bytes against `rerank.py`'s own
output.

References:
    - Paper: https://arxiv.org/abs/2407.12883 (Su et al., 2024)
    - Prompt and parser: `rerank.py` (`OpenAIModel.rerank`) at
      https://github.com/xlang-ai/BRIGHT, commit d99e8391 (CC-BY-4.0)
    - Questions, corpora and gold ids: https://huggingface.co/datasets/xlangai/BRIGHT
"""

from __future__ import annotations

import hashlib
import io
import json
import re
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from inspect_ai import Task, task
from inspect_ai.dataset import MemoryDataset, Sample
from inspect_ai.scorer import (
    Metric,
    SampleScore,
    Score,
    Scorer,
    Target,
    mean,
    metric,
    scorer,
    stderr,
)
from inspect_ai.solver import TaskState, generate, system_message

from screamingface_engine_inspect.local_tasks.bright_rerank.scoring import (
    ndcg_at_10,
    parse_ranking,
)

# ── pins ────────────────────────────────────────────────────────────────────────────────────
# AIDEV-NOTE: the builder that writes this file lives beside the dataset, in its `build/`
# folder (spec D2), not here: every `.py` in this package is hashed into the Benchmark Revision.
CANDIDATES_REPO = "shubham3121/bright-bm25-top100"
CANDIDATES_REVISION = "9c43d743859d706f448e87fed9ca6550eeb86da7"
CANDIDATES_FILE = "candidates.jsonl"
CANDIDATES_SHA256 = "96680ec95fd27c7586ce84239a97e2e20d1a1ac3d279f1b9107789fdd00878ea"
#: How much of the file one hashing read takes.
_HASH_CHUNK_BYTES = 1 << 20

# ── how many candidates the Candidate sees ──────────────────────────────────────────────────
#: The file holds BM25's top 100 per question, best first; the prompt shows the first this
#: many. WHY all 100: it is one of the paper's two settings (it reranks 10 and 100), so scores
#: sit beside its top-100 row. The cost is long prompts: about 145,000 characters at the
#: median and 778,000 at the largest, which a small-context model cannot take for a few Cases.
# AIDEV-NOTE: this number is inside every prompt, so it is Benchmark identity: changing it
# changes the Case Digest and needs a re-import, but no rebuild of the file (up to 100).
CANDIDATES_SHOWN = 100

# ── the Candidate's prompt: rerank.py's, byte for byte ──────────────────────────────────────
SYSTEM_MESSAGE = "You are a helpful assistant"
#: How many ids the prompt asks for (`topk` in rerank.py). Ten, because ten places are scored.
RANKED_IDS_ASKED = 10
PASSAGE_TEMPLATE = "[{number}]. {text}\n\n"
PROMPT_TEMPLATE = (
    "The following passages are related to query: {query}\n\n"
    "{passages}"
    "First identify the essential problem in the query.\n"
    "Think step by step to reason about why each document is relevant or irrelevant.\n"
    "Rank these passages based on their relevance to the query.\n"
    "Please output the ranking result of passages as a list, where the first element is the id "
    "of the most relevant passage, the second element is the id of the second most element, "
    "etc.\n"
    "Please strictly follow the format to output a list of {topk} ids corresponding to the most "
    "relevant {topk} passages, sorted from the most to least relevant passage. First think step "
    "by step and write the reasoning process, then output the ranking results as a list of ids "
    "in a json format."
)
_NEWLINES = re.compile(r"\n+")


def build_prompt(query: str, passages: Sequence[str]) -> str:
    """The question and its numbered passages, exactly as `OpenAIModel.rerank` writes them.

    Each run of newlines inside a passage becomes one space; each newline in the query becomes
    two spaces (rerank.py's own asymmetry, kept).
    """

    rendered: str = "".join(
        PASSAGE_TEMPLATE.format(number=number, text=_NEWLINES.sub(" ", text))
        for number, text in enumerate(passages, start=1)
    )
    return PROMPT_TEMPLATE.format(
        query=query.replace("\n", "  "), passages=rendered, topk=RANKED_IDS_ASKED
    )


# ── dataset loader ──────────────────────────────────────────────────────────────────────────
def load_candidates() -> MemoryDataset:
    """Download the pinned candidates file, refuse a wrong sha256, one Sample per question."""

    from huggingface_hub import hf_hub_download  # recorded by the importer's Case Source recorder

    path: str = hf_hub_download(
        repo_id=CANDIDATES_REPO,
        filename=CANDIDATES_FILE,
        revision=CANDIDATES_REVISION,
        repo_type="dataset",
    )
    actual: str = _sha256_of(Path(path))
    if actual != CANDIDATES_SHA256:
        raise ValueError(
            f"{CANDIDATES_REPO}/{CANDIDATES_FILE} has sha256 {actual}, expected {CANDIDATES_SHA256}"
        )
    # WHY read twice (hash, then rows) and never whole: the file is 246 MB, and holding it as
    # bytes, as text and as a list of lines at once cost about 3 GB, which got Case
    # Preparation killed on a 3 GB machine. Hashing first keeps the refusal ahead of parsing.
    with Path(path).open("rb") as lines:
        samples: list[Sample] = samples_from(lines, shown=CANDIDATES_SHOWN)
    return MemoryDataset(samples=samples, name="bright_rerank")


def _sha256_of(path: Path) -> str:
    """The file's sha256, read a megabyte at a time."""

    digest = hashlib.sha256()
    with path.open("rb") as file:
        while chunk := file.read(_HASH_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def samples_from(candidates: bytes | Iterable[bytes], *, shown: int) -> list[Sample]:
    """One Sample per JSONL row, in file order (subjects in the builder's fixed order).

    Args:
        candidates: the candidates file, as its bytes or as its lines read one at a time
            (an open binary file).
        shown: how many of each row's candidates, best first, the prompt shows.

    INVARIANT: a row with no gold ids, fewer candidates than `shown`, a repeated candidate or
    a repeated question id is refused by name; a damaged row never becomes a Case that scores.
    INVARIANT: only a newline ends a row. A passage may hold U+2028 or a form feed unescaped.
    """

    lines: Iterable[bytes] = io.BytesIO(candidates) if isinstance(candidates, bytes) else candidates
    samples: list[Sample] = []
    seen: set[str] = set()
    for line in lines:
        if not line.strip():
            continue
        sample: Sample = record_to_sample(json.loads(line), shown=shown)
        if sample.id in seen:
            raise ValueError(f"{sample.id} appears twice in the candidates file")
        seen.add(str(sample.id))
        samples.append(sample)
    return samples


def record_to_sample(row: dict[str, Any], *, shown: int) -> Sample:
    """One question → the Candidate's prompt, its gold ids, and the private number → id map.

    Only the first `shown` candidates are used. The gold ids are kept whole, so a gold
    document cut off here still counts in the best possible score.
    """

    sample_id: str = f"{row['task']}-{row['id']}"
    gold_ids: list[str] = [str(doc_id) for doc_id in row["gold_ids"]]
    doc_ids: list[str] = [str(candidate["doc_id"]) for candidate in row["candidates"]]
    if not gold_ids:
        raise ValueError(f"{sample_id} has no gold ids")
    if not doc_ids:
        raise ValueError(f"{sample_id} has no candidates")
    if len(set(doc_ids)) != len(doc_ids):
        raise ValueError(f"{sample_id} repeats a candidate")
    if len(doc_ids) < shown:
        raise ValueError(f"{sample_id} has {len(doc_ids)} candidates, fewer than the {shown} shown")
    passages: list[str] = [candidate["content"] for candidate in row["candidates"][:shown]]
    return Sample(
        id=sample_id,
        input=build_prompt(row["query"], passages),
        target=gold_ids,
        metadata={"task": row["task"], "doc_ids": doc_ids[:shown]},
    )


# ── scorer and whole-run metric ─────────────────────────────────────────────────────────────
@scorer(metrics=[mean(), stderr()])
def bright_ndcg10() -> Scorer:
    """nDCG@10 of the order the reply gave, against the question's gold document ids.

    Passages the reply does not list are unranked, as in rerank.py. A reply with no fenced
    JSON list scores 0.0 with the explanation "no ranking found".

    Raises:
        ValueError: the Sample carries no `doc_ids` map (a broken Case, never "ranked nothing"),
            or no `task` (its subject, which the headline groups by).
    """

    async def score(state: TaskState, target: Target) -> Score:
        if state.metadata is None or "doc_ids" not in state.metadata:
            raise ValueError("Sample is missing 'doc_ids' in its metadata")
        # WHY refused here too, and not only in the headline: a row that stops keeping Sample
        # metadata would otherwise fail only at the end of the Run, after every Case was paid for.
        if "task" not in state.metadata:
            raise ValueError("Sample is missing 'task' in its metadata")
        doc_ids: list[str] = list(state.metadata["doc_ids"])
        subject: object = state.metadata["task"]
        numbers: list[int] | None = parse_ranking(state.output.completion, candidates=len(doc_ids))
        # WHY 0, not rerank.py's fallback to BM25's order (spec D5, a Named Deviation): that
        # fallback credits the Candidate with an order it did not write.
        if numbers is None:
            return Score(
                value=0.0,
                answer="",
                explanation="no ranking found",
                metadata={"task": subject, "parsed": False, "listed": 0},
            )
        ranked: list[str] = [doc_ids[number - 1] for number in numbers]
        return Score(
            value=ndcg_at_10(ranked, list(target.target)),
            answer=json.dumps(numbers),
            metadata={"task": subject, "parsed": True, "listed": len(numbers)},
        )

    return score


@metric
def bright_task_mean() -> Metric:
    """The paper's headline: the mean over SUBJECTS of each subject's mean nDCG@10.

    Returns `{"subject_mean", "subjects", "cases"}`; the row names `subject_mean` its
    `whole_run_headline` and the Engine publishes the two counts beside it as run metrics.

    WHY the counts (PR #2177 second review): the headline's make-up changes when Cases or a
    whole subject drop out, and the number alone does not show it. The first 100 Cases are all
    biology, so that Run's headline is one subject's mean; a full Run says 12 and 1,384.

    Worked example: biology scores 1 and 0 (mean 0.5), pony scores 1 (mean 1). The result is
    `{"subject_mean": 0.75, "subjects": 2, "cases": 3}`.

    Raises:
        ValueError: a Case carries no `task`, so it belongs to no subject.
    """

    def compute(scores: list[SampleScore]) -> dict[str, float | int]:
        totals: dict[str, float] = {}
        counts: dict[str, int] = {}
        for sample in scores:
            metadata: dict[str, Any] = sample.sample_metadata or {}
            # INVARIANT: no fallback subject. A Case counted as its own subject would turn
            # this into the plain mean over Cases with nothing failing, which is what
            # dropping `keep_sample_metadata` from the row would do.
            if "task" not in metadata:
                raise ValueError(f"Case {sample.sample_id} is missing 'task' in its metadata")
            subject: str = str(metadata["task"])
            totals[subject] = totals.get(subject, 0.0) + sample.score.as_float()
            counts[subject] = counts.get(subject, 0) + 1
        # AIDEV-NOTE: a failed Case never reaches here, so it leaves its subject's mean
        # instead of counting 0; the row declares coverage for that reason.
        return {
            "subject_mean": sum(totals[s] / counts[s] for s in totals) / len(totals),
            "subjects": len(totals),
            "cases": len(scores),
        }

    return compute


# ── the Task ────────────────────────────────────────────────────────────────────────────────
@task
def bright_rerank() -> Task:
    """BRIGHT reranking: 1,384 questions over 12 subjects, BM25 candidates to reorder."""

    return Task(
        dataset=load_candidates(),
        solver=[system_message(SYSTEM_MESSAGE), generate()],
        scorer=bright_ndcg10(),
        metrics=[bright_task_mean()],
    )

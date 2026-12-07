# pyright: reportMissingImports=false
# WHY file-level: this module imports the `inspect` extra's packages (inspect_ai, datasets,
# huggingface_hub), absent in the default (extra-less) install the typecheck gate runs against;
# it is loaded only behind `inspect_available()`, like every other module in this package.
"""GDP.pdf, 100 expert questions each about one attached PDF, as a LOCAL Task (OME-1875).

Each Case hands the Candidate one user message: an expert's question, then the PDF it is about
(about 46 pages on average). A judge then checks the reply against each of the task's criteria
on its own, 1,275 criteria over the 100 tasks, and the reply passes only if every criterion
passes. The protocol is Surge AI's inspect task, surge-ai/gdp-pdf at ``7a72a514``: its scorer
and judge prompt are copied whole in ``vendor/scorer.py``, its Sample builder function by
function in ``vendor/dataset.py``; this module holds only what had to change.

Execution order, as the importer and the Engine see it:

    1. ``gdp_pdf()`` → :func:`load_samples` → :func:`load_rows`: the ``test`` split of the
       Hugging Face duplicate ``sleepyheeler/GDP.pdf`` at the pinned revision, 100 rows in file
       order (Surge's own ``surgeai/GDP.pdf`` has been private since October).
    2. per row, :func:`record_to_sample`: task ``efb22c1d``'s reviewer placeholder is replaced
       by its real prompt (:func:`restored_prompt`); the row's PDF is downloaded from the same
       revision into the importer's own cache; Surge's ``_make_sample`` builds the Sample
       (the question, then the PDF, named by its Hugging Face file name, decision 8); then the
       criteria move from the metadata into the target (:func:`criteria_in_target`, decision 7).
    3. the importer replays that twice in a clean child and seals each PDF inside its Case
       (PR 1); the Case's target is private Grading Material, which the Candidate never sees.
    4. the Candidate answers, no tools.
    5. at grading, :func:`gdp_pdf_rubric` puts the criteria back in the shape Surge's scorer
       reads and runs it: one judge call per criterion, 5 tries for a reply that won't parse.
       A judge call that raises fails the Case, and the Case's other calls are cancelled.

Worked example, task ``0fd75f2a`` (Healthcare, 11 criteria): the Candidate sees "According to
the attached file, which EDS subtype(s) is associated with TNXB gene mutations …" and the PDF
``6050c0f2-…-0db19a82-6e24-4b05-9be6-7b262146ec55.pdf``. The judge says "1" on 10 criteria and
"0" on one → ``all_pass`` 0.0, ``mean_criteria`` 10/11 ≈ 0.909. Had criterion 4's replies never
parsed: 10 criteria scored, ``all_pass`` NaN (the reply drops out of the headline),
``mean_criteria`` = passes over the 10 scored.

Deviations from Surge's ``task.py``, ``dataset.py`` and run, each with its WHY at the line:

    D1. the criteria ride the target, not the metadata (owner decision 7, 2 Dec);
    D2. the data is a pinned duplicate, with ``efb22c1d``'s prompt restored;
    D3. the PDFs download into the importer's cache, not Surge's ``pdf_cache/``;
    D4. the judge is resolved at the first grading, not when the Task is built;
    D5. no Google-provider patch and no task arguments but ``judge_model``.
    D6. a judge call that raises cancels the Case's other judge calls (no score changes).

References:
    - Surge's task: https://github.com/surge-ai/gdp-pdf/tree/7a72a514a6ab19c90babb00adc817e4ae86b9c1b
      (no LICENSE file; copied pending Surge's answer, owner decision 5, 2 Dec)
    - Paper: https://arxiv.org/html/2607.11192 · board: https://surgehq.ai/benchmarks/gdp-pdf
    - Data: https://huggingface.co/datasets/sleepyheeler/GDP.pdf
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from contextvars import ContextVar, Token
from pathlib import Path
from typing import Any, Final

from inspect_ai import Task, task
from inspect_ai.dataset import MemoryDataset, Sample
from inspect_ai.scorer import Score, Scorer, Target, mean, scorer
from inspect_ai.solver import TaskState, generate

from screamingface_engine_inspect.local_tasks.gdp_pdf.vendor.dataset import (
    _make_sample,
    _rubrics_from_row,
)
from screamingface_engine_inspect.local_tasks.gdp_pdf.vendor.scorer import (
    _score_criterion,
    rubric_scorer,
)

# ── pins ───────────────────────────────────────────────────────────────────────────────────
# WHY a duplicate (D2): Surge's repo is private; this one, made with Hugging Face's "Duplicate
# from surgeai/GDP.pdf" button on 10 Jun 2026, is the oldest of four byte-identical copies
# (owner decision 1, 26 Nov). ``data.parquet`` sha256 2ba18b4f…, 100 PDFs, 1,275 criteria.
DATASET: Final[str] = "sleepyheeler/GDP.pdf"
#: The duplicate's one commit, "Duplicate from surgeai/GDP.pdf" (2026-06-10).
DATASET_REVISION: Final[str] = "22254fb435bb1ebad7eb555dfd613274de61b9f6"
DATASET_SPLIT: Final[str] = "test"
#: The rows at the pinned revision; a dataset that grew or shrank would otherwise ship a
#: differently sized Benchmark under the same name.
ROW_COUNT: Final[int] = 100

#: Surge's ``DEFAULT_JUDGE_MODEL`` (task.py L12). The Benchmark row names the gateway's judge.
DEFAULT_JUDGE_MODEL: Final[str] = "google/gemini-3.5-flash"

# WHY a restore (D2): the duplicate snapshots a Surge revision in which one task's prompt is
# still a reviewer's placeholder; Surge later put the real prompt back, the criteria unchanged.
# The real prompt's bytes are NVIDIA NeMo Gym's ``_PROMPT_RESTORES`` (benchmarks/gdp_pdf/
# prepare.py@0aedecf1) and equal the later duplicate ``cloudybean/GDP.pdf``@1b73b865's prompt,
# which differs from this revision in that one cell only (both checked 2 Dec 2026).
RESTORED_TASK_ID: Final[str] = "efb22c1d-4a15-4f00-98a7-f176e7f8d6ec"
_PLACEHOLDER_PROMPT: Final[str] = (
    "The issue here can be resolved by editing either the prompt, context, or rubric. "
    "Full details are below in the context/rubric section."
)
RESTORED_PROMPT: Final[str] = (
    "I am a claims handler evaluating insurance claims arising from the May 8, 2017 hail storm "
    "in the metro Denver area, and we received some claim photographs from policyholders. "
    "Please evaluate the attached photographs and hail track map and let me know (1) if the "
    "photos depict hail damage; (2) if there is damage, whether it was likely related to the "
    "May 8, 2017 hail storm; and (3) if you see any kinds of uncovered damage from faulty "
    "maintenance. On asphalt shingles, hail damage will appear as a circle-ish gouge on the "
    "asphalt surface (not linear). On automobiles, it will appear as a dent on the metal "
    "surface. Faulty maintenance damage could include things like nails popping out of the "
    "shingle, missing shingles, or bird droppings.Please generate a table with locations in "
    "the rows and columns for (1) whether there is hail damage; (2) whether the hail damage was "
    "likely from the May 8, 2017 storm; and (3) whether there are any faulty maintenance "
    "damages."
)


class GdpPdfRowError(ValueError):
    """A dataset row the Task cannot turn into a Case; the build fails, naming the row."""


# ── dataset loader ─────────────────────────────────────────────────────────────────────────
def load_rows() -> list[dict[str, Any]]:
    """The ``test`` split at the pinned revision, in file order, refusing a wrong size."""

    import datasets  # recorded (and its revision forced) by the importer's Case Source recorder

    loaded: Any = datasets.load_dataset(DATASET, split=DATASET_SPLIT, revision=DATASET_REVISION)
    rows: list[dict[str, Any]] = [dict(row) for row in loaded]
    if len(rows) != ROW_COUNT:
        raise GdpPdfRowError(
            f"{DATASET}@{DATASET_REVISION} holds {len(rows)} rows, but the Benchmark declares "
            f"{ROW_COUNT}; refusing to prepare a differently sized Benchmark under that name"
        )
    return rows


def load_samples() -> MemoryDataset:
    """Every row as Surge's Sample, its PDF downloaded at the pinned revision (Surge's name)."""

    samples: list[Sample] = [
        record_to_sample(row, _download_pdf(_required_text(row, "pdf_path"))) for row in load_rows()
    ]
    return MemoryDataset(samples=samples, name="gdp_pdf")


def _download_pdf(pdf_path: str) -> Path:
    """One PDF from the pinned revision, into the importer's cache.

    WHY no ``cache_dir`` (D3): Surge downloads into ``pdf_cache/`` beside its repo; here the
    default is ``HF_HUB_CACHE``, which the import child points under its own fresh cache root,
    the only place the importer reads a PDF from (``picture_input._inline_bytes``). The path
    returned ends in the Hugging Face file name, which inspect gives the PDF (decision 8).
    """

    from huggingface_hub import hf_hub_download  # recorded by the importer's Case Source recorder

    path: str = hf_hub_download(
        repo_id=DATASET, filename=pdf_path, repo_type="dataset", revision=DATASET_REVISION
    )
    return Path(path)


def record_to_sample(row: Mapping[str, Any], pdf: Path) -> Sample:
    """One row and its downloaded PDF → Surge's Sample, criteria moved into the target.

    Stages, in execution order: the required fields; the prompt, restored for ``efb22c1d``;
    the criteria by Surge's ``_rubrics_from_row``, which must number r1..rN (the scorer
    renumbers them so from the target, D1); Surge's ``_make_sample`` with Surge's metadata
    (``pdf_path``, ``source``); then :func:`criteria_in_target`.

    Raises:
        GdpPdfRowError: a field is missing, the row has no criteria or a gap in their numbers,
            or ``efb22c1d`` no longer carries the known placeholder.
    """

    task_id: str = _required_text(row, "task_id")
    pdf_path: str = _required_text(row, "pdf_path")
    prompt: str = restored_prompt(task_id, _required_text(row, "prompt"))
    rubrics: list[dict[str, str]] = _rubrics_from_row(dict(row))
    numbered: list[str] = [f"r{number}" for number in range(1, len(rubrics) + 1)]
    if not rubrics or [rubric["id"] for rubric in rubrics] != numbered:
        raise GdpPdfRowError(f"row {task_id}: the criteria must be numbered 1 to N with no gap")
    sample: Sample = _make_sample(
        task_id, prompt, [pdf], rubrics, {"pdf_path": pdf_path, "source": DATASET}
    )
    return criteria_in_target(sample)


def restored_prompt(task_id: str, prompt: str) -> str:
    """The prompt the Candidate gets: ``efb22c1d``'s real one in place of its placeholder.

    INVARIANT: the swap is checked, never assumed. ``efb22c1d`` must carry exactly the known
    placeholder; anything else means the pinned data is not the data this fix was written for,
    and the build stops rather than serve either prompt silently.
    """

    if task_id != RESTORED_TASK_ID:
        return prompt
    if prompt != _PLACEHOLDER_PROMPT:
        raise GdpPdfRowError(
            f"row {task_id}: the prompt is not the known placeholder, so the restore no longer "
            "matches the pinned data"
        )
    return RESTORED_PROMPT


def criteria_in_target(sample: Sample) -> Sample:
    """Move the criteria from Surge's metadata into the Sample's target (D1, decision 7).

    WHY: the importer refuses a Case with no target, and the target is private Grading Material:
    the Candidate gets only the input. INVARIANT: no criterion text stays in the metadata, so
    each criterion has one home, the target, a list in Surge's order.
    """

    metadata: dict[str, Any] = dict(sample.metadata or {})
    rubrics: list[dict[str, str]] = metadata.pop("rubrics")
    criteria: list[str] = [rubric["criterion"] for rubric in rubrics]
    return sample.model_copy(update={"target": criteria, "metadata": metadata})


def _required_text(row: Mapping[str, Any], field: str) -> str:
    """A row field that must be non-blank text, returned unchanged."""

    value: object = row.get(field)
    if not isinstance(value, str) or not value.strip():
        raise GdpPdfRowError(f"row {row.get('task_id', '?')}: {field} must be non-empty text")
    return value


# ── the scorer ─────────────────────────────────────────────────────────────────────────────
@scorer(metrics={"all_pass": [mean()], "mean_criteria": [mean()]})
def gdp_pdf_rubric(judge_model: str = DEFAULT_JUDGE_MODEL) -> Scorer:
    """Surge's per-criterion scorer, reading the criteria from the target.

    Stages, in execution order:

    1. Build Surge's ``rubric_scorer`` once, at the first Case graded (D4). WHY not at Task
       build, as Surge does: Surge's factory resolves the judge at once, and the importer builds
       the Task in a child that has no provider SDK and never grades; resolving
       ``google/gemini-3.5-flash`` there raises. Grading is unchanged.
    2. Put the target's criteria back where Surge's scorer reads them,
       ``state.metadata["rubrics"]``, numbered ``r1``..``rN`` in order (the loader refused any
       row whose numbers had a gap, so these are Surge's ids).
    3. Run Surge's scorer: one judge call per criterion, all at once; a reply that won't parse
       is asked again up to 5 tries in all, then that criterion is unscored.
    4. Only if a judge call RAISES (a provider error, a timeout; not a reply that won't parse):
       cancel this Case's other criterion calls, wait until they have stopped, then re-raise.
       The Case fails with the judge's error, as it does in Surge's harness; it is never scored
       on the criteria that did answer (owner decision, 7 Dec). WHY the cancel: Surge starts
       the calls with ``asyncio.gather``, which re-raises the first error and leaves the others
       running, up to 29 paid judge calls for a Case already failed. ``vendor/scorer.py`` is
       pinned to Surge's bytes, so the cancel lives here.

    Worked example, criteria ``["States 7.2%", "Names services"]``: replies ``"1"`` and ``"1"``
    → ``{"all_pass": 1.0, "mean_criteria": 1.0}``; ``"1"`` and ``"0"`` → ``{0.0, 0.5}``; ``"1"``
    and five unparseable replies → ``{"all_pass": NaN, "mean_criteria": 1.0}``, so this reply
    drops out of the headline and its pass rate counts the one scored criterion.
    """

    surge_score: Scorer | None = None

    async def score(state: TaskState, target: Target) -> Score:
        nonlocal surge_score
        # Stage 1 — Surge's scorer, its judge resolved now.
        surge: Scorer = (
            surge_score if surge_score is not None else rubric_scorer(judge_model=judge_model)
        )
        surge_score = surge
        # Stage 2 — the criteria, in Surge's shape.
        rubrics: list[dict[str, str]] = [
            {"id": f"r{number}", "criterion": criterion}
            for number, criterion in enumerate(target.target, start=1)
        ]
        state.metadata = {**state.metadata, "rubrics": rubrics}
        # Stage 3 — Surge's grading, unchanged. The mark is copied into every asyncio task
        # Surge's gather starts under this call, which is how stage 4 finds them.
        call: object = object()
        mark: Token[object | None] = _GRADING_CALL.set(call)
        try:
            return await surge(state, target)
        except Exception:
            # Stage 4 — one judge call raised: stop this Case's other calls, then fail the Case.
            # WHY not BaseException: when this Case itself is cancelled, gather cancels its own
            # calls already.
            leftovers: list[asyncio.Task[Any]] = _running_criterion_calls(call)
            for leftover in leftovers:
                leftover.cancel()
            # INVARIANT: no judge call of this Case is still running when the error leaves here.
            await asyncio.gather(*leftovers, return_exceptions=True)
            raise
        finally:
            _GRADING_CALL.reset(mark)

    return score


#: The grading call an asyncio task was started under: one fresh object per Case graded, None
#: outside grading. asyncio copies the current context into each task it creates, so the
#: criterion calls Surge's gather starts carry their own Case's object and no other Case's.
_GRADING_CALL: ContextVar[object | None] = ContextVar("gdp_pdf_grading_call", default=None)


def _running_criterion_calls(call: object) -> list[asyncio.Task[Any]]:
    """The criterion calls one grading call started that have not finished yet.

    A task counts only if it passes both checks. It carries ``call``, so it belongs to this Case
    and not to another Case graded at the same time in the same event loop. And it runs Surge's
    ``_score_criterion``, so it is one of gather's own calls: cancelling it also cancels the
    judge request it is waiting on, while any helper task a judge client started under the same
    mark (a connection it shares with other Cases) is left alone. INVARIANT: the task doing
    the grading carries its own mark and is never returned; cancelling it and then waiting for
    it would hang the Case.
    """

    grading: asyncio.Task[Any] | None = asyncio.current_task()
    return [
        running
        for running in asyncio.all_tasks()
        if running is not grading
        and not running.done()
        and running.get_context().get(_GRADING_CALL) is call
        and getattr(running.get_coro(), "cr_code", None) is _score_criterion.__code__
    ]


# ── the Task ───────────────────────────────────────────────────────────────────────────────
@task
def gdp_pdf(judge_model: str = DEFAULT_JUDGE_MODEL) -> Task:
    """GDP.pdf: the question then the PDF, one completion, every criterion judged on its own.

    Surge's ``gdp_pdf`` task (task.py L32-L67) with D5: it also installs a patch on inspect's
    Google provider (``google_inline_pdf``) and takes ``hf_repo``, ``split``, ``task_pack``,
    ``limit``, ``model_family`` and ``judge_model_family``. WHY dropped: the Engine never calls
    a Candidate or the judge through inspect's Google provider (the gateway sends the PDF inline,
    which is what the patch achieves), and the importer pins the data, so those arguments have
    nothing left to choose.
    """

    return Task(dataset=load_samples(), solver=generate(), scorer=gdp_pdf_rubric(judge_model))

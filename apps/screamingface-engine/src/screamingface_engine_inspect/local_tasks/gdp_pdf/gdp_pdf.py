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
       revision into the importer's own cache, and one over the per-PDF floor is shrunk
       (:func:`sealable_pdf`, D7); Surge's ``_make_sample`` builds the Sample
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
    D5. no Google-provider patch and no task arguments but ``judge_model``;
    D6. a judge call that raises cancels the Case's other judge calls (no score changes);
    D7. the 8 PDFs over the per-PDF floor are shrunk, each Case recording how (team, 24–25 Nov).

References:
    - Surge's task: https://github.com/surge-ai/gdp-pdf/tree/7a72a514a6ab19c90babb00adc817e4ae86b9c1b
      (no LICENSE file; copied pending Surge's answer, owner decision 5, 2 Dec)
    - Paper: https://arxiv.org/html/2607.11192 · board: https://surgehq.ai/benchmarks/gdp-pdf
    - Data: https://huggingface.co/datasets/sleepyheeler/GDP.pdf
"""

from __future__ import annotations

import asyncio
import os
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
from screamingface_engine_inspect.picture_input import MAX_PDF_BASE64_BYTES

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
    """Every row as Surge's Sample, its PDF downloaded at the pinned revision (Surge's name),
    the 8 named in :data:`SHRUNK_TO_THE_PDF_FLOOR` shrunk first (D7)."""

    samples: list[Sample] = []
    seen: set[str] = set()
    for row in load_rows():
        task_id: str = _required_text(row, "task_id")
        seen.add(task_id)
        downloaded: Path = _download_pdf(_required_text(row, "pdf_path"))
        pdf, shrink = sealable_pdf(task_id, downloaded)
        sample: Sample = record_to_sample(row, pdf)
        if shrink is not None:
            sample = sample.model_copy(
                update={"metadata": {**(sample.metadata or {}), PDF_SHRINK_KEY: shrink}}
            )
        samples.append(sample)
    # INVARIANT: every listed task is a row, so the declared deviation is one some Case carries;
    # a stale entry after a dataset change stops the build instead of staying forever.
    stale: list[str] = sorted(set(SHRUNK_TO_THE_PDF_FLOOR) - seen)
    if stale:
        raise GdpPdfRowError(
            f"SHRUNK_TO_THE_PDF_FLOOR lists {', '.join(stale)}, which no dataset row has; "
            "take it out"
        )
    return MemoryDataset(samples=samples, name="gdp_pdf")


# NAMED DEVIATION (D7; team decision 24–25 Nov, OME-1875): the 8 tasks whose PDF is over the
# per-PDF floor, 20,000,000 bytes of base64 (Bedrock through OpenRouter refuses more), by task
# id → the PDF's Hugging Face file name, largest first. Only these are shrunk, and each must
# still be over the floor: a listed PDF that fits, an unlisted one that does not, or a listed
# task whose file name changed stops the build, so no Case is ever shrunk by surprise.
SHRUNK_TO_THE_PDF_FLOOR: Final[Mapping[str, str]] = {
    # 34,267,973 bytes
    "14b56b44-c251-47a2-9de9-dd80d09899e2": (
        "cbbbf202-3a37-4ce6-a9d7-4eeb8b82523c_b5d91c2a-227e-49e9-a6a0-c47576e333ae_4d1f5a8a-dde6-4979-9f0c-f8405424d659.pdf"
    ),
    # 34,255,289 bytes
    "f8e8f09e-16f8-4bd6-9f93-a762fe197105": (
        "65993c56-3071-48e7-8ac3-125ae487d6cf_b5d91c2a-227e-49e9-a6a0-c47576e333ae_62c45eec-ed6b-43cf-a0c5-d4e7c29c6faa.pdf"
    ),
    # 29,481,462 bytes
    "f3537e1f-dc5a-419b-9f0f-16371b58d767": (
        "d8f1db78-7f87-4571-92c5-1fc818714ddc_4bf60086-037f-49ac-b63c-03e9f71dc306_ad7bf5a0-5409-4c43-98ab-ba8764aa5d3b.pdf"
    ),
    # 27,158,470 bytes
    "0227c280-d73c-42ed-9491-8b1f59ac7ae7": (
        "9aa846c0-2712-4e37-b8d0-ca039e3e50ee_b5d91c2a-227e-49e9-a6a0-c47576e333ae_0ec53663-a778-494d-aaa6-ee30da3ae772.pdf"
    ),
    # 25,255,708 bytes
    "4d221f2f-ae37-4e4b-9435-58065721ff2f": (
        "3f1222b4-e3c7-43d9-ad20-cf7c2f6dc40f_b5d91c2a-227e-49e9-a6a0-c47576e333ae_e44c7021-f7d6-43cf-9ecd-c76ddc3d24da.pdf"
    ),
    # 21,150,655 bytes
    "9cf542c7-eda7-4297-a58e-137b9fd38931": (
        "778c5b52-7b0d-413e-9819-f7ac047d4ca6_b5d91c2a-227e-49e9-a6a0-c47576e333ae_b4a982b6-debb-463b-8749-1530027167b0.pdf"
    ),
    # 17,354,635 bytes
    "fa00520d-bb0d-403a-9964-4a9f42c08264": (
        "83c1f39c-0040-418b-8866-5d3494932e32_b5d91c2a-227e-49e9-a6a0-c47576e333ae_0f2f5529-e4ad-4b7d-87e5-7277707a7c54.pdf"
    ),
    # 15,114,283 bytes
    "957eb1d3-b2be-40f7-aba7-d733efdb9ad9": (
        "05ee64b5-f358-4e3b-9a11-8d75c759f90d_b5d91c2a-227e-49e9-a6a0-c47576e333ae_324777bb-8df5-4e8d-a7e3-b21904930709.pdf"
    ),
}
#: The Case metadata key a shrunk PDF records how it was made under: its declared deviation.
PDF_SHRINK_KEY: Final[str] = "pdf_shrink"
#: The folder, under this import's ``INSPECT_EVALS_CACHE_DIR``, a shrunk PDF is written to.
_SHRUNK_DIR: Final[tuple[str, ...]] = ("gdp_pdf", "shrunk")


def sealable_pdf(task_id: str, pdf: Path) -> tuple[Path, dict[str, Any] | None]:
    """The PDF to seal for one task, and, when it is one of the 8 shrunk, how (D7).

    Stages, in execution order:

    1. an unlisted task: its PDF is sealed as downloaded, and one over the floor stops the
       build here, naming it (the importer would refuse it too, with less to go on);
    2. a listed task: its file name must be the declared one, then the shrink
       (``shrink_pdf_to_floor``, PR 2) fits it to the floor, and must change it;
    3. the shrunk bytes are written under this import's cache with the SAME file name, so the
       Candidate still sees the Hugging Face name (decision 8) and the importer, which reads a
       PDF only from that cache, seals the shrunk bytes;
    4. the record: the original and sealed sizes and the ladder step that fit.

    Worked example (``65993c56…pdf``, task ``f8e8f09e``, measured 2 Dec): 34,255,289 bytes in,
    12,520,588 out, at 300 dpi, JPEG quality 90, strict → ``{"original_bytes": 34255289,
    "sealed_bytes": 12520588, "dpi": 300, "quality": 90, "mode": "strict"}``.

    WHY the import inside: the shrink needs pypdf, Pillow and PDFium, which only the build-time
    ``benchmarks`` extra installs. The Engine imports this module at run time to grade, with the
    ``inspect`` extra alone, and never loads Samples there.

    Raises:
        GdpPdfRowError: an unlisted PDF over the floor; a listed task whose file name is not the
            declared one, or whose PDF already fits; or a shrink outside an import (no cache).
        PdfShrinkError: a listed PDF no ladder step fits, or whose shrunk pages look different;
            the whole import fails rather than seal a Case the hosts refuse.
    """

    declared: str | None = SHRUNK_TO_THE_PDF_FLOOR.get(task_id)
    # Stage 1 — an unlisted task's PDF is sealed as given, if it fits.
    if declared is None:
        over: int = _base64_length(pdf.stat().st_size)
        if over > MAX_PDF_BASE64_BYTES:
            raise GdpPdfRowError(
                f"row {task_id}: {pdf.name} is {over:,} bytes of base64, over the per-PDF floor "
                f"of {MAX_PDF_BASE64_BYTES:,}, and is not in SHRUNK_TO_THE_PDF_FLOOR"
            )
        return pdf, None
    # Stage 2 — the declared file, fitted to the floor.
    if pdf.name != declared:
        raise GdpPdfRowError(
            f"row {task_id}: its PDF is {pdf.name}, but SHRUNK_TO_THE_PDF_FLOOR declares {declared}"
        )
    from screamingface_engine_inspect.pdf_shrink import ShrunkPdf, shrink_pdf_to_floor

    shrunk: ShrunkPdf = shrink_pdf_to_floor(pdf.read_bytes(), max_base64_bytes=MAX_PDF_BASE64_BYTES)
    if shrunk.mode == "unchanged":
        raise GdpPdfRowError(
            f"row {task_id}: {pdf.name} already fits the per-PDF floor; take it out of "
            "SHRUNK_TO_THE_PDF_FLOOR so its Case carries the dataset's own bytes"
        )
    # Stage 3 — the shrunk bytes, under the Hugging Face name, inside this import's cache.
    evals_cache: str | None = os.environ.get("INSPECT_EVALS_CACHE_DIR")
    if not evals_cache:
        raise GdpPdfRowError(
            f"row {task_id}: a shrunk PDF is written into the import's own cache, and "
            "INSPECT_EVALS_CACHE_DIR is not set, so this is not an import"
        )
    sealed: Path = Path(evals_cache).joinpath(*_SHRUNK_DIR, pdf.name)
    sealed.parent.mkdir(parents=True, exist_ok=True)
    sealed.write_bytes(shrunk.data)
    # Stage 4 — the declared deviation, sealed with the Case.
    return sealed, {
        "original_bytes": shrunk.original_bytes,
        "sealed_bytes": len(shrunk.data),
        "dpi": shrunk.dpi,
        "quality": shrunk.quality,
        "mode": shrunk.mode,
    }


def _base64_length(size: int) -> int:
    """How many bytes a file of ``size`` bytes takes as base64, the unit the floor counts in."""

    return 4 * -(-size // 3)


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

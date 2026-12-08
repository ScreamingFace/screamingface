# pyright: reportMissingImports=false
# WHY file-level: the local Task imports inspect_ai, absent in the extra-less typecheck install.
"""GDP.pdf as a LOCAL inspect Task (OME-1875, PR 3): Surge's protocol, criteria kept private.

What these tests pin, and why:

- the copied code IS Surge's: the scorer's code after its docstring, and each copied piece of
  ``dataset.py``, hash to surge-ai/gdp-pdf@7a72a514 (computed once from that commit);
- the Candidate's message is Surge's: the question, then the PDF under its Hugging Face name;
- the grading is Surge's: every criterion must pass, and a judge reply that never parses is
  asked 5 times, then left out (owner decision 6);
- task ``efb22c1d`` gets its real prompt, and only in place of the known placeholder;
- INVARIANT (owner decision 7): through Task-replay capture, no criterion reaches the sealed
  Case input, and the scorer reads every criterion from the sealed target.

No network, no model: the dataset and the PDF download are replaced by three fixture rows and
tiny real PDFs; the judge is a stand-in returning fixed strings.
"""

from __future__ import annotations

import ast
import asyncio
import base64
import hashlib
import json
import math
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("inspect_ai")

from inspect_ai.model import (  # noqa: E402
    ChatMessageUser,
    ContentDocument,
    ContentText,
    ModelOutput,
)
from inspect_ai.scorer import Score, Target  # noqa: E402
from inspect_ai.solver import TaskState  # noqa: E402

from screamingface_engine_inspect.capture import captured_case_records  # noqa: E402
from screamingface_engine_inspect.local_tasks.gdp_pdf import gdp_pdf as task_module  # noqa: E402
from screamingface_engine_inspect.local_tasks.gdp_pdf.vendor import (  # noqa: E402
    dataset as surge_dataset,
)
from screamingface_engine_inspect.local_tasks.gdp_pdf.vendor import (  # noqa: E402
    scorer as surge_scorer,
)
from screamingface_engine_inspect.prepare import TaskReplayCasesSpec, case_digest  # noqa: E402
from screamingface_engine_inspect.task_replay import replay_environment  # noqa: E402

_SURGE_BLOB: str = (
    "https://github.com/surge-ai/gdp-pdf/blob/7a72a514a6ab19c90babb00adc817e4ae86b9c1b/src/gdp_pdf/"
)
#: sha256 of Surge's ``scorer.py`` after its module docstring, at the pinned commit.
_SURGE_SCORER_CODE_SHA256: str = "16daad48366443de204da2a6153e7fafd2f59ff8b221c5c656b4249b6fbb4412"
#: sha256 of each copied top-level piece of Surge's ``dataset.py`` (``ast.get_source_segment``).
_SURGE_DATASET_SHA256: dict[str, str] = {
    "_IMAGE_SUFFIXES": "2d0bb15900f397914f4179e4b4970dc8f832a36bf0aa2863d690684c1d56d4b3",
    "_RUBRIC_RE": "1dcfb0c5b19e50fb27a305fdd936dee90df6dab45804ea27f83f10ba09b862a3",
    "_make_sample": "8ed91ab8fdc69d6eab0ef9a8d9cbb553697892cb9aa8aa8e5eb76e991c4421b8",
    "_attachment_content": "557fea91d117b4ad9cf58cc25f2980c46baf71591448a0dd20ff029a09265dd6",
    "_rubrics_from_row": "298c3cb3a09db62d59d61d906d9d79682563e95702e499b7ebb350dc9e15b2e9",
}
#: sha256 of ``efb22c1d``'s prompt in ``cloudybean/GDP.pdf``@1b73b865, the later duplicate.
_REAL_EFB22C1D_PROMPT_SHA256: str = (
    "52ea81311d31477e2632e0b815be15d97dcb52a96b66c18b10ca92a8cf48a0df"
)

_PLACEHOLDER: str = (
    "The issue here can be resolved by editing either the prompt, context, or rubric. "
    "Full details are below in the context/rubric section."
)
_MET: str = '{"score": "1", "rationale": "The response states it."}'
_UNMET: str = '{"score": "0", "rationale": "The response omits it."}'
_UNPARSEABLE: str = "Sorry, I can't grade that."


def _tiny_pdf(text: str) -> bytes:
    """A real one-page PDF showing ``text``, its cross-reference table at the right offsets."""

    stream: bytes = f"BT /F1 12 Tf 20 100 Td ({text}) Tj ET".encode()
    objects: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 144] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out: bytes = b"%PDF-1.4\n"
    offsets: list[int] = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref: int = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    return out + b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref,
    )


def _row(task_id: str, prompt: str, criteria: list[str]) -> dict[str, Any]:
    """A row shaped like the parquet's: 30 criterion slots, the unused ones None."""

    row: dict[str, Any] = {
        "pdf_path": f"pdfs/{task_id}_b5d91c2a_0db19a82.pdf",
        "prompt": prompt,
        "task_id": task_id,
        "domain": "Healthcare",
    }
    for number in range(1, 31):
        row[f"rubric - {number}. criterion"] = (
            criteria[number - 1] if number <= len(criteria) else None
        )
        row[f"rubric - {number}. criterion_type"] = "Primary Intent"
    return row


#: Three fixture rows: a plain task, task efb22c1d with its placeholder, and a third.
_ROWS: list[dict[str, Any]] = [
    _row(
        "0fd75f2a-9435-4c85-9dab-b5f452a3a9f3",
        "According to the attached file, which EDS subtype(s) is associated with TNXB?",
        [
            "The response should identify classical-like EDS (clEDS).",
            "The response should name tenascin-X deficiency as the cause.",
            "The response should not claim vascular involvement.",
        ],
    ),
    _row(
        task_module.RESTORED_TASK_ID,
        _PLACEHOLDER,
        ["The response should give a table with one row per location.", "Flags bird droppings."],
    ),
    _row(
        "e92d3194-dc86-4e1e-983e-834e91f5511d",
        "What is the five-year revenue CAGR in this annual report?",
        ["States the CAGR as 7.2% within 0.1.", "Names the services segment as the driver."],
    ),
]


def _criteria(row: dict[str, Any]) -> list[str]:
    """The row's criteria, in slot order."""

    return [
        row[f"rubric - {n}. criterion"] for n in range(1, 31) if row[f"rubric - {n}. criterion"]
    ]


@pytest.fixture
def fixture_dataset(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, ...]]:
    """The three rows in place of the Hugging Face dataset, each PDF written into this import's
    fresh cache as the real download would; returns every download asked, for the pins."""

    import datasets
    import huggingface_hub

    cache: Path = tmp_path / "cache"
    monkeypatch.setenv(
        "INSPECT_EVALS_CACHE_DIR", replay_environment(cache, {})["INSPECT_EVALS_CACHE_DIR"]
    )
    asked: list[tuple[Any, ...]] = []

    def fake_load_dataset(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        asked.append(("load_dataset", *args, kwargs))
        return [dict(row) for row in _ROWS]

    def fake_hf_hub_download(**kwargs: Any) -> str:
        asked.append(("hf_hub_download", kwargs))
        path: Path = cache / "hf_hub" / "snapshots" / kwargs["revision"] / kwargs["filename"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(_tiny_pdf(kwargs["filename"]))
        return str(path)

    monkeypatch.setattr(datasets, "load_dataset", fake_load_dataset)
    monkeypatch.setattr(huggingface_hub, "hf_hub_download", fake_hf_hub_download)
    monkeypatch.setattr(task_module, "ROW_COUNT", len(_ROWS))
    # WHY empty: these fixture rows are none of the 8 oversized tasks, and the loader refuses a
    # listed task no row matches (review finding 2297-N4).
    monkeypatch.setattr(task_module, "SHRUNK_TO_THE_PDF_FLOOR", {})
    return asked


def _sealed() -> list[dict[str, Any]]:
    """The Cases Task-replay capture seals from the fixture rows, under Surge's ``generate()``."""

    spec: TaskReplayCasesSpec = TaskReplayCasesSpec(
        task="screamingface_engine_inspect.local_tasks.gdp_pdf.gdp_pdf:gdp_pdf",
        case_count=len(_ROWS),
        case_digest="0" * 64,
    )
    # WHY this builds at all: the Task's default judge, google/gemini-3.5-flash, is not resolved
    # here (D4); this install has no google-genai, so Surge's build-time resolve would raise.
    return captured_case_records(task_module.gdp_pdf(), spec)


class _StandInJudge:
    """The judge, replaced: answers each criterion from a fixed queue and notes every ask."""

    def __init__(self, replies: dict[str, list[str]]) -> None:
        self.replies: dict[str, list[str]] = replies
        self.asked: list[tuple[str, str]] = []

    async def generate(self, prompt: str, config: Any) -> ModelOutput:
        """Answer the first criterion named in the prompt with its next queued reply."""

        criterion: str = next(text for text in self.replies if f"criteria: {text}," in prompt)
        self.asked.append((criterion, config.response_schema.name))
        return ModelOutput.from_content("stand-in/judge", self.replies[criterion].pop(0))


@pytest.fixture
def judge(monkeypatch: pytest.MonkeyPatch) -> Iterator[_StandInJudge]:
    """Surge's ``get_model`` returns the stand-in; set its replies before grading."""

    stand_in: _StandInJudge = _StandInJudge({})
    monkeypatch.setattr(surge_scorer, "get_model", lambda *_, **__: stand_in)
    yield stand_in


def _grade(target: Any, reply: str = "clEDS, from tenascin-X deficiency.") -> Score:
    """Grade one reply against a target with the Task's scorer, as the Engine's adapter does."""

    state: TaskState = TaskState(
        model="screamingface/candidate",  # type: ignore[arg-type]
        sample_id=1,
        epoch=1,
        input="unused",
        messages=[],
        output=ModelOutput.from_content("screamingface/candidate", reply),
    )
    return asyncio.run(task_module.gdp_pdf_rubric("screamingface/judge")(state, Target(target)))


# ── the copied code is Surge's ─────────────────────────────────────────────────────────────
def test_the_vendored_scorer_is_surges_code_below_our_header() -> None:
    """INVARIANT: dropping our docstring gives Surge's scorer.py after Surge's, byte for byte."""

    source: bytes = Path(surge_scorer.__file__).read_bytes()
    first: ast.stmt = ast.parse(source).body[0]
    assert isinstance(first, ast.Expr) and first.end_lineno is not None
    code: bytes = b"".join(source.splitlines(keepends=True)[first.end_lineno :])

    assert hashlib.sha256(code).hexdigest() == _SURGE_SCORER_CODE_SHA256


@pytest.mark.parametrize("name", sorted(_SURGE_DATASET_SHA256))
def test_each_copied_dataset_piece_is_surges(name: str) -> None:
    source: str = Path(surge_dataset.__file__).read_text(encoding="utf-8")
    nodes: dict[str, ast.stmt] = {
        node.name if isinstance(node, ast.FunctionDef) else ast.unparse(node.targets[0]): node
        for node in ast.parse(source).body
        if isinstance(node, ast.FunctionDef | ast.Assign)
    }

    segment: str | None = ast.get_source_segment(source, nodes[name])
    assert segment is not None
    assert hashlib.sha256(segment.encode()).hexdigest() == _SURGE_DATASET_SHA256[name]


@pytest.mark.parametrize("module", [surge_scorer, surge_dataset])
def test_each_vendored_header_links_surges_file_at_the_pinned_commit(module: Any) -> None:
    docstring: str = module.__doc__ or ""

    assert f"{_SURGE_BLOB}{Path(module.__file__).name}" in docstring
    assert "no LICENSE file" in docstring


# ── the Candidate's message ────────────────────────────────────────────────────────────────
def test_the_candidate_gets_the_question_then_the_pdf_under_its_hugging_face_name(
    tmp_path: Path,
) -> None:
    # STORY: Surge's _make_sample: one user message, no system text, the PDF after the question.
    pdf: Path = tmp_path / "6050c0f2_b5d91c2a_0db19a82.pdf"

    sample = task_module.record_to_sample(_ROWS[0], pdf)

    assert len(sample.input) == 1 and isinstance(sample.input[0], ChatMessageUser)
    content = sample.input[0].content
    assert isinstance(content, list) and len(content) == 2
    assert isinstance(content[0], ContentText) and content[0].text == _ROWS[0]["prompt"]
    assert isinstance(content[1], ContentDocument)
    assert (content[1].document, content[1].filename) == (str(pdf), pdf.name)


# ── the grading: every criterion must pass ─────────────────────────────────────────────────
@pytest.mark.parametrize(
    ("replies", "all_pass", "mean_criteria"),
    [([_MET, _MET, _MET], 1.0, 1.0), ([_MET, _UNMET, _MET], 0.0, 2 / 3)],
    ids=["all met", "one unmet"],
)
def test_a_reply_passes_only_when_every_criterion_is_met(
    judge: _StandInJudge, replies: list[str], all_pass: float, mean_criteria: float
) -> None:
    criteria: list[str] = _criteria(_ROWS[0])
    judge.replies = {criterion: [reply] for criterion, reply in zip(criteria, replies, strict=True)}

    score: Score = _grade(criteria)

    assert score.value == {"all_pass": all_pass, "mean_criteria": mean_criteria}
    # WHY: one judge call per criterion, under Surge's structured-output schema.
    assert sorted(judge.asked) == sorted((c, "individual_criteria_score") for c in criteria)


def test_a_reply_that_never_parses_is_asked_five_times_then_left_out(
    judge: _StandInJudge,
) -> None:
    """Owner decision 6: Surge's rule, not gdpval-text's "the Case fails"."""

    criteria: list[str] = _criteria(_ROWS[0])
    judge.replies = {criteria[0]: [_MET], criteria[1]: [_UNPARSEABLE] * 5, criteria[2]: [_MET]}

    score: Score = _grade(criteria)

    assert [c for c, _ in judge.asked].count(criteria[1]) == 5
    value: dict[str, float] = score.value  # type: ignore[assignment]
    # The reply drops out of the headline (NaN, which inspect reports as unscored) ...
    assert math.isnan(value["all_pass"])
    # ... and the pass rate counts only the 2 scored criteria, both met.
    assert value["mean_criteria"] == 1.0
    grades: list[dict[str, Any]] = score.metadata["rubric_grades"]  # type: ignore[index]
    assert [(grade["rubric_id"], grade["result"]) for grade in grades] == [
        ("r1", "pass"),
        ("r2", "unscored"),
        ("r3", "pass"),
    ]


def test_a_reply_that_parses_on_the_fifth_try_is_scored(judge: _StandInJudge) -> None:
    criteria: list[str] = _criteria(_ROWS[0])
    judge.replies = {criteria[0]: [_MET], criteria[1]: [_UNPARSEABLE] * 4 + [_UNMET]}
    judge.replies[criteria[2]] = [_MET]

    score: Score = _grade(criteria)

    assert score.value == {"all_pass": 0.0, "mean_criteria": 2 / 3}


# ── task efb22c1d's prompt ─────────────────────────────────────────────────────────────────
def test_efb22c1d_gets_its_real_prompt_in_place_of_the_placeholder() -> None:
    prompt: str = task_module.restored_prompt(task_module.RESTORED_TASK_ID, _PLACEHOLDER)

    assert hashlib.sha256(prompt.encode()).hexdigest() == _REAL_EFB22C1D_PROMPT_SHA256
    # Every other task keeps its prompt as stored.
    assert task_module.restored_prompt(_ROWS[0]["task_id"], _PLACEHOLDER) == _PLACEHOLDER


def test_efb22c1d_with_any_other_prompt_is_refused() -> None:
    # INVARIANT: the swap is checked against the pinned data, never assumed.
    with pytest.raises(task_module.GdpPdfRowError, match="no longer matches"):
        task_module.restored_prompt(task_module.RESTORED_TASK_ID, "A different prompt.")


# ── the loader ─────────────────────────────────────────────────────────────────────────────
def test_the_loader_reads_the_pinned_revision(fixture_dataset: list[tuple[Any, ...]]) -> None:
    task_module.load_samples()

    revision: str = task_module.DATASET_REVISION
    assert fixture_dataset[0] == (
        "load_dataset",
        "sleepyheeler/GDP.pdf",
        {"split": "test", "revision": revision},
    )
    assert [call[1]["revision"] for call in fixture_dataset[1:]] == [revision] * len(_ROWS)


def test_a_dataset_of_the_wrong_size_is_refused(
    fixture_dataset: list[tuple[Any, ...]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(task_module, "ROW_COUNT", 100)

    with pytest.raises(task_module.GdpPdfRowError, match="holds 3 rows"):
        task_module.load_rows()


def test_criteria_with_a_gap_in_their_numbers_are_refused(tmp_path: Path) -> None:
    # WHY: the scorer renumbers the target's criteria r1..rN, which are Surge's ids only
    # without a gap (none at the pinned revision).
    row: dict[str, Any] = _row("gap", "Q?", ["first", "", "third"])

    with pytest.raises(task_module.GdpPdfRowError, match="no gap"):
        task_module.record_to_sample(row, tmp_path / "gap.pdf")


# ── INVARIANT: the criteria are sealed in the target, never in the input ───────────────────
def test_the_importer_seals_the_pdf_case_with_the_criteria_in_its_target(
    fixture_dataset: list[tuple[Any, ...]], no_network: None
) -> None:
    records: list[dict[str, Any]] = _sealed()
    pdf_name: str = Path(_ROWS[0]["pdf_path"]).name
    pdf_b64: str = base64.b64encode(_tiny_pdf(_ROWS[0]["pdf_path"])).decode("ascii")

    assert records[0]["case"]["input"] == (
        '{"schema":"screamingface.candidate-input.v2","messages":[{"role":"user","content":['
        '{"type":"text","text":' + json.dumps(_ROWS[0]["prompt"]) + "},"
        '{"type":"file","file":{"file_data":"data:application/pdf;base64,' + pdf_b64 + '",'
        '"filename":"' + pdf_name + '"}}]}]}'
    )
    assert [record["grading_material"]["target"] for record in records] == [
        _criteria(row) for row in _ROWS
    ]
    assert task_module.RESTORED_PROMPT in records[1]["case"]["input"]
    # INVARIANT: the importer seals the Cases from one run and refuses a second that differs.
    assert case_digest(records) == case_digest(_sealed())


def test_no_criterion_reaches_the_candidate_and_the_scorer_reads_them_all(
    fixture_dataset: list[tuple[Any, ...]], judge: _StandInJudge, no_network: None
) -> None:
    """Owner decision 7: a model never reads the criteria it is graded on."""

    for record, row in zip(_sealed(), _ROWS, strict=True):
        criteria: list[str] = _criteria(row)
        case_input: str = record["case"]["input"]
        pdf_bytes: bytes = _tiny_pdf(row["pdf_path"])
        for criterion in criteria:
            assert criterion not in case_input
            assert json.dumps(criterion)[1:-1] not in case_input
            assert criterion.encode() not in pdf_bytes
        judge.replies = {criterion: [_MET] for criterion in criteria}
        judge.asked.clear()

        score: Score = _grade(record["grading_material"]["target"])

        assert score.value == {"all_pass": 1.0, "mean_criteria": 1.0}
        assert sorted(c for c, _ in judge.asked) == sorted(criteria)


# ── review fixes (7 Dec 2026) ──────────────────────────────────────────────────────────────
class _JudgeDown(RuntimeError):
    """The stand-in for a judge call that fails outright (a provider 500, a timeout)."""


class _FlakyJudge:
    """The judge, replaced: one criterion's call raises, every other call answers "met" after
    ``delay`` seconds. Counts the calls that started and the calls that came back."""

    def __init__(self, failing: str, delay: float = 0.05) -> None:
        self.failing: str = failing
        self.delay: float = delay
        self.started: int = 0
        self.completed: int = 0

    async def generate(self, prompt: str, config: Any) -> ModelOutput:
        """Raise for the failing criterion, shortly after starting; answer the others late."""

        self.started += 1
        if f"criteria: {self.failing}," in prompt:
            await asyncio.sleep(self.delay / 5)
            raise _JudgeDown("provider returned 500")
        await asyncio.sleep(self.delay)
        self.completed += 1
        return ModelOutput.from_content("stand-in/judge", _MET)


def _state(reply: str = "clEDS, from tenascin-X deficiency.") -> TaskState:
    """One Candidate reply, in the state the Engine's adapter hands the scorer."""

    return TaskState(
        model="screamingface/candidate",  # type: ignore[arg-type]
        sample_id=1,
        epoch=1,
        input="unused",
        messages=[],
        output=ModelOutput.from_content("screamingface/candidate", reply),
    )


def test_one_raised_judge_call_stops_the_cases_other_criterion_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Owner decision, 7 Dec: a raised judge call fails the Case loudly, and pays for no more.

    WHY: Surge's ``asyncio.gather`` re-raises the first error but leaves its other calls
    running; on a 30-criterion task that is 29 paid judge calls for a Case already failed.
    """

    criteria: list[str] = _criteria(_ROWS[0])
    flaky: _FlakyJudge = _FlakyJudge(failing=criteria[0])
    monkeypatch.setattr(surge_scorer, "get_model", lambda *_, **__: flaky)

    async def grade_then_look() -> set[asyncio.Task[Any]]:
        # INVARIANT: the Case still fails with the judge's own error (the adapter's scorer_error).
        with pytest.raises(_JudgeDown):
            await task_module.gdp_pdf_rubric("screamingface/judge")(_state(), Target(criteria))
        still_running: set[asyncio.Task[Any]] = asyncio.all_tasks() - {asyncio.current_task()}
        await asyncio.sleep(flaky.delay * 2)  # long enough for an uncancelled call to come back
        return still_running

    still_running: set[asyncio.Task[Any]] = asyncio.run(grade_then_look())

    # All 3 calls were in flight when the first one raised ...
    assert flaky.started == len(criteria) == 3
    # ... none was still running once the scorer had raised, and none came back later.
    assert still_running == set()
    assert flaky.completed == 0


def test_a_failing_case_stops_only_its_own_criterion_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # INVARIANT: Cases are graded at once in one event loop; one Case's judge error must not
    # cancel another Case's calls, or a single failure would spread to every Case in flight.
    failing_case: list[str] = _criteria(_ROWS[0])
    healthy_case: list[str] = _criteria(_ROWS[2])
    flaky: _FlakyJudge = _FlakyJudge(failing=failing_case[0])
    monkeypatch.setattr(surge_scorer, "get_model", lambda *_, **__: flaky)

    async def grade_both() -> tuple[Any, Any]:
        grade = task_module.gdp_pdf_rubric("screamingface/judge")  # one scorer, as one Task has
        return await asyncio.gather(
            grade(_state(), Target(failing_case)),
            grade(_state(), Target(healthy_case)),
            return_exceptions=True,
        )

    failed, scored = asyncio.run(grade_both())

    assert isinstance(failed, _JudgeDown)
    assert isinstance(scored, Score)
    assert scored.value == {"all_pass": 1.0, "mean_criteria": 1.0}
    # Only the healthy Case's 2 calls came back; the failing Case's other 2 were cancelled.
    assert flaky.completed == len(healthy_case) == 2


def test_a_task_the_judge_client_started_is_not_cancelled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # INVARIANT: only Surge's own criterion calls are cancelled. A judge client may start a
    # task of its own inside a call (a connection it keeps for every Case); that task is
    # started under the failing Case's mark too, and must outlive the Case.
    criteria: list[str] = _criteria(_ROWS[0])
    client_tasks: list[asyncio.Task[None]] = []

    class _JudgeWithItsOwnTask(_FlakyJudge):
        async def generate(self, prompt: str, config: Any) -> ModelOutput:
            """Start the client's long-lived task on the first call, then behave as the parent."""

            if not client_tasks:
                client_tasks.append(asyncio.ensure_future(asyncio.sleep(self.delay * 4)))
            return await super().generate(prompt, config)

    flaky: _FlakyJudge = _JudgeWithItsOwnTask(failing=criteria[0])
    monkeypatch.setattr(surge_scorer, "get_model", lambda *_, **__: flaky)

    async def grade_then_look() -> tuple[bool, bool]:
        with pytest.raises(_JudgeDown):
            await task_module.gdp_pdf_rubric("screamingface/judge")(_state(), Target(criteria))
        client_task: asyncio.Task[None] = client_tasks[0]
        alive: bool = not client_task.done()
        await asyncio.wait({client_task})  # until it ends, by itself or by a cancel
        return alive, client_task.cancelled()

    assert asyncio.run(grade_then_look()) == (True, False)
    assert flaky.completed == 0  # the Case's own calls were still cancelled


def test_no_criterion_stays_in_the_samples_metadata(tmp_path: Path) -> None:
    # INVARIANT (owner decision 7): each criterion has one home, the target. Surge's
    # ``_make_sample`` puts them in ``metadata["rubrics"]``; ``criteria_in_target`` must take
    # that key out, not copy it.
    sample = task_module.record_to_sample(_ROWS[0], tmp_path / "6050c0f2.pdf")

    assert sample.target == _criteria(_ROWS[0])
    assert sample.metadata == {
        "prompt": _ROWS[0]["prompt"],
        "pdf_path": _ROWS[0]["pdf_path"],
        "source": "sleepyheeler/GDP.pdf",
    }


def test_the_vendored_dataset_file_holds_only_its_imports_and_the_pinned_pieces() -> None:
    """WHY: the per-piece hashes pin the 5 copied pieces, but not what else the file holds; a
    statement added beside them would run at import and pass every hash."""

    source: str = Path(surge_dataset.__file__).read_text(encoding="utf-8")
    body: list[ast.stmt] = ast.parse(source).body
    assert isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant)  # docstring
    imports: list[str] = [
        ast.unparse(node) for node in body[1:] if isinstance(node, ast.Import | ast.ImportFrom)
    ]
    pieces: list[str] = [
        node.name
        if isinstance(node, ast.FunctionDef)
        else ast.unparse(node.targets[0])
        if isinstance(node, ast.Assign)
        else f"unexpected {type(node).__name__} at line {node.lineno}"
        for node in body[1:]
        if not isinstance(node, ast.Import | ast.ImportFrom)
    ]

    assert sorted(pieces) == sorted(_SURGE_DATASET_SHA256)
    # Ours, and naming only what the 5 pieces use.
    assert imports == [
        "from __future__ import annotations",
        "import re",
        "from pathlib import Path",
        "from inspect_ai.dataset import Sample",
        "from inspect_ai.model import ChatMessageUser, ContentDocument, ContentImage, ContentText",
    ]

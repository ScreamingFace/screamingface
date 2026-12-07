# pyright: reportMissingImports=false
# WHY file-level: this module imports the `inspect` extra's packages, absent in the
# default (extra-less) install the typecheck gate runs against.
"""The importer seals a PDF inside the Case, as a v2 file part (OME-1875, PR 1).

FEATURE: GDP.pdf is the first Benchmark that sends a PDF to the Candidate. Surge's own task
(surge-ai/gdp-pdf ``dataset.py``) hands the model one user message: the question as text, then
the PDF as inspect's ``ContentDocument`` naming a downloaded file. The run path has read a v2
``file`` part since OME-1803; these tests pin that the importer now writes one, inline as a
``data:application/pdf`` URI, typed by its bytes and checked against the hosts' per-PDF floor.

INVARIANT: a Case the importer cannot carry fails the import by name, never dropped and never
quoting the PDF's bytes or a path.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest

pytest.importorskip("inspect_ai")

from inspect_ai import Task  # noqa: E402
from inspect_ai.dataset import MemoryDataset, Sample  # noqa: E402
from inspect_ai.model import (  # noqa: E402
    ChatMessageSystem,
    ChatMessageUser,
    Content,
    ContentDocument,
    ContentImage,
    ContentText,
)
from inspect_ai.solver import generate  # noqa: E402

from screamingface_engine.benchmarks.candidate_input import parse_candidate_input  # noqa: E402
from screamingface_engine_inspect.capture import captured_case_records  # noqa: E402
from screamingface_engine_inspect.picture_input import (  # noqa: E402
    MAX_CASE_BYTES,
    MAX_PDF_BASE64_BYTES,
    MAX_PICTURES,
    PictureCaseError,
)
from screamingface_engine_inspect.prepare import TaskReplayCasesSpec, case_digest  # noqa: E402
from screamingface_engine_inspect.task_replay import replay_environment  # noqa: E402

# WHY these bytes: a PDF's signature, then padding. The importer reads only the signature to
# name the type and never parses the PDF (the provider does), so a real PDF proves nothing more.
_PDF_SIGNATURE: bytes = b"%PDF-"
_PDF: bytes = _PDF_SIGNATURE + b"1.7\n" + b"\x00" * 7
_PDF_B64: str = base64.b64encode(_PDF).decode("ascii")
_PNG: bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 8
_PNG_B64: str = base64.b64encode(_PNG).decode("ascii")

#: A GDP.pdf-style question; the real ones are an expert brief about the attached PDF.
_QUESTION: str = "From this annual report, what is the five-year revenue CAGR?"
#: The file name a GDP.pdf PDF carries in the Hugging Face repo (task, profession, file ids).
_PDF_NAME: str = "cbbbf202-3a37-4ce6-a9d7-4eeb8b82523c.pdf"
_UNSEALED: str = "0" * 64


def _pdf_uri(data: bytes = _PDF, mime: str = "application/pdf") -> str:
    """A PDF as a ``data:`` URI under the label ``mime``."""

    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


def _pdf_of(file_bytes: int) -> ContentDocument:
    """A PDF of exactly ``file_bytes`` bytes, inline, the way a ``data:`` document arrives."""

    data: bytes = _PDF_SIGNATURE + b"\x00" * (file_bytes - len(_PDF_SIGNATURE))
    return ContentDocument(document=_pdf_uri(data))


def _gdp_pdf_sample(*parts: Content) -> Sample:
    """Surge's shape (``_make_sample``): the question as text, then the attachments.

    WHY a target Surge's Sample lacks (it keeps the criteria in metadata): capture refuses a
    Case with no text target, so the local Task will carry the criteria there; the Candidate's
    input, the thing pinned here, does not depend on it.
    """

    return Sample(
        input=[ChatMessageUser(content=[ContentText(text=_QUESTION), *parts])],
        target="States the CAGR as 7.2% within 0.1.",
        id=1,
    )


def _spec() -> TaskReplayCasesSpec:
    """A declaration whose seal nothing compares; capture reads only its writer options."""

    return TaskReplayCasesSpec(task="stand_in:task", case_count=1, case_digest=_UNSEALED)


def _input(sample: Sample) -> str:
    """The one Case input the importer captures for ``sample`` under Surge's ``generate()``."""

    task: Task = Task(dataset=MemoryDataset([sample]), solver=[generate()])
    return captured_case_records(task, _spec())[0]["case"]["input"]


def _refusal(sample: Sample) -> str:
    """The import's refusal for ``sample``, which must name the Case and never quote the PDF."""

    with pytest.raises(PictureCaseError) as caught:
        _input(sample)
    message: str = str(caught.value)
    assert message.startswith("case 1: ")
    assert _PDF_B64 not in message
    return message


@pytest.fixture
def replay_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """This import's fresh cache root, set the way the import child sets it."""

    cache: Path = tmp_path / "cache"
    monkeypatch.setenv(
        "INSPECT_EVALS_CACHE_DIR", replay_environment(cache, {})["INSPECT_EVALS_CACHE_DIR"]
    )
    return cache


def _pdf_file(cache: Path, data: bytes = _PDF) -> Path:
    """A PDF written into the replay cache, as the local Task's download leaves it."""

    path: Path = cache / "gdp_pdf" / "pdfs" / _PDF_NAME
    path.parent.mkdir(parents=True)
    path.write_bytes(data)
    return path


# ── what the importer writes ─────────────────────────────────────────────────


def test_surges_shape_is_sealed_as_a_v2_envelope_with_the_pdf_after_the_question(
    replay_cache: Path,
) -> None:
    # STORY: Surge's task names a downloaded file; the Case carries its bytes inline under the
    # file's own name, the name inspect's OpenAI provider sends (``FileFile(filename=…)``).
    case_input: str = _input(
        _gdp_pdf_sample(ContentDocument(document=str(_pdf_file(replay_cache))))
    )

    assert case_input == (
        '{"schema":"screamingface.candidate-input.v2","messages":[{"role":"user","content":['
        '{"type":"text","text":' + json.dumps(_QUESTION) + "},"
        '{"type":"file","file":{"file_data":"data:application/pdf;base64,' + _PDF_B64 + '",'
        '"filename":"' + _PDF_NAME + '"}}]}]}'
    )


def test_the_shared_parser_reads_the_sealed_pdf_case_back() -> None:
    # INVARIANT: a Case the importer writes is always one the connector and the scorer can open.
    case_input: str = _input(_gdp_pdf_sample(ContentDocument(document=_pdf_uri())))

    assert parse_candidate_input(case_input) == [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": _QUESTION},
                # WHY "document.pdf": the name inspect gives a data: document it was not told one.
                {"type": "file", "file": {"file_data": _pdf_uri(), "filename": "document.pdf"}},
            ],
        }
    ]


def test_the_case_digest_of_a_pdf_case_is_the_same_on_a_second_capture(
    replay_cache: Path,
) -> None:
    # INVARIANT: import seals the Cases from one run and refuses a second run that differs.
    sample: Sample = _gdp_pdf_sample(ContentDocument(document=str(_pdf_file(replay_cache))))
    task: Task = Task(dataset=MemoryDataset([sample]), solver=[generate()])

    assert case_digest(captured_case_records(task, _spec())) == case_digest(
        captured_case_records(task, _spec())
    )


def test_a_pdf_and_a_picture_keep_inspects_order() -> None:
    # STORY: some GDP.pdf tasks attach a picture beside the PDF (surge-ai/gdp-pdf ``dataset.py``).
    picture: ContentImage = ContentImage(image=f"data:image/png;base64,{_PNG_B64}")

    messages = parse_candidate_input(
        _input(_gdp_pdf_sample(ContentDocument(document=_pdf_uri()), picture))
    )

    assert messages is not None and len(messages) == 1
    content = messages[0]["content"]
    assert not isinstance(content, str)
    assert [part["type"] for part in content] == ["text", "file", "image_url"]


def test_a_pdf_counts_against_the_same_limit_of_20_as_a_picture() -> None:
    # INVARIANT: a sealed Case passes on every host. Bedrock and Vertex count a document block
    # toward the same 20-block threshold as a picture, so 19 pictures + 1 PDF is the most.
    picture: ContentImage = ContentImage(image=f"data:image/png;base64,{_PNG_B64}")
    pdf: ContentDocument = ContentDocument(document=_pdf_uri())

    case_input: str = _input(_gdp_pdf_sample(*[picture] * (MAX_PICTURES - 1), pdf))
    assert case_input.count('"type":"image_url"') == 19
    assert case_input.count('"type":"file"') == 1

    message: str = _refusal(_gdp_pdf_sample(*[picture] * MAX_PICTURES, pdf))

    assert message == "case 1: 21 pictures and PDFs; a Case carries at most 20"


def test_a_case_of_21_pdfs_is_refused() -> None:
    # WHY: the shared count is also the only bound on how many PDFs one Case carries.
    pdfs: list[ContentDocument] = [ContentDocument(document=_pdf_uri())] * (MAX_PICTURES + 1)

    assert _refusal(_gdp_pdf_sample(*pdfs)) == (
        "case 1: 21 pictures and PDFs; a Case carries at most 20"
    )


def test_a_pdf_asking_for_citations_is_refused() -> None:
    # WHY: inspect's ``citations=True`` makes Anthropic return citations on the document. The
    # envelope has no field for it, so sealing would send the Candidate a different request
    # than inspect does; the import refuses instead of dropping the flag.
    message: str = _refusal(_gdp_pdf_sample(ContentDocument(document=_pdf_uri(), citations=True)))

    assert message == "case 1: PDF 1 asks for citations; the envelope cannot carry them"


def test_a_pdf_not_asking_for_citations_is_sealed() -> None:
    # WHY: Surge's task builds ``ContentDocument(document=path)`` and leaves the flag False.
    case_input: str = _input(_gdp_pdf_sample(ContentDocument(document=_pdf_uri(), citations=False)))

    assert '"type":"file"' in case_input


def test_a_file_name_given_with_a_path_is_sealed_as_its_last_segment() -> None:
    # INVARIANT: a refusal or a Case never carries a path of the builder's disk.
    case_input: str = _input(
        _gdp_pdf_sample(
            ContentDocument(document=_pdf_uri(), filename="/Users/builder/private/report.pdf")
        )
    )

    assert '"filename":"report.pdf"' in case_input
    assert "builder" not in case_input


# ── the PDF's type comes from its bytes ──────────────────────────────────────


def test_bytes_that_are_no_pdf_are_refused_whatever_the_label_says() -> None:
    # WHY bytes, not the label: inspect guesses a document's type from its file name, and a
    # provider refuses a file whose bytes do not match the type it was sent under.
    message: str = _refusal(_gdp_pdf_sample(ContentDocument(document=_pdf_uri(_PNG))))

    assert message == "case 1: PDF 1 is not a PDF"


def test_a_pdf_labelled_as_something_else_is_written_as_application_pdf() -> None:
    case_input: str = _input(
        _gdp_pdf_sample(ContentDocument(document=_pdf_uri(mime="application/octet-stream")))
    )

    assert f'"file_data":"data:application/pdf;base64,{_PDF_B64}"' in case_input
    # WHY pinned: inspect names a data: document after its label, and the importer keeps
    # inspect's name; only the type the bytes are sent under is corrected.
    assert '"filename":"document.octet-stream"' in case_input


# ── where a PDF may come from ────────────────────────────────────────────────


def test_a_pdf_outside_the_replay_cache_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # INVARIANT: a file is read only from the import's own fresh cache, so a Case never carries
    # a file from the builder's disk.
    monkeypatch.setenv("INSPECT_EVALS_CACHE_DIR", str(tmp_path / "cache" / "inspect_evals"))
    elsewhere: Path = tmp_path / "home" / "secret.pdf"
    elsewhere.parent.mkdir(parents=True)
    elsewhere.write_bytes(_PDF)

    message: str = _refusal(_gdp_pdf_sample(ContentDocument(document=str(elsewhere))))

    assert message == "case 1: PDF 1 is a file outside the import's cache"


def test_a_pdf_by_url_is_refused_and_never_fetched() -> None:
    message: str = _refusal(
        _gdp_pdf_sample(ContentDocument(document="https://insecure-website.com/report.pdf"))
    )

    assert "PDF 1 is given by URL" in message
    assert "insecure-website.com" not in message


def test_a_pdf_in_a_system_message_is_refused() -> None:
    # WHY: Anthropic's OAuth route drops non-text parts from system messages, so the envelope
    # takes files in user messages only, as it takes pictures.
    sample: Sample = Sample(
        input=[
            ChatMessageSystem(content=[ContentDocument(document=_pdf_uri())]),
            ChatMessageUser(content=_QUESTION),
        ],
        target="States the CAGR as 7.2% within 0.1.",
        id=1,
    )

    assert "a PDF is in a system message" in _refusal(sample)


# ── the per-PDF floor (OME-1970, set here) ───────────────────────────────────
# STORY: OpenRouter picks the host for each call, and Bedrock refuses a PDF over about
# 20,000,000 bytes of base64 (a 15.0 MB file passed on 24 and 26 Nov, 15.01 MB was refused).
# GDP.pdf's 8 largest PDFs are over it as published (the largest 34,267,973 bytes on disk).


def test_a_pdf_at_the_floor_is_sealed_and_one_byte_over_is_refused() -> None:
    # WHY 15,000,000 bytes: base64 spends 4 letters per 3 bytes, so 15,000,000 → 20,000,000
    # exactly; one more byte starts a new group of 4, 20,000,004.
    case_input: str = _input(_gdp_pdf_sample(_pdf_of(15_000_000)))
    assert MAX_PDF_BASE64_BYTES < len(case_input) < MAX_CASE_BYTES

    message: str = _refusal(_gdp_pdf_sample(_pdf_of(15_000_001)))

    assert message == (
        "case 1: PDF 1 is 20,000,004 bytes as base64; a PDF carries at most 20,000,000"
    )


def test_gdp_pdfs_largest_pdf_as_published_is_refused() -> None:
    # STORY: 34,267,973 bytes on disk → 45,690,632 bytes of base64; it must be shrunk first.
    assert "PDF 1 is 45,690,632 bytes as base64" in _refusal(_gdp_pdf_sample(_pdf_of(34_267_973)))


def test_the_case_cap_still_applies_to_a_case_carrying_pdfs() -> None:
    # WHY two PDFs at the floor: each fits its own limit, and together they make 40,000,000
    # bytes of base64, past the Case's 28,000,000.
    message: str = _refusal(_gdp_pdf_sample(_pdf_of(15_000_000), _pdf_of(15_000_000)))

    assert message.startswith("case 1: the Case is ")
    assert message.endswith(f"the limit is {MAX_CASE_BYTES:,}")

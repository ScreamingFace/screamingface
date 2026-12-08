# pyright: reportMissingImports=false
# WHY file-level: the shrink and the local Task import pypdf, Pillow and inspect_ai, which the
# extra-less typecheck install lacks.
"""GDP.pdf's 8 oversized PDFs are sealed shrunk, and only those 8 (OME-1875, D7).

What these tests pin, and why:

- a task named in ``SHRUNK_TO_THE_PDF_FLOOR`` is sealed, through the importer's own capture,
  with its PDF shrunk under the floor, under its Hugging Face file name, and with a record of
  how in its Case metadata (the declared deviation); every other Case keeps its bytes;
- the list is checked, never trusted: an unlisted PDF over the floor, a listed one that fits,
  and a listed task whose file name changed each stop the build, naming the task;
- the Engine can still grade without the shrink's packages: importing the Task module never
  imports pypdf, which only the build-time ``benchmarks`` extra installs.

No network, no model: the dataset and the downloads are the three fixture rows of
``test_local_task_gdp_pdf`` with a stand-in photo PDF for one of them, and the floor is lowered
so that small photo is over it.
"""

from __future__ import annotations

import base64
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("pypdf")
pytest.importorskip("inspect_ai")

from pdf_shrink_helpers import b64_len, photo_with_smask_pdf  # noqa: E402
from test_local_task_gdp_pdf import _ROWS, _tiny_pdf  # noqa: E402

from screamingface_engine_inspect.capture import captured_case_records  # noqa: E402
from screamingface_engine_inspect.local_tasks.gdp_pdf import gdp_pdf as task_module  # noqa: E402
from screamingface_engine_inspect.prepare import TaskReplayCasesSpec  # noqa: E402
from screamingface_engine_inspect.task_replay import replay_environment  # noqa: E402

#: The fixture row whose PDF is the stand-in photo: the third, task e92d3194.
_SHRUNK_ROW: dict[str, Any] = _ROWS[2]
_SHRUNK_NAME: str = Path(_SHRUNK_ROW["pdf_path"]).name
#: The stand-in photo PDF (600 dpi, about 2.7 MB): a quarter of its base64 is the test's floor.
_PHOTO: bytes = photo_with_smask_pdf()
_FLOOR: int = b64_len(_PHOTO) // 4


@pytest.fixture
def photo_dataset(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The three fixture rows, the third's PDF the stand-in photo, written into this import's
    fresh cache as the real download would; the floor lowered so that photo is over it."""

    import datasets
    import huggingface_hub

    cache: Path = tmp_path / "cache"
    monkeypatch.setenv(
        "INSPECT_EVALS_CACHE_DIR", replay_environment(cache, {})["INSPECT_EVALS_CACHE_DIR"]
    )

    def fake_hf_hub_download(**kwargs: Any) -> str:
        path: Path = cache / "hf_hub" / "snapshots" / kwargs["revision"] / kwargs["filename"]
        path.parent.mkdir(parents=True, exist_ok=True)
        is_photo: bool = kwargs["filename"] == _SHRUNK_ROW["pdf_path"]
        path.write_bytes(_PHOTO if is_photo else _tiny_pdf(kwargs["filename"]))
        return str(path)

    monkeypatch.setattr(datasets, "load_dataset", lambda *_, **__: [dict(r) for r in _ROWS])
    monkeypatch.setattr(huggingface_hub, "hf_hub_download", fake_hf_hub_download)
    monkeypatch.setattr(task_module, "ROW_COUNT", len(_ROWS))
    monkeypatch.setattr(task_module, "MAX_PDF_BASE64_BYTES", _FLOOR)
    monkeypatch.setattr(
        task_module, "SHRUNK_TO_THE_PDF_FLOOR", {_SHRUNK_ROW["task_id"]: _SHRUNK_NAME}
    )
    return cache


def _sealed() -> list[dict[str, Any]]:
    """The Cases the importer's capture seals from the fixture rows, metadata kept."""

    spec: TaskReplayCasesSpec = TaskReplayCasesSpec(
        task="screamingface_engine_inspect.local_tasks.gdp_pdf.gdp_pdf:gdp_pdf",
        case_count=len(_ROWS),
        case_digest="0" * 64,
        keep_sample_metadata=True,
    )
    return captured_case_records(task_module.gdp_pdf(), spec)


def _sealed_pdf(record: dict[str, Any]) -> tuple[str, bytes]:
    """The file name and the bytes of the one PDF a sealed Case hands the Candidate."""

    content: list[dict[str, Any]] = json.loads(record["case"]["input"])["messages"][0]["content"]
    part: dict[str, Any] = next(item for item in content if item["type"] == "file")
    data: str = part["file"]["file_data"].partition(",")[2]
    return part["file"]["filename"], base64.b64decode(data, validate=True)


def test_a_listed_task_is_sealed_shrunk_under_its_name_with_the_deviation_recorded(
    photo_dataset: Path, no_network: None
) -> None:
    records: list[dict[str, Any]] = _sealed()
    name, sealed = _sealed_pdf(records[2])
    shrink: dict[str, Any] = records[2]["grading_material"]["metadata"][task_module.PDF_SHRINK_KEY]

    assert name == _SHRUNK_NAME
    assert sealed != _PHOTO and b64_len(sealed) <= _FLOOR
    assert sealed.startswith(b"%PDF-")
    assert shrink["original_bytes"] == len(_PHOTO)
    assert shrink["sealed_bytes"] == len(sealed)
    assert shrink["mode"] in ("strict", "recode")
    assert isinstance(shrink["dpi"], int) and isinstance(shrink["quality"], int)


def test_every_unlisted_case_keeps_the_datasets_own_bytes_and_no_record(
    photo_dataset: Path, no_network: None
) -> None:
    # INVARIANT: only the declared tasks change; 92 of GDP.pdf's 100 Cases carry its own bytes.
    for record, row in zip(_sealed()[:2], _ROWS[:2], strict=True):
        _, sealed = _sealed_pdf(record)

        assert sealed == _tiny_pdf(row["pdf_path"])
        assert task_module.PDF_SHRINK_KEY not in record["grading_material"]["metadata"]


def test_an_unlisted_pdf_over_the_floor_stops_the_build(
    photo_dataset: Path, monkeypatch: pytest.MonkeyPatch, no_network: None
) -> None:
    monkeypatch.setattr(task_module, "SHRUNK_TO_THE_PDF_FLOOR", {})

    with pytest.raises(task_module.GdpPdfRowError, match="not in SHRUNK_TO_THE_PDF_FLOOR"):
        task_module.load_samples()


def test_a_listed_pdf_that_already_fits_stops_the_build(
    photo_dataset: Path, monkeypatch: pytest.MonkeyPatch, no_network: None
) -> None:
    # WHY refused: shrinking a PDF that fits would change a Case for nothing.
    monkeypatch.setattr(task_module, "MAX_PDF_BASE64_BYTES", b64_len(_PHOTO))

    with pytest.raises(task_module.GdpPdfRowError, match="already fits the per-PDF floor"):
        task_module.load_samples()


def test_a_listed_task_whose_file_name_changed_stops_the_build(
    photo_dataset: Path, monkeypatch: pytest.MonkeyPatch, no_network: None
) -> None:
    monkeypatch.setattr(
        task_module, "SHRUNK_TO_THE_PDF_FLOOR", {_SHRUNK_ROW["task_id"]: "another.pdf"}
    )

    with pytest.raises(task_module.GdpPdfRowError, match="declares another.pdf"):
        task_module.load_samples()


def test_a_listed_task_no_row_matches_stops_the_build(
    photo_dataset: Path, monkeypatch: pytest.MonkeyPatch, no_network: None
) -> None:
    # WHY refused: after a dataset change a stale entry would otherwise stay in the list
    # forever, declaring a deviation no Case carries (review finding 2297-N4).
    monkeypatch.setattr(
        task_module,
        "SHRUNK_TO_THE_PDF_FLOOR",
        {_SHRUNK_ROW["task_id"]: _SHRUNK_NAME, "no-such-task": "gone.pdf"},
    )

    with pytest.raises(task_module.GdpPdfRowError, match="no-such-task"):
        task_module.load_samples()


def test_the_declared_list_is_gdp_pdfs_eight_oversized_tasks() -> None:
    # The 8 measured over 15,000,000 bytes of file on 18 Nov (OME-1875): one PDF each, unique.
    names: list[str] = list(task_module.SHRUNK_TO_THE_PDF_FLOOR.values())

    assert len(task_module.SHRUNK_TO_THE_PDF_FLOOR) == 8
    assert len(set(names)) == 8 and all(name.endswith(".pdf") for name in names)


def test_the_engine_grades_without_the_shrinks_packages() -> None:
    # WHY a child: the Engine image installs the `inspect` extra alone, so importing the Task
    # module to grade must never import pypdf; blocking it in a fresh process proves that.
    code: str = (
        "import sys\n"
        "for name in ('pypdf', 'pypdfium2'):\n"
        "    sys.modules[name] = None\n"
        "from screamingface_engine_inspect.local_tasks.gdp_pdf import gdp_pdf\n"
        "gdp_pdf.gdp_pdf_rubric('screamingface/judge')\n"
        "print('graded-without-pypdf')\n"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)

    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "graded-without-pypdf"

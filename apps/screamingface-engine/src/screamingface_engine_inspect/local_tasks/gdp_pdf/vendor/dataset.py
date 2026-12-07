"""COPIED third-party code: how Surge AI's GDP.pdf harness turns a task into a Sample.

Excerpted from surge-ai/gdp-pdf at commit 7a72a514a6ab19c90babb00adc817e4ae86b9c1b:
https://github.com/surge-ai/gdp-pdf/blob/7a72a514a6ab19c90babb00adc817e4ae86b9c1b/src/gdp_pdf/dataset.py#L31-L134

Licence: TBD. The repository is public but has no LICENSE file; copied pending Surge's answer
(owner decision 5 on OME-1875, 2 Dec 2026, kept on 7 Dec), as ``scorer.py`` beside this file.

Copied unchanged: ``_IMAGE_SUFFIXES`` and ``_RUBRIC_RE`` (L31-L33), ``_make_sample`` and
``_attachment_content`` (L59-L81), ``_rubrics_from_row`` (L126-L134). Ours: this docstring and
the import lines, which name only what those pieces use. Not copied, and why: ``load_samples``
and ``_samples_from_hf`` read the dataset with no revision and into a folder beside the repo
(``..gdp_pdf.load_samples`` pins the revision and reads into the importer's own cache), and
``_samples_from_task_pack`` reads Surge's offline YAML packs, which no Benchmark uses.
``tests/unit/inspect/test_local_task_gdp_pdf.py`` demands Surge's sha256 for each piece.
"""

from __future__ import annotations

import re
from pathlib import Path

from inspect_ai.dataset import Sample
from inspect_ai.model import (
    ChatMessageUser,
    ContentDocument,
    ContentImage,
    ContentText,
)

_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
# Matches the HF rubric columns, e.g. "rubric - 12. criterion".
_RUBRIC_RE = re.compile(r"rubric\s*-\s*(\d+)\.\s*criterion", re.IGNORECASE)


def _make_sample(
    task_id: str,
    prompt: str,
    attachments: list[Path],
    rubrics: list[dict[str, str]],
    metadata: dict | None = None,
) -> Sample:
    content = [ContentText(text=prompt)] + [
        _attachment_content(p) for p in attachments
    ]
    return Sample(
        id=str(task_id),
        input=[ChatMessageUser(content=content)],
        # The judge sees only the response and one criterion (never the prompt
        # or attachments); the plain prompt copy is kept for log inspection.
        metadata={"prompt": prompt, "rubrics": rubrics, **(metadata or {})},
    )


def _attachment_content(path: Path) -> ContentDocument | ContentImage:
    if path.suffix.lower() in _IMAGE_SUFFIXES:
        return ContentImage(image=str(path))
    return ContentDocument(document=str(path))


def _rubrics_from_row(row: dict) -> list[dict[str, str]]:
    """Collect non-empty `rubric - N. criterion` columns, ordered by N."""
    found: list[tuple[int, str]] = []
    for column, value in row.items():
        match = _RUBRIC_RE.fullmatch(str(column).strip())
        if match and value not in (None, ""):
            found.append((int(match.group(1)), str(value)))
    found.sort(key=lambda pair: pair[0])
    return [{"id": f"r{n}", "criterion": text} for n, text in found]

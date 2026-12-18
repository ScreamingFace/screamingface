"""The README "Similarity vote" section compiles and states its rules (ST-18, ST-S17).

FEATURE: an author copies the similarity vote example from the README. This test runs the first
python block of the section and compiles its recipe. The url4 must call the similarity route and
the embedding model that the README names. A second test checks that the section states the rules
that an author needs to choose a threshold and to avoid a refused setting.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from _combine_flow_fixtures import flow_operators

import screamingface as sf
from screamingface._evaluation.candidate import compile_candidate

_README = Path(__file__).resolve().parents[1] / "README.md"
_HEADING = "### Similarity vote"
_NEXT_HEADING = re.compile(r"^#{2,3} ", re.MULTILINE)
_CODE = re.compile(r"```python\n(.*?)\n```", re.DOTALL)


def _section() -> str:
    text = _README.read_text(encoding="utf-8")
    assert _HEADING in text, f"README.md has no {_HEADING!r} section"
    rest = text[text.index(_HEADING) + len(_HEADING) :]
    end = _NEXT_HEADING.search(rest)
    return rest if end is None else rest[: end.start()]


def _readme_recipe() -> Any:
    code = _CODE.search(_section())
    assert code is not None, "the Similarity vote section has no python code block"
    namespace: dict[str, Any] = {}
    exec(code.group(1), namespace)  # the README code is ours, and this is what an author runs
    return namespace["recipe"]


def test_st18_the_readme_example_compiles() -> None:
    recipe = _readme_recipe()
    assert isinstance(recipe, sf.Recipe)

    url4 = compile_candidate(recipe, operators=flow_operators()).url4

    assert "/ensemble/similarity/v1" in url4
    assert "similarity_mode@1" in url4
    assert "google/gemini-embedding-001" in url4


def test_st_s17_the_section_states_the_rules() -> None:
    section = _section()

    for phrase in (
        "threshold=",
        "no default",
        "google/gemini-embedding-001",
        'over="whole"',
        "weights=",
        "sf.Router",
        "similarity-vote-v1",
        "embedding_refused",
        "embedding_input_too_long",
        "similarity",
    ):
        assert phrase in section, f"the Similarity vote section does not state {phrase!r}"

"""The README part "Give a model the documents of a data source" runs offline and names its rules.

FEATURE: SyftHub sources in the recipes of the sf client
(docs/spec/2026-12-03-syfthub-search-route.md, D16 and D17; plan U11 and U15, DOC-2 and DOC-3).
An author copies a recipe from the README. This test runs each code block of the part in one
namespace, with ``sf.evaluate``, ``sf.connect`` and the test call of ``fetch()`` replaced by
recorders, so no request leaves. Then it compiles each recipe that the part assigns, and checks
that the compiled text calls the route.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from _combine_flow_fixtures import flow_operators

import screamingface as sf
from screamingface._engine import source_fetch
from screamingface._evaluation.candidate import compile_candidate
from screamingface._evaluation.policy import DEFAULT_QUERY_PROMPT

_README = Path(__file__).resolve().parents[1] / "README.md"
_HEADING = "### Give a model the documents of a data source"
_NEXT_HEADING = re.compile(r"^#{2,3} ", re.MULTILINE)
_CODE = re.compile(r"```python\n(.*?)\n```", re.DOTALL)
_DOCUMENTS = "[1] (nasa/news) Example"
#: The compiled call that the part shows, and the recipe of the part that has it.
_SHOWN_CALL = "source_1:0.0:/syfthub?limit=5&q=(nasa/news)!'$model_1'"
_SHOWN_RECIPE = "answer"


def _section() -> str:
    text = _README.read_text(encoding="utf-8")
    assert _HEADING in text, f"README.md has no {_HEADING!r} part"
    rest = text[text.index(_HEADING) + len(_HEADING) :]
    end = _NEXT_HEADING.search(rest)
    return rest if end is None else rest[: end.start()]


def _run_blocks(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[dict[str, Any], list[Any], list[Any], list[Any]]:
    """Run each block of the part in order, in one namespace; give it and the three recorders."""

    evaluations: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    fetches: list[tuple[Any, dict[str, Any]]] = []
    connects: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    def connect(*args: Any, **kwargs: Any) -> None:
        connects.append((args, kwargs))

    def evaluate(*args: Any, **kwargs: Any) -> None:
        evaluations.append((args, kwargs))

    def fetch(source: Any, **kwargs: Any) -> str:
        fetches.append((source, kwargs))
        return _DOCUMENTS

    monkeypatch.setattr(sf, "evaluate", evaluate)
    monkeypatch.setattr(sf, "connect", connect)
    # WHY the module attribute: DataSource.fetch imports this module lazily, so the patch
    # reaches it.
    monkeypatch.setattr(source_fetch, "fetch", fetch)
    blocks = _CODE.findall(_section())
    namespace: dict[str, Any] = {}
    for block in blocks:
        exec(compile(block, "README.md", "exec"), namespace)  # the README code is ours
    return namespace, evaluations, fetches, connects


def test_the_readme_has_the_source_part() -> None:
    assert _README.read_text(encoding="utf-8").count(_HEADING) == 1


def test_each_code_block_of_the_part_runs_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    assert len(_CODE.findall(_section())) == 3

    _namespace, evaluations, fetches, connects = _run_blocks(monkeypatch)

    assert connects, "a block of the part must call sf.connect"
    for args, kwargs in connects:
        assert args == ("syfthub",)
        assert isinstance(kwargs["api_key"], str)
    assert evaluations, "a block of the part must call sf.evaluate"
    for _args, kwargs in evaluations:
        assert not any(k.startswith("source") for k in kwargs)
    assert len(fetches) == 1
    source, kwargs = fetches[0]
    assert isinstance(source, sf.DataSource)
    assert kwargs == {}


def test_each_recipe_of_the_part_compiles_to_a_source_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    namespace, _evaluations, _fetches, _connects = _run_blocks(monkeypatch)

    query_models = [
        value.query
        for value in namespace.values()
        if isinstance(value, sf.DataSource) and isinstance(value.query, sf.Model)
    ]
    recipes = {
        name: value
        for name, value in namespace.items()
        if isinstance(value, sf.Recipe)
        and not isinstance(value, sf.DataSource)
        and not any(value is model for model in query_models)
    }
    assert recipes, "the part must assign at least one recipe"
    assert "rewrite" not in recipes
    expected = {"answer", "answer_with_sources", "two_sources", "search_then_answer", "two_readers"}
    assert expected <= set(recipes)
    for name, recipe in recipes.items():
        url4 = compile_candidate(recipe, operators=flow_operators()).url4
        assert "/syfthub?limit=" in url4, name


def test_the_compiled_text_that_the_part_shows_is_real(monkeypatch: pytest.MonkeyPatch) -> None:
    section = _section()
    assert _SHOWN_CALL in section
    assert f"`{_SHOWN_RECIPE}`" in section

    namespace, _evaluations, _fetches, _connects = _run_blocks(monkeypatch)
    url4 = compile_candidate(namespace[_SHOWN_RECIPE], operators=flow_operators()).url4

    assert _SHOWN_CALL in url4


def test_the_part_names_the_rules() -> None:
    section = _section()
    for phrase in (
        'sf.connect("syfthub", api_key=',
        "SCREAMINGFACE_SYFTHUB_HOST",
        "URL4-Auth-Token",
        "syfthub-source-v1",
        "sf.REQUEST",
        "context=",
        "capture=True",
        "for tests only",
        "EngineCapabilityError",
        'sf.disconnect("syfthub")',
        "The token lasts for the session",
        "query model",
        "gets only the documents",
        "quorum",
        "two Hub calls",
        "No call takes the token as a keyword",
    ):
        assert phrase in section, phrase


def test_the_part_names_no_ticket_and_no_secret_claim() -> None:
    section = _section()
    assert re.search(r"\b(OME-\d+|PD\d+|SE-\d+|SV-\d+|SB-\d+|DOC-\d+|U\d+)\b", section) is None
    lowered = section.lower()
    assert "encrypt" not in lowered
    assert "sealed" not in lowered


def test_the_first_example_is_the_main_form(monkeypatch: pytest.MonkeyPatch) -> None:
    blocks = _CODE.findall(_section())
    for phrase in (
        'sf.connect("syfthub", api_key=',
        "query=rewrite",
        "query=sf.REQUEST",
        "context=[news, esa]",
        "sf.evaluate(",
    ):
        assert phrase in blocks[0], phrase
    assert "sf.Fanout(" not in blocks[0]
    assert "sf.Fanout(" in blocks[1]

    namespace, _evaluations, _fetches, _connects = _run_blocks(monkeypatch)
    assert namespace["news"].query is namespace["rewrite"]
    assert namespace["esa"].query is sf.REQUEST
    assert namespace["answer"].context == (namespace["news"], namespace["esa"])


def _hub_calls(recipe: Any) -> int:
    url4 = compile_candidate(recipe, operators=flow_operators()).url4
    return len(set(re.findall(r"source_\d+:0\.0:/syfthub", url4)))


def test_the_quorum_exception_of_the_part_is_real(monkeypatch: pytest.MonkeyPatch) -> None:
    """The part states the exception for a quorum, an optional member and a Gate member, and the
    compiled text agrees."""
    namespace, _evaluations, _fetches, _connects = _run_blocks(monkeypatch)
    nasa = namespace["nasa"]
    strong = namespace["strong"]
    fast = namespace["fast"]

    assert _hub_calls(namespace["two_readers"]) == 1
    with_quorum = sf.Fanout(
        [sf.Model(fast, context=[nasa]), sf.Model(strong, context=[nasa])], quorum=1
    ) >> sf.Synthesize(strong)
    assert _hub_calls(with_quorum) == 2
    with_optional = sf.Fanout(
        [sf.Model(fast, context=[nasa]), sf.Model(strong, context=[nasa], optional=True)]
    ) >> sf.Synthesize(strong)
    assert _hub_calls(with_optional) == 2
    skip = sf.Gate(when=sf.label(sf.RegexClassifier([("x", "x")])) == "x", then=fast)
    with_gate = sf.Fanout(
        [skip, sf.Model(fast, context=[nasa]), sf.Model(strong, context=[nasa])]
    ) >> sf.Synthesize(strong)
    assert _hub_calls(with_gate) == 2


def test_the_part_shows_the_default_prompt_of_a_query_model() -> None:
    assert DEFAULT_QUERY_PROMPT in " ".join(_section().split())

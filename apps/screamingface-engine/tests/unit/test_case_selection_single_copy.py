"""A Case id list is written one time in the recipe (OME-2214).

FEATURE (OME-2214): a ``cases=`` run on a long id list. The list used to ride the recipe three
times (the Cases step, the early-result intent, the aggregate intent), 21 to 24 URL bytes for each
id, so 1,000 ids could not fit the 16,384-byte limit of ``GET /?q=``. Now the list is one named
source, ``case_selection``, and the three steps refer to it as ``$case_selection``.
STORY: as a researcher I run my 1,000 held-out Cases, and the recipe still fits in a URL.

INVARIANT: the Cases route, the early-result route and the aggregate route receive the same
intent text as before the change, so no handler and no parser moves.
INVARIANT: a selection of Cases 1 to N is written as the count, with no binding, so a
``limit=N`` recipe keeps its bytes.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

import httpx
import pytest

from screamingface_engine.benchmarks.case_selection import cases_handler
from screamingface_engine.benchmarks.definition import candidate, link_candidate
from screamingface_engine.benchmarks.medxpert.definition import MEDXPERT
from screamingface_engine.benchmarks.protocol import (
    CASE_SELECTION_BINDING,
    build_evaluation_protocol,
    early_result,
    selection_text,
)
from screamingface_engine.benchmarks.selection import MAX_SELECTED_CASE_IDS, CaseSelection
from url4 import Node, RelExpr, Text, render
from url4.peer.server import Request, Url4Node

# Example: the researcher's dev set is Cases 3, 17 and 42 of a 50-Case Benchmark.
_IDS: CaseSelection = CaseSelection.of([3, 17, 42])
_ROWS: list[dict[str, Any]] = [
    {"id": index, "case_id": f"c{index}", "input": f"question {index}"} for index in range(1, 51)
]

# WHY stored copies: these are the recipes the code rendered at base commit 25a5df4b7, before
# this change. They are the "bytes" the two invariants speak of.
_BASE_COUNT_RECIPE = (
    "(case_evaluations:0.0:(selected_case_evaluations:0.0:/cases()!'3'*(evaluated:0.0"
    ":(execution:0.0:(candidate_invocation:0.0:/benchmarks/candidate?web_search=false"
    "&q=($item.input)!'$candidate')!'$candidate_invocation', graded:0.0:/aggregate/ca"
    "se-result($execution)!'$index:3')!'$graded')!'$evaluated';iteration.concurrency="
    "1;iteration.slice=0:3)!'$selected_case_evaluations', result:0.0:/aggregate($case"
    "_evaluations)!'aggregate:3')!'$result'"
)
_BASE_ID_LIST_RECIPE = (
    "(case_evaluations:0.0:(selected_case_evaluations:0.0:/cases()!'[3,17,42]'*(evalu"
    "ated:0.0:(execution:0.0:(candidate_invocation:0.0:/benchmarks/candidate?web_sear"
    "ch=false&q=($item.input)!'$candidate')!'$candidate_invocation', graded:0.0:/aggr"
    "egate/case-result($execution)!'$index:[3,17,42]')!'$graded')!'$evaluated';iterat"
    "ion.concurrency=1;iteration.slice=0:3)!'$selected_case_evaluations', result:0.0:"
    "/aggregate($case_evaluations)!'aggregate:[3,17,42]')!'$result'"
)
_BASE_MEDXPERT_COUNT_SHA256 = "bcfc7218f51d25c6badbc5cd0dac13f867e4d5e680357ab4bd07c33ab7f05506"
_BASE_MEDXPERT_FULL_SHA256 = "98d5ff5a8622b9efaf1697341c1661afff1f5dfba1b230987e1257bb9e8659fb"

#: The limit of a ``GET /?q=`` target (``rest.routes.MAX_ROOT_TARGET_BYTES``).
_URL_LIMIT_BYTES = 16_384


def _protocol(selected: int | CaseSelection, case_evaluation: Node | None = None) -> str:
    """The minimal recipe: one step per Case with its early result, then the aggregate."""

    evaluation: Node = case_evaluation or candidate("$item.input", web_search=False)
    return render(
        build_evaluation_protocol(
            cases_route="/cases",
            case_evaluation=early_result(
                evaluation, aggregate_route="/aggregate", selected_case_count=selected
            ),
            selected_case_count=selected,
            available_case_count=50,
            aggregate_route="/aggregate",
        )
    )


def _three_copies(recipe: str) -> str:
    """The same recipe in the shape before the change: no binding, the list in each intent."""

    binding: str = f"{CASE_SELECTION_BINDING}:0.0:'{_IDS}', "
    assert binding in recipe
    return recipe.replace(binding, "").replace(f"${CASE_SELECTION_BINDING}", str(_IDS))


def _target_bytes(recipe: str) -> int:
    """The size of the ``GET /?q=`` target, encoded as the Client encodes it."""

    return len("/?" + str(httpx.QueryParams({"q": recipe})))


# ── the text each writer uses ───────────────────────────────────────────────


def test_a_count_is_written_as_itself_and_a_list_as_the_reference() -> None:
    assert selection_text(CaseSelection.first(3)) == "3"
    assert selection_text(CaseSelection.of([1, 2, 3])) == "3"
    assert selection_text(_IDS) == "$case_selection"
    # WHY [3] is a list: ``3`` means Cases 1 to 3, ``[3]`` means Case 3 only.
    assert selection_text(CaseSelection.of([3])) == "$case_selection"


# ── the recipe ──────────────────────────────────────────────────────────────


def test_an_id_list_is_written_one_time_and_referred_to_three_times() -> None:
    recipe: str = _protocol(_IDS)

    assert recipe.count("[3,17,42]") == 1
    assert recipe.startswith("(case_selection:0.0:'[3,17,42]', ")
    assert "/cases()!'$case_selection'" in recipe
    assert "!'$index:$case_selection'" in recipe
    assert "!'aggregate:$case_selection'" in recipe
    # url4 slices the 3 served rows, never the first 42.
    assert ";iteration.slice=0:3)" in recipe


def test_the_recipe_differs_from_the_old_shape_only_by_the_binding() -> None:
    # INVARIANT: with the reference put back, the recipe is the one the base commit rendered.
    assert _three_copies(_protocol(_IDS)) == _BASE_ID_LIST_RECIPE


def test_a_count_recipe_keeps_its_bytes() -> None:
    assert _protocol(3) == _BASE_COUNT_RECIPE
    assert _protocol(CaseSelection.of([1, 2, 3])) == _BASE_COUNT_RECIPE
    assert CASE_SELECTION_BINDING not in _protocol(3)


def test_medxpert_writes_an_id_list_one_time() -> None:
    recipe: str = render(MEDXPERT.protocol(_IDS))

    assert recipe.count("[3,17,42]") == 1
    assert "!'aggregate:$case_selection'" in recipe
    assert "!'$index:$case_selection'" in recipe


def test_medxpert_count_recipes_keep_their_bytes() -> None:
    def sha(text: str) -> str:
        return hashlib.sha256(text.encode()).hexdigest()

    assert sha(render(MEDXPERT.protocol(3))) == _BASE_MEDXPERT_COUNT_SHA256
    assert sha(str(MEDXPERT.resource()["url4"])) == _BASE_MEDXPERT_FULL_SHA256


# ── what the routes receive ─────────────────────────────────────────────────


async def _intents(recipe: str) -> tuple[list[tuple[str, str]], list[str]]:
    """Run ``recipe`` on a node; return each (route, intent) received and the inputs served."""

    seen: list[tuple[str, str]] = []
    served: list[str] = []
    node = Url4Node("single-copy")
    real_cases = cases_handler(lambda: json.dumps(_ROWS))

    @node.endpoint("/cases")
    def cases(request: Request) -> Any:
        seen.append(("/cases", request.intent))
        return real_cases(request)

    @node.endpoint("/step")
    def step(request: Request) -> str:
        served.append(request.context)
        return "done"

    @node.endpoint("/aggregate/case-result")
    def case_result(request: Request) -> str:
        seen.append(("/aggregate/case-result", request.intent))
        return "graded"

    @node.endpoint("/aggregate")
    def aggregate(request: Request) -> str:
        seen.append(("/aggregate", request.intent))
        return "{}"

    try:
        await node.evaluate(recipe)
    finally:
        await node.aclose()
    return seen, served


_STEP: Node = RelExpr(path="/step", context="$item.input", intent=Text("go"))
_EXPECTED_INTENTS: list[tuple[str, str]] = [
    ("/cases", "[3,17,42]"),
    ("/aggregate/case-result", "0:[3,17,42]"),
    ("/aggregate/case-result", "1:[3,17,42]"),
    ("/aggregate/case-result", "2:[3,17,42]"),
    ("/aggregate", "aggregate:[3,17,42]"),
]


@pytest.mark.asyncio
async def test_the_three_routes_receive_the_same_text_as_before() -> None:
    seen, served = await _intents(_protocol(_IDS, _STEP))

    assert seen == _EXPECTED_INTENTS
    # The real Cases route served the selected rows, in order.
    assert served == ["question 3", "question 17", "question 42"]


@pytest.mark.asyncio
async def test_a_recipe_with_three_copies_still_runs_the_same_way() -> None:
    # WHY: a recipe stored before the change (a Run's start, a replay) keeps this shape.
    seen, served = await _intents(_three_copies(_protocol(_IDS, _STEP)))

    assert seen == _EXPECTED_INTENTS
    assert served == ["question 3", "question 17", "question 42"]


# ── the URL limit ───────────────────────────────────────────────────────────


def test_a_thousand_five_digit_ids_fit_the_url_limit() -> None:
    ids: CaseSelection = CaseSelection.of(range(10_000, 12_000, 2))
    assert ids.count == MAX_SELECTED_CASE_IDS
    protocol: Node = build_evaluation_protocol(
        cases_route="/cases",
        case_evaluation=early_result(
            candidate("$item.input", web_search=False),
            aggregate_route="/aggregate",
            selected_case_count=ids,
        ),
        selected_case_count=ids,
        available_case_count=99_999,
        aggregate_route="/aggregate",
    )

    # Example: a Candidate recipe of 3,000 bytes, larger than the usual ensemble.
    assert _target_bytes(link_candidate("c" * 3_000, protocol)) < _URL_LIMIT_BYTES


def test_a_thousand_ids_on_medxpert_fit_the_url_limit() -> None:
    ids: CaseSelection = CaseSelection.of(range(1_001, 2_001))
    recipe: str = str(MEDXPERT.resource(cases=ids)["url4"])

    assert _target_bytes(link_candidate("c" * 3_000, recipe)) < _URL_LIMIT_BYTES

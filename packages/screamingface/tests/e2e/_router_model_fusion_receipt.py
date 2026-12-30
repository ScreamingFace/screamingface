"""The recipes and the stored evidence of the Router-and-Model Fusion checks (not a test module).

One evaluation leaves three records: the Engine's Run, the result bytes the Engine keeps for each
Candidate, and the report the Client saves. ``evaluate`` reads the first two from the Engine
without the Client's decoder; ``cold_report`` reads the third from the disk.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
from _multi_router_benchmark import BENCHMARK_ID
from _multi_router_engine import ENGINE_URL, Stack
from _multi_router_gateway import MODELS, WRITER, FakeGateway

import screamingface as sf

CLASSIFIER = "acme/classifier"
#: The Router's candidate label -> its Model.
CANDIDATES: dict[str, str] = dict(zip(("first", "second", "third"), MODELS[:3], strict=True))
#: The ordinary Model beside the Router. It is no candidate of the Router.
MEMBER = MODELS[5]
#: The Router's three candidates take ``op_model_1`` to ``op_model_3``.
MEMBER_OPERATION = "op_model_4"


def router() -> sf.Router:
    return sf.Router(
        classifier=sf.ScoringClassifier(CLASSIFIER),
        policy=sf.RoutingPolicy(match="best"),
        select="one",
        candidates={label: {"model": model} for label, model in CANDIDATES.items()},
        name="alone",
    )


def fusion() -> sf.Recipe:
    return sf.Fusion([router(), MEMBER], synthesizer=WRITER, name="fused")


def gateway_choosing(label: str) -> FakeGateway:
    """A Gateway whose classifier scores ``label`` highest."""

    return FakeGateway(
        scores={CLASSIFIER: {item: 0.8 if item == label else 0.1 for item in CANDIDATES}}
    )


@dataclass(frozen=True)
class Stored:
    """What the Engine kept of one evaluation, and the report the Client returned for it."""

    live: sf.Report
    #: The answer of ``GET /runs/{id}``.
    run: Mapping[str, Any]
    #: The result bytes the Engine serves for each Candidate, in the Run's order.
    results: tuple[bytes, ...]

    @property
    def run_id(self) -> str:
        return self.run["id"]

    def reference(self, index: int) -> Mapping[str, Any]:
        """The size and the digest the Run records for Candidate ``index``'s result."""

        return self.run["candidates"][index]["record"]["result"]


def evaluate(stack: Stack, recipes: Sequence[sf.Recipe]) -> Stored:
    """Evaluate ``recipes`` in one Run and read what the Engine stored of it."""

    live = stack.client.evaluate(recipes, benchmark=BENCHMARK_ID, progress=False)
    assert live.run_id is not None
    run = stack.engine_run(live.run_id)
    with httpx.Client(base_url=ENGINE_URL) as reader:
        answers = [
            reader.get(f"/runs/{live.run_id}/candidates/{index}/result")
            for index in range(len(recipes))
        ]
    assert [answer.status_code for answer in answers] == [200] * len(recipes)
    return Stored(live, run, tuple(answer.content for answer in answers))


def cold_report(stored: Stored, directory: Path) -> sf.Report:
    """The saved report, read by the Run's ID once the Engine and the Client are closed.

    ``directory`` receives the Run and the report as JSON; ``--basetemp`` keeps them.
    """

    report = sf.reports.get(stored.run_id)
    (directory / "engine-run.json").write_text(json.dumps(stored.run, indent=2), "utf-8")
    for index, result in enumerate(stored.results):
        (directory / f"engine-result-{index}.json").write_bytes(result)
    report.export(directory / "saved-report.json")
    return report


def saved_digests() -> set[str]:
    """The SHA-256 of every result file the Client saved."""

    [entry] = sf.reports.list()
    return {
        hashlib.sha256(path.read_bytes()).hexdigest()
        for path in entry.directory.glob("*/result.json")
    }


def raw_outputs(result: bytes) -> dict[str, str | None]:
    """Operation ID -> output in the one Case of ``result``, read without the Client's decoder."""

    [case] = json.loads(result)["cases"]
    return {row["operation_id"]: row["output"] for row in case["operations"]}


def outputs(case: sf.CaseResult) -> dict[str, str | None]:
    return {operation.operation_id: operation.output for operation in case.operations or ()}


def decision(case: sf.CaseResult) -> Mapping[str, Any]:
    """The record of the one Router in ``case``, which its JOIN operation alone holds."""

    [(operation_id, record)] = [
        (operation.operation_id, operation.router)
        for operation in case.operations or ()
        if operation.router is not None
    ]
    assert operation_id == "op_router_1"
    return record

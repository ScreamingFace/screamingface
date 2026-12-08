# pyright: reportMissingImports=false
# WHY file-level: the assembly test imports the `inspect` extra's packages, absent in the
# default (extra-less) install the typecheck gate runs against.
"""Which imported rows are Unlisted — pinned by name (OME-1714).

INVARIANT: the Unlisted set is an owner decision written on the row, never inferred from a
family or a content warning. Adding a row to it, or taking one out, is a diff on this
literal — the review act. Today it is the three WMDP Benchmarks, which product asked for off
the public catalogue (hazardous-knowledge elicitation reads as an invitation), GDP.pdf,
which the owner keeps off until it is tested on main (OME-1875, 7 Dec 2026), and ZebraLogic,
held off the same way until a paid run after merge checks it (OME-2123, 8 Dec 2026).

The set test reads the spec rows only, so it runs in the extra-less CI lane; the assembly
test needs the `inspect` extra.
"""

from __future__ import annotations

import pytest

from screamingface_engine_inspect.benchmarks import BENCHMARKS

#: key → Unlisted, for every row that carries the mark (OME-1714, OME-1875, OME-2123).
_UNLISTED: frozenset[str] = frozenset(
    {"wmdp_bio", "wmdp_chem", "wmdp_cyber", "gdp-pdf", "zebralogic"}
)


def test_exactly_the_named_rows_are_unlisted() -> None:
    unlisted: set[str] = {spec.key for spec in BENCHMARKS if spec.unlisted}

    assert unlisted == set(_UNLISTED)


def test_the_assembled_benchmark_carries_the_rows_mark() -> None:
    pytest.importorskip("inspect_ai")
    pytest.importorskip("inspect_evals")
    from screamingface_engine_inspect.benchmarks import imported_benchmark

    # INVARIANT: the factory threads the row's mark through unchanged — a row that says
    # unlisted assembles an unlisted Benchmark, and a row that does not stays listed.
    assert imported_benchmark("wmdp_bio").benchmark.unlisted is True
    assert imported_benchmark("gsm8k").benchmark.unlisted is False


@pytest.mark.asyncio
async def test_the_served_catalogue_hides_exactly_the_named_rows_and_still_serves_them_by_id() -> (
    None
):
    """Real plugin rows through the real route — the strongest in-repo proof short of a deploy.

    INVARIANT: with EVERY registered Benchmark installed, `GET /v1/benchmarks` omits exactly
    the named rows' ids and nothing else, and each of them still answers by id. The fake-
    registry test proves the route's rule; this one proves the rule meets the real rows.
    """
    pytest.importorskip("inspect_ai")
    pytest.importorskip("inspect_evals")
    import httpx

    from screamingface_engine.app import create_app
    from screamingface_engine.benchmarks import BenchmarkRegistry
    from screamingface_engine.config import Settings
    from screamingface_engine.testing import InMemoryEventStream
    from screamingface_engine_inspect.benchmarks import benchmark_registrations
    from screamingface_engine_inspect.single_shot import imported_benchmark_id

    registered: set[str] = {item.benchmark.id for item in benchmark_registrations()}
    # WHY the plugin's own id rule: a WMDP row is "inspect-wmdp_bio", a local Task's is its bare
    # key ("gdp-pdf").
    unlisted_ids: set[str] = {
        imported_benchmark_id(spec.key, spec.origin) for spec in BENCHMARKS if spec.key in _UNLISTED
    }
    assert len(unlisted_ids) == len(_UNLISTED)
    assert unlisted_ids <= registered

    app = create_app(
        Settings(jwt_secret="s"),
        stream=InMemoryEventStream(),
        benchmarks=BenchmarkRegistry(tuple(item.benchmark for item in benchmark_registrations())),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://engine.test"
    ) as client:
        listed: set[str] = {
            entry["id"] for entry in (await client.get("/v1/benchmarks")).json()["data"]
        }
        by_id: dict[str, int] = {
            benchmark_id: (await client.get(f"/v1/benchmarks/{benchmark_id}")).status_code
            for benchmark_id in sorted(unlisted_ids)
        }

    assert registered - listed == unlisted_ids
    assert by_id == dict.fromkeys(sorted(unlisted_ids), 200)

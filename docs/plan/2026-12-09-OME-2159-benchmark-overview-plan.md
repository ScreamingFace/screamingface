# Benchmark Overview: implementation plan

Spec: `docs/spec/2026-12-09-OME-2159-benchmark-overview-spec.md`.

| Step | Files | Verify |
|---|---|---|
| 1. Overview type and limits | `apps/screamingface-engine/src/screamingface_engine/benchmarks/overview.py` | `tests/unit/test_benchmark_overview.py`: limits refused at construction |
| 2. Serve it in the catalogue | `benchmarks/definition.py` (`Benchmark.overview`, present-only in the catalogue entry) | no key when unset; detail resource equals the listing |
| 3. Rows declare one; answer format derived | `screamingface_engine_inspect/overviews.py`, `benchmarks.py`, `single_shot.py` | `tests/unit/inspect/test_benchmark_overviews.py`: numbers match the description; fingerprint and revision unchanged |
| 4. Scoreboard stores and serves it | `scores/schemas.py`, `scores/models/benchmark.py`, `scores/store.py`, `seed.py`, migration `0029_benchmark_overview.py` | `tests/unit/test_benchmark_overview_seed.py`, `tests/unit/test_migration_0029_benchmark_overview.py` |
| 5. Local seed carries it | `packages/screamingface/src/screamingface/_runtime/bootstrap.py` | `packages/screamingface/tests/test_runtime_cli.py` |
| 6. Page model | `apps/scoreboard/portal/leaderboard-logic.js` (`overviewModel`) | `tests/portal/benchmark-overview.test.js`, rule tests |
| 7. Page drawing | `portal/benchmark.js`, `portal/benchmark.html`, `portal/portal.css` | same file, page-wiring tests behind a fake DOM; `tests/unit/test_portal_static.py` |
| 8. Name the new Node test in CI | `.github/workflows/scoreboard-tests.yml`, the scoreboard card | the workflow runs it |
| 9. Docs | Engine and SDK changelogs, `CONTEXT.md`, the imported-Benchmark guide | read-through |

Edge cases: an overview with a hand-written answer format is refused at assembly; a stored block
of the wrong shape never breaks the API; a revision switch from a Benchmark with an overview to
one without leaves nothing behind on the page.

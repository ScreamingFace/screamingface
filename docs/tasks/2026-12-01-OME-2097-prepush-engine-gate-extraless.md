---
id: OME-2097
linear_url: https://linear.app/openmined/issue/OME-2097/keep-the-engines-pre-push-gates-extra-less-when-the-sdk-gate-runs
status: Done
type: task
priority: medium
labels: [bug, repo-dev-processes, agentic, autonomous, task]
parent: OME-1318
created: 2026-12-01
closed: 2026-12-01
---

# Keep the Engine's pre-push gates extra-less when the SDK gate runs first

A branch that changed both the SDK and the Engine could not push. The SDK's plain test run
includes `test_local_provider_discovery_reaches_a_real_fusion_benchmark`, which has no e2e gate
and syncs the Engine's own `.venv` with the `inspect` extra to boot an Engine; the Engine stage
that runs next then failed pyright with 17 errors in untouched `tests/unit/inspect/*` files. The
Engine's pyright and pytest gates now run with `uv run --isolated --frozen`, a throwaway
environment built from `uv.lock` with no extras, so they judge the code the way CI does whatever
the developer's venv holds. About 1.2 s more per Engine push.

The SDK test that rewrites the Engine venv is not changed here; fixing it needs an owner choice
(an e2e gate on the test, or a harness that syncs into its own environment).

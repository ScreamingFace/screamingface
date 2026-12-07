---
id: OME-2103
linear_url: https://linear.app/openmined/issue/OME-2103/the-engines-inspect-test-lane-passes-ci-even-when-its-tests-fail
status: done
type: bug
priority: none
labels: [bug, screamingface-engine, agentic]
parent: none
created: 2026-12-02
closed: 2026-12-02
---

# The Engine's inspect test lane passes CI even when its tests fail

The Engine CI's inspect lane ran `uv run --extra inspect pytest -q -rs tests/unit/inspect | tee
inspect.txt`. GitHub runs a `run:` step as `bash -e` without `pipefail`, so the step's exit code
was `tee`'s 0 and failing tests never failed the lane (since 22 Sep). It hid two EnigmaEval
failures that reached main on 13 Nov: the row had no answer format, and its page said "No mid-run
check surface." though EnigmaEval offers no Draft Feedback.

The fix sets `pipefail` in that step and in the real-NATS conformance step that pipes pytest into
`tee` the same way, gives EnigmaEval's page its answer format and drops the retired sentence (no
Case, Case Digest, fingerprint or published revision moves), and adds
`tests/unit/test_workflow_test_pipes_pipefail.py`, which refuses any workflow step that pipes a
test run, or pipes into `tee`, without `pipefail`.

Ledger: `docs/work/2026-12-02-inspect-lane-pipefail.md`.
Branch: `OME-2103-inspect-lane-pipefail`.

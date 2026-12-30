---
id: OME-2235
linear_url: https://linear.app/openmined/issue/OME-2235/use-run-root-source-on-app-written-prepared-terminals
status: In Progress
type: task
priority: high
labels: [screamingface-engine, bug]
parent: OME-1306
created: 2026-12-23
closed:
---

# Use run root source on App-written prepared terminals

Switch `QueueJobRunner.append_prepared_terminal` in `screamingface-engine` from
`source_for(topic)` to `source_for(topic, RUN_ROOT_NODE)` so App-written prepared terminals
(outcome writer, client stop, orphan reaper, queue failure writer, lost settlement sweep, and
repair sweep) match the run root node bound by clients since OME-1607 (including the Studio run
reader):

- `apps/screamingface-engine/src/screamingface_engine/adapters/queue_runner.py`: update
  `append_prepared_terminal` source to `source_for(topic, RUN_ROOT_NODE)` with import and `WHY`
  comment; leave event type, subject, time, sequence handling, data, and ordinary transport
  frames unchanged.
- Add `apps/screamingface-engine/tests/unit/test_prepared_terminal_root_source.py` (offline) and
  `apps/screamingface-engine/tests/unit/test_prepared_terminal_root_source_chain.py` (live PG16
  and NATS JetStream).
- Update the expected source and `RUN_ROOT_NODE` import in the three existing prepared terminal
  tests with exact-blob owner approval in `.claude/test-change-approvals/OME-2235.json`:
  - `apps/screamingface-engine/tests/unit/test_prepared_stops.py`
  - `apps/screamingface-engine/tests/unit/test_prepared_get_sweep_stream.py`
  - `apps/screamingface-engine/tests/unit/test_prepared_get_full_chain.py`
- Zero DDL or migration changes (`0001..0007` frozen); `URL4_CLOUD_ADVERTISED_CAPABILITIES`
  remains `[]`.

Ledger: `docs/work/2026-12-23-OME-2235-engine-prepared-terminal-root-source.md`.
Branch: `OME-2235-engine-prepared-terminal-root-source`.

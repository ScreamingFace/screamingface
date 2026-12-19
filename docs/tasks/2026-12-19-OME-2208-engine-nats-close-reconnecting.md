---
id: OME-2208
linear_url: https://linear.app/openmined/issue/OME-2208/close-engine-nats-adapters-without-draining-while-reconnecting-and
status: In Progress
type: bug
priority: high
labels: [bug, screamingface-engine, autonomous, agentic]
parent: OME-1306
created: 2026-12-19
closed:
---

# Close Engine NATS adapters without draining while reconnecting and isolate worker shutdown

Fix Engine NATS adapter shutdown while reconnecting and isolate worker shutdown cleanup in
`apps/screamingface-engine`:

- Replace `await self._nc.drain()` with `await self._nc.close()` in `JetStreamTopicClaims.close()`
  (`adapters/topic_claims_jetstream.py`) and `JetStreamCandidateOutcomeStream.close()`
  (`adapters/candidate_outcomes_jetstream.py`) to match the other five Engine NATS adapters and
  avoid `nats.errors.ConnectionReconnectingError` on `CONNECTING` / `RECONNECTING` clients in
  `nats-py` `2.16.0`, clearing cached handles in `finally:`.
- Isolate `claims.close()`, `outcomes.close()`, and `nc.close()` in `run_worker()`
  (`worker/loop.py`) through `_close_in_order()` (nested `finally`) so one raising close never
  skips closing remaining handles while preserving the exception `__context__` chain.
- Add unit tests in `tests/unit/test_nats_shutdown_while_reconnecting.py`.

Ledger: `docs/work/2026-12-19-engine-nats-close-reconnecting.md`.
Branch: `OME-2208-engine-nats-close-reconnecting`.

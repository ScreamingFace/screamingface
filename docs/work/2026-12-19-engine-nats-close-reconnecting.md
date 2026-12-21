---
ticket: OME-2208
stack: screamingface-engine
status: in_progress
started: 2026-12-19
finished:
---

# OME-2208-engine-nats-close-reconnecting — Close Engine NATS adapters without draining while reconnecting and isolate worker shutdown

## Intent

Fix Engine NATS adapter shutdown when a client is connecting or reconnecting and isolate worker
shutdown handle cleanup in `apps/screamingface-engine`.

## Changes

- `apps/screamingface-engine/src/screamingface_engine/adapters/topic_claims_jetstream.py`: update
  `JetStreamTopicClaims.close()` to call `await self._nc.close()` instead of `await self._nc.drain()`,
  avoiding `nats.errors.ConnectionReconnectingError` in `nats-py` `2.16.0` when a client is
  `CONNECTING` or `RECONNECTING`, and clear `self._nc = self._kv = None` inside `finally:`.
- `apps/screamingface-engine/src/screamingface_engine/adapters/candidate_outcomes_jetstream.py`:
  apply the matching change to `JetStreamCandidateOutcomeStream.close()` (`await self._nc.close()`,
  clearing `self._nc = self._js = None` inside `finally:`).
- `apps/screamingface-engine/src/screamingface_engine/worker/loop.py`: add `_close_in_order()`
  (recursive nested `try`/`finally`) and call it from `run_worker()` shutdown so an exception from
  `claims.close()` or `outcomes.close()` never skips closing remaining connections while preserving
  the full exception `__context__` chain.
- `apps/screamingface-engine/tests/unit/test_nats_shutdown_while_reconnecting.py`: add 12 unit
  tests covering connecting/reconnecting adapter close, handle clearing on close failure,
  idempotency on unopened/closed adapters, clean shutdown ordering, and isolated worker shutdown on
  single and multiple close failures.

## Verification

- `UV_PYTHON=3.12.9 uv run .claude/scripts/run_gates.py screamingface-engine`: all gates green
  (append-only test guard, ruff check, ruff format, pyright, layering, pytest with coverage).
- `UV_PYTHON=3.13 uv run .claude/scripts/run_gates.py screamingface-engine`: all gates green.
- `python3 .claude/scripts/check_mirror_status.py`: pass.

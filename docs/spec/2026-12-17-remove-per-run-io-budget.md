---
status: approved
ticket: OME-2219
approved: 2026-12-17, by the owner ("yeah, that`s fine")
parent: OME-2189 (owner, 2026-12-17: the issue is a sub-issue of it, filed at PR-open)
related: OME-908, OME-921, OME-1607, OME-931
supersedes: docs/spec/2026-08-26-OME-908-fair-run-scheduling.md ("K8s mode — static budget"), docs/spec/2026-10-14-OME-1607-run-scheduling-memory.md (the "Child IO budget" row)
---

# Spec: a deployed run is no longer limited by an Engine I/O budget

## 1. Problem

On a deployed Engine, each run can have only 1 to 4 model calls open at the same time. The worker
calculates this budget when the run starts: `max(1, worker_io_capacity // runs on the pod)`, with
`worker_io_capacity` = 4. One run alone on a pod gets 4. Four runs on a pod get 1 each. The value
does not change when a neighbour run ends.

The budget is from `OME-908` (August 2026). At that time the gateway accepted 4 calls for each
provider, and the budget kept one large run from filling the gateway queue. Since `OME-921` the
gateway accepts 50 calls for OpenRouter. The Engine budget is now the smaller limit, and it makes
runs slow for no gain.

The owner decided on 2026-12-17:

- The budget logic is removed. A run uses its full capacity.
- The gateway will scale in a later task. This unit does not wait for it.
- The new limit for one run is the url4 default (32). No new setting.
- The rule "one Case at a time" of the benchmarks (`OME-931`) stays. It is not a part of this unit.

## 2. Facts (read in the code on `origin/main` at `26566b555`)

| # | Fact | Where |
|---|---|---|
| F1 | The worker calculates the budget at spawn: `max(1, io_capacity // (children + spawning))`. | `apps/screamingface-engine/src/screamingface_engine/worker/supervisor.py:1140-1155` |
| F2 | `worker_io_capacity` (default 4) is the live setting. The infrastructure repository sets no value for it. | `apps/screamingface-engine/src/screamingface_engine/config.py:550` |
| F3 | For a cold child, the worker writes the budget into the child's environment as `URL4_CLOUD_IO_CONCURRENCY`, after the run's own values. | `worker/supervisor.py:262-266` (`cold_child_env`) |
| F4 | For a warm child, the budget is the field `io_concurrency` of the RUN_SPEC line. The child refuses a spec without a positive integer there. The child then writes the value into its environment. | `worker/warm_pool.py:367`, `child_protocol.py:173-200`, `runner/main.py:909` |
| F5 | The App also writes `URL4_CLOUD_IO_CONCURRENCY` into each queue message, from the setting `runner_io_concurrency` (default 4). The worker replaces this value in both paths (F3, F4), so today it has no effect. | `config.py:320`, `adapters/factory.py:88`, `adapters/queue_runner.py:485`, `runner_queue.py:291` |
| F6 | The Helm chart of the Engine writes `URL4_CLOUD_RUNNER_IO_CONCURRENCY` from `config.runnerIoConcurrency` (4). The infrastructure repository does not set this key. | `apps/screamingface-engine/deploy/helm/templates/configmap.yaml:38`, `values.yaml:133`, `values.schema.json:88` |
| F7 | The child reads the variable. With no value, the executor does not pass `concurrency` to url4. | `job_env.py:502-518`, `runner/main.py:561`, `runner/executor.py:1089-1093` |
| F8 | With no `concurrency` argument, url4 applies `DEFAULT_RUN_CONCURRENCY = 32` for the whole run. One permit is one fetch. A map has its own limit of 8 rows. | `packages/url4/src/url4/dag/_context.py:107`, `dag/_run.py:96,182-188`, `dag/nodes/_shared.py:84` |
| F9 | Local mode does not use the budget. It uses one shared gate (`FairShareGate`, `local_io_capacity` 32) and removes the variable from a run's environment. | `runner/fair_share.py`, `local.py:542`, `adapters/inprocess.py:390` |
| F10 | No metric, log field or API field reports the deployed budget. The `fair_share_*` metrics read the local gate only. | `metrics.py:268-293` |
| F11 | The Engine settings ignore an unknown `URL4_CLOUD_*` variable. An old ConfigMap key does not stop the App. | `config.py:103` |
| F12 | The worker removes "retired" keys only from its own environment, not from the run's values. A queue message from an older App that carries the variable would reach the child if the worker stops its overwrite. | `job_env.py:34-38`, `worker/supervisor.py:262-265` |
| F13 | The worker and its children run from the same image. Runner pods from before a release can stay for up to 7 days while they drain. | `worker/supervisor.py:292`, engine autoscaling (infra) |
| F14 | The Engine's HTTP client to the gateway has the httpx default pool (100 connections) for each run process. | `world/connector.py:484-488` |
| F15 | The gateway accepts 50 open calls for OpenRouter and 4 for each other provider. More calls wait in a queue with no size limit and no fair share between runs or users. A call that waits longer than its queue limit (1 800 s on prod) gets 503, and the Engine sends it again (2 more times). | `apps/aigateway/src/aigateway/core/concurrency.py`, `core/admission.py`, Engine `url4.toml`, `world/gateway_transport.py` |
| F16 | A run has a fixed memory limit. A breach is a permanent failure of the run. The memory that a run needs with 32 open calls is not measured. | `config.py` (worker memory budget), `OME-1607` spec |

## 3. Decision

| # | Decision | Why |
|---|---|---|
| D1 | **The deployed budget is deleted**: the calculation (F1), the setting `worker_io_capacity` (F2), and the two writes (F3, F4). | Owner's decision, 2026-12-17. |
| D2 | **The App side is deleted too**: the setting `runner_io_concurrency`, the write into the queue message (F5), and the chart key (F6). | If only the worker part goes, the App value (4) becomes active and each run gets a fixed 4. |
| D3 | **`URL4_CLOUD_IO_CONCURRENCY` is a retired key.** It is removed from the run's values before the run starts: by the worker in the cold path, and by the child, when it reads the RUN_SPEC, in the warm path. | A message from an older App can still carry it during a release (F12). |
| D4 | **The field `io_concurrency` leaves the RUN_SPEC. The spec version stays "2".** | The worker and the child are one image (F13), so the two ends always agree. |
| D5 | **A deployed run passes no `concurrency` to url4.** The url4 default (32) applies. The executor parameter `io_concurrency` and the reader `io_concurrency_from_env` are deleted, because nothing sets them. | Owner's decision: "url4 default, 32". 32 is below the HTTP pool of 100 (F14). |
| D6 | **Local mode does not change** (F9). | It has a different mechanism, and it was not a part of the problem. |
| D7 | **No change to url4, to the gateway, or to the benchmarks.** The Case rule `concurrency=1` stays. | Owner's decision: budget only. |
| D8 | **The fair share between deployed runs is given up until the gateway task.** The Engine README says so in plain words. | The budget was the only fair-share mechanism for deployed runs (F15). The owner accepted this on 2026-12-17. |

## 4. Effects that the owner accepts with this decision

- **Open calls.** One run: up to 32 (was 1 to 4). One pod with 4 runs: up to 128 (was 4 to 8).
  A full pool of 16 pods: up to 2 048.
- **Gateway queue.** Calls above 50 (OpenRouter) or 4 (other providers) wait in the gateway. One
  large run can keep the queue full, and the calls of other runs wait behind it (F15). This is the
  condition that `OME-908` removed. It comes back until the gateway task is done.
- **Late failures.** If the queue wait of a call is longer than 1 800 s, the call fails with 503
  and the Engine sends it again. A Case can thus fail after a long wait when the gateway is full
  for a long time.
- **Benchmark runs.** Cases still run one at a time (D7). The gain for a benchmark run is in the
  calls of one Case: the Attempts and the fusion members now run together. A run with one call
  for each Case does not become faster.
- **Old pods.** A runner pod from before the release keeps the old budget until it drains (F13).

## 5. Changes

Engine source (`apps/screamingface-engine/src/screamingface_engine/`):

- `worker/supervisor.py`: delete `_io_budget`, the `io_capacity` constructor argument, the
  `io_concurrency` argument of `cold_child_env` and its write. `cold_child_env` removes the retired
  key after it merges the run's values (D3).
- `worker/warm_pool.py`: `launch` and `_hand_off` take no `io_budget`. The per-run strip set
  keeps the retired key.
- `worker/loop.py`: no `io_capacity` wiring.
- `child_protocol.py`: `encode_spec` and `RunSpec` have no `io_concurrency`. `decode_spec` ignores
  the field if an input has it.
- `runner/main.py`: no write of the variable in the warm path (`:909`); the child removes the
  retired key from the spec's values. `build_executor` passes no `io_concurrency` (`:561`).
- `runner/executor.py`: delete the `io_concurrency` parameter. `_run_kwargs` is
  `{"concurrency": None}` with `io_wrap` (local) and `{}` without it. Update the comment.
- `job_env.py`: `URL4_CLOUD_IO_CONCURRENCY` moves from `WRITTEN_BY_APP` to the retired keys.
  Delete `io_concurrency_from_env`.
- `runner_queue.py`, `adapters/queue_runner.py`, `adapters/factory.py`: no `io_concurrency`
  argument, no write into the message.
- `adapters/inprocess.py:390`: the explicit `pop` goes if the retired-key strip already covers it.
- `config.py`: delete `runner_io_concurrency` and `worker_io_capacity` with their comments.

Chart (`apps/screamingface-engine/deploy/helm/`): delete `runnerIoConcurrency` from
`values.yaml`, `values.schema.json` and `templates/configmap.yaml`.

Texts:

- `apps/screamingface-engine/README.md:383-402` ("Fair scheduling of concurrent runs"): the
  deployed-mode paragraph says that a deployed run has no Engine budget, that url4 limits a run to
  32 open calls, and that the gateway does not share its queue fairly between runs (D8).
- `docs/spec/2026-08-26-OME-908-fair-run-scheduling.md` and
  `docs/spec/2026-10-14-OME-1607-run-scheduling-memory.md`: one line at the budget clause that
  points to this spec.
- `apps/screamingface-engine/docs/plans/uniform-executor/prd/03-warm-child-pool.md:34` and
  `erd.md:127`: the RUN_SPEC has no `io_concurrency`.
- The CHANGELOG is generated. No manual change.

No change in the infrastructure repository (F2, F6).

## 6. Tests

New tests, written first:

- T1: a queue message from the App has no `URL4_CLOUD_IO_CONCURRENCY`.
- T2: a cold child's environment has no such key, also when the message or the worker's own
  environment carries it.
- T3: a RUN_SPEC line has no `io_concurrency`; a warm child accepts it; a key in the spec's values
  does not reach the run.
- T4: a deployed run calls url4 with no `concurrency` argument. A local run still passes
  `concurrency=None`.
- T5: four runs that start on one worker get the same child environment as one run alone.
- T6: the App starts when its environment still has `URL4_CLOUD_RUNNER_IO_CONCURRENCY` and
  `URL4_CLOUD_WORKER_IO_CAPACITY`.
- T7: the rendered chart has no `URL4_CLOUD_RUNNER_IO_CONCURRENCY`.

Changes in existing tests (search of 2026-12-17; the plan lists each test by name). They need the
owner's approval record before the push:

- 10 files assert the budget behaviour. Their budget tests are deleted or rewritten (the plan, unit U7, names each one):
  `test_queue_fairness.py`, `test_worker_claim.py`, `test_supervisor_launch.py`,
  `test_run_queue_codec.py`, `test_job_env_contract.py`, `test_warm_pool.py`,
  `test_child_protocol.py`, `test_runner_io_concurrency.py`,
  `integration/test_run_queue_roundtrip.py`, `test_cache_policy_threading.py`.
- 30 more files pass the value (`io_capacity=`, `io_budget`, `io_concurrency=`, a name in a set).
  The argument is removed. Two of them have one assertion on the value (plan, unit U7). The first
  search of this spec counted 25 such files; the full search of the plan found 30.
- The local-gate tests in `test_runner_io_concurrency.py` do not change.

## 7. Acceptance

- A1: on a deployed Engine, a run's child process has no `URL4_CLOUD_IO_CONCURRENCY`.
- A2: a url4 expression with a map of 40 model calls has more than 4 calls open at the same time
  on a deployed Engine (kind, stub gateway that holds each answer), and not more than 32.
- A3: four such runs on one pod each reach more than 1 open call.
- A4: a run with 32 open calls that carry pictures stays below the run's memory limit (kind, stub
  gateway, no real model call). The measured peak is written in the ledger.
- A5: local mode gives the same results as before in its existing tests.
- A6: the Engine gates are green (`run_gates.py`).

## 8. Owner's answers (2026-12-17)

| # | Question | Answer |
|---|---|---|
| Q1 | Changes in the existing tests of section 6 (10 behaviour files, 25 argument files). | Approved ("yeah"). The plan lists each test by name for the approval record. |
| Q2 | A4 (memory on kind) is a condition for the merge. | Yes ("yeah"). |
| Q3 | The issue at PR-open. | A sub-issue under `OME-2189` ("use a sub issue under the 2189"). `OME-2189` stays open for the adaptive backoff. |
| Q4 | The RUN_SPEC version stays "2" (D4). | Yes ("yeah, that`s fine"), after the note below. |

Note on Q4. When a run starts on a pod, the worker sends one start message to a child process that
already waits. This message has a format number, now "2". This unit removes one field (the budget)
from the message. The number can stay "2", because the worker and the child come from the same
image and thus always have the same format (F13). A new number would only matter if the two ends
could have different versions.

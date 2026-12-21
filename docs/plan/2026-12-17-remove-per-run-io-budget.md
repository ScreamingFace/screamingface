---
status: approved
ticket: OME-2219
approved: 2026-12-17, by the owner ("plan approved! also the changing in the existing tests")
spec: docs/spec/2026-12-17-remove-per-run-io-budget.md
---

# Plan: delete the deployed per-run I/O budget of the Engine

One PR, one stack (`screamingface-engine`), branch `remove-per-run-io-budget` from `origin/main` (`26566b555`).
At PR-open the issue is filed as a sub-issue of `OME-2189` and the branch gets its `OME-N-` name.
Paths are relative to `apps/screamingface-engine/` unless they start with `docs/` or `.claude/`.
Source paths are below `src/screamingface_engine/`.

Each unit writes its new tests first and sees them fail, then changes the code. Each unit leaves
the Engine gates green.

## U1 · The App writes no budget into the queue message

1. New tests (RED), at the end of `tests/unit/test_run_queue_codec.py`:
   - `test_a_queue_message_carries_no_io_budget`: the message env from the codec has no
     `URL4_CLOUD_IO_CONCURRENCY` (T1).
   - `test_the_app_starts_with_the_retired_budget_variables_set`: `Settings()` loads with
     `URL4_CLOUD_RUNNER_IO_CONCURRENCY=4` and `URL4_CLOUD_WORKER_IO_CAPACITY=4` in the
     environment (T6).
2. Code:
   - `runner_queue.py`: delete the `io_concurrency` argument, its default constant and the write
     at `:291`.
   - `adapters/queue_runner.py` (`:68, :320, :356, :485`) and `adapters/factory.py:88`: delete the
     argument and its wiring.
   - `config.py:304-320`: delete `runner_io_concurrency` and its comment.
   - `job_env.py`: the name `IO_CONCURRENCY` stays as a constant. It moves from `WRITTEN_BY_APP`
     (`:838`) to `_RETIRED_ENV_KEYS` (`:34`). Its docstring (`:790-800`) says that no component
     writes it and that the worker and the local adapter remove it.
   - `adapters/inprocess.py:390`: delete the explicit `pop` if `without_retired_keys` at `:348`
     already covers the run's values; if not, keep it.
   - `benchmarks/shared_grading/benchmark_aggregation.py:106` and `runner/fair_share.py:15`:
     correct the two comments that name the deleted setting and the variable.

## U2 · The worker gives a cold child no budget

1. New tests (RED), at the end of `tests/unit/test_queue_fairness.py`:
   - `test_a_cold_child_env_has_no_io_budget`: `cold_child_env(environ, run_env)` has no
     `URL4_CLOUD_IO_CONCURRENCY` when the worker's environment has it, and when the run's values
     have it (a message from an older App) (T2).
   - `test_four_children_on_one_worker_get_the_same_env_as_one`: the child environment of the
     fourth spawn is equal to that of a spawn alone, except for the per-run values (T5).
2. Code:
   - `worker/supervisor.py`: delete `_io_budget` (`:1140-1155`), the `io_capacity` constructor
     argument (`:381`) and the third argument of `cold_child_env`. `cold_child_env` applies
     `without_retired_keys` to the merged mapping, after `env.update(run_env)`. The `launch`
     protocol (`:245`) has no `io_budget`.
   - `worker/loop.py:270, :871`: no `io_capacity`.
   - `config.py:545-550`: delete `worker_io_capacity` and its comment.

## U3 · The warm child gets no budget

1. New tests (RED), at the end of `tests/unit/test_child_protocol.py`:
   - `test_a_run_spec_has_no_io_concurrency`: the encoded line has the keys `spec_version` and
     `env` only; the version is "2" (T3).
   - `test_a_spec_from_an_older_worker_is_accepted`: `decode_spec` accepts a line that still has
     `"io_concurrency":1` and ignores it.
   And at the end of `tests/unit/test_warm_pool.py`:
   - `test_a_warm_child_run_env_has_no_io_budget`: a spec whose `env` has
     `URL4_CLOUD_IO_CONCURRENCY` does not put it into the run's environment (T3).
2. Code:
   - `child_protocol.py`: `encode_spec(env)`; `RunSpec` has `env` only; `decode_spec` does not
     read the field. The header comment (`:9`) shows the new line. `SPEC_VERSION` stays "2".
   - `worker/warm_pool.py`: `launch` and `_hand_off` take no `io_budget` (`:257-274, :362-367`).
     The strip set at `:106` needs no explicit union, because the name is now a retired key.
   - `runner/main.py:909`: delete the write. The child applies `without_retired_keys` to the
     spec's values before it uses them.

## U4 · A deployed run passes no `concurrency` to url4

1. New test (RED), at the end of `tests/unit/test_runner_io_concurrency.py`:
   - `test_a_run_with_the_retired_budget_in_its_env_omits_the_concurrency_kwarg`: with
     `URL4_CLOUD_IO_CONCURRENCY=16` in the env and no gate, `url4_run` gets no `concurrency`
     argument (T4). The existing test for the clean env (`:122`) and the gate test (`:146`) stay.
2. Code:
   - `runner/main.py:561`: `build_executor` passes no `io_concurrency`.
   - `runner/executor.py:1027, :1071-1093`: delete the parameter. `_run_kwargs` is
     `{"concurrency": None}` with `io_wrap`, and `{}` without it. The comment says that a deployed
     run uses the url4 default.
   - `job_env.py:502-518`: delete `io_concurrency_from_env` and its `__all__` entry.

## U5 · Chart and texts

1. New test (RED), at the end of `tests/unit/test_deploy_time_chart_contract.py`, in the style of
   `test_the_secret_key_is_not_assigned_in_a_configmap`:
   - `test_the_app_configmap_has_no_runner_io_budget`: `configmap.yaml` has no
     `URL4_CLOUD_RUNNER_IO_CONCURRENCY` (T7).
2. Chart: delete `runnerIoConcurrency` from `deploy/helm/values.yaml:124-133`,
   `deploy/helm/values.schema.json:88-92` and `deploy/helm/templates/configmap.yaml:33-38`.
3. `README.md:383-402`: the deployed-mode paragraph (spec D8). It says: no Engine budget; url4
   limits one run to 32 open calls; the gateway queue has no fair share between runs.
4. `docs/plans/uniform-executor/prd/03-warm-child-pool.md` (`:34, :60, :101, :185`) and
   `erd.md` (`:36, :85, :122, :127`): the RUN_SPEC has no `io_concurrency`.
5. `docs/spec/2026-08-26-OME-908-fair-run-scheduling.md` ("K8s mode — static budget") and
   `docs/spec/2026-10-14-OME-1607-run-scheduling-memory.md:25`: one line that points to the new spec.

## U6 · Check on kind (spec A1 to A4; A4 is a condition for the merge)

On the local kind cluster, with a stub gateway that holds each answer for some seconds and makes
no real model call:

1. A run of a url4 expression with a map of 40 model calls. Record the highest number of calls
   open at the stub at the same time. Pass: more than 4, not more than 32. (A2)
2. Four such runs on one pod. Pass: each reaches more than 1 open call. (A3)
3. `/proc/<child>/environ` of a run's child has no `URL4_CLOUD_IO_CONCURRENCY`. (A1)
4. A run with 32 open calls, each with a picture of about 5 MB in the request. Record the peak
   resident memory of the child and compare it with the run limit of the pod. Pass: the run ends,
   with no `memory_budget_exceeded`. The numbers go into the ledger. (A4)

If step 4 fails, the work stops and the owner decides (a lower url4 limit for deployed runs, or
more memory for each run).

## U7 · Changes in existing tests

The owner approved these changes on 2026-12-17: first on a count of 10 + 25 files (spec Q1), then
this full list of 40 files with the plan ("plan approved! also the changing in the existing
tests"). The record
`.claude/test-change-approvals/OME-N.json` is written at PR-open, with the file blobs of that time.

Deleted tests (they pin only the deleted logic):

| File (`tests/unit/`) | Test |
|---|---|
| `test_queue_fairness.py` | `test_the_spawn_time_io_budget_is_io_capacity_over_active_children` |
| `test_worker_claim.py` | `test_concurrent_spawns_from_one_claim_batch_divide_the_io_budget` |
| `test_supervisor_launch.py` | `test_io_concurrency_computed_at_handoff` |
| `test_runner_io_concurrency.py` | `test_the_io_concurrency_env_name_is_per_run` |
| `test_runner_io_concurrency.py` | `test_the_env_reader_is_total_and_fails_safe` |
| `test_runner_io_concurrency.py` | `test_a_stated_budget_reaches_url4_run` |

Rewritten tests (the budget part goes, the other assertions stay):

| File (`tests/unit/`) | Test | What stays |
|---|---|---|
| `test_run_queue_codec.py` | `test_a_queue_message_round_trips_to_the_job_env_mapping` | env parity, topic round trip |
| `test_run_queue_codec.py` | `test_the_io_budget_and_extra_models_reach_the_message` | the extra-models assertions; new name without "io budget" |
| `test_job_env_contract.py` | `test_the_codec_renders_the_full_per_run_contract` | the exact key set, without the budget key |
| `test_warm_pool.py` | `test_supervisor_hands_off_to_warm_child_without_exec` | all but `spec.io_concurrency == 3` |
| `test_warm_pool.py` | `test_zero_warm_children_uses_same_protocol` | all but `io_concurrency == 2` |
| `test_child_protocol.py` | `test_spec_env_equals_message_env_codec` | `spec.env == decoded` |
| `test_runner_io_concurrency.py` | `test_the_settings_reject_a_non_positive_budget` | the `local_io_capacity` part; new name |
| `test_runner_io_concurrency.py` | `test_a_gate_bound_run_opts_out_of_the_per_run_cap` | `concurrency=None` with the gate |
| `test_runners_factory.py` | the test that asserts `runner._io_concurrency == 7` (`:31-38`) | the other wiring assertions |
| `test_chat_run_shape.py` | the set `_CODEC_ONLY` (`:30`) | the set without the budget key |

Argument only (a deleted argument or fixture value goes; no assertion changes):

- The other tests and helpers of the files above, and `test_cache_policy_threading.py` (a
  docstring sentence), `integration/test_run_queue_roundtrip.py`.
- `io_capacity=` in a `Worker` or `RunSupervisor` fixture: `test_worker_metrics.py`,
  `test_worker_deletion_cost_wiring.py`, `test_worker_deletion_cost_drain_stop.py`,
  `test_worker_resident_memory_budget.py`, `test_worker_child_memory_cap.py`,
  `test_worker_slot_cancellation.py`, `test_worker_slot_report_wiring.py`,
  `test_worker_cross_pod_claim.py`, `test_world_config_revision.py`,
  `test_supervisor_outcomes.py`, `test_supervisor_terminal_root_source.py`,
  `test_failed_run_evidence_retention.py`, `test_queue_runner_cancel.py`,
  `test_retained_run_cap.py`, `integration/test_worker_spine.py`,
  `integration/test_mount_direct_run_spine.py`, `qualification/c14_x5/x5_worker.py`,
  `qualification/c14_x5/test_x5_claim.py`, `qualification/c14_x5/test_x5_m0.py`.
- `io_budget` in a fake launcher or a `launch` call: `test_supervisor_topic_claim.py`,
  `test_warm_pool_settlement.py`, `qualification/c14_x5/x5_child.py`, and five files of the
  list above.
- `encode_spec(..., io_concurrency=)`: `integration/test_warm_child_process.py`,
  `test_runner_settlement.py`.
- `cold_child_env(..., n)`: `test_endpoint_route_execution.py:171`,
  `test_profile_carrier_retirement.py:61`.
- The stub of `RunSupervisor._io_budget`: `test_activity_deployment.py:48`.
- `test_runner_warm_up.py:18`: possibly no change, because the constant stays.

## Verification

- After each unit: `uv run .claude/scripts/run_gates.py screamingface-engine --base <merge-base>`
  with `--skip-append-only` until the approval record exists, and without it before the push.
- After U3 and U4: `uv run --extra inspect pytest -q -rs tests/unit/inspect
  --ignore-glob='tests/unit/inspect/test_pdf_shrink*.py'`, then `uv sync --dev --locked`.
- After U5: `helm lint deploy/helm` and `python3 .github/scripts/verify_chart_wiring.py`.
- A last search: no hit for `io_capacity`, `io_budget`, `runner_io_concurrency`,
  `worker_io_capacity` or `io_concurrency_from_env` in `src/`; `IO_CONCURRENCY` only in
  `job_env.py` and in tests that pin its removal.

## Commits

One commit for each unit, U1 to U5 and U7 together with the unit that needs the test change. No
push and no PR without the owner's word. At PR-open: the sub-issue under `OME-2189`, the mirror in
`docs/tasks/`, the approval record, the branch name, `Refs: OME-N` in the PR body.

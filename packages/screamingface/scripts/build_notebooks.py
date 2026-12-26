"""Build the public v1 notebooks deterministically."""

from __future__ import annotations

import json
import runpy
import tomllib
from pathlib import Path

import nbformat
from nbformat import NotebookNode

_DRACO_ANSWER_PROMPT_PARTS = (
    "You are answering a research-quality prompt. Provide a thorough, ",
    "well-reasoned answer in prose. Address every aspect the prompt raises. ",
    "Use clear structure (headings, bullet lists where appropriate) and cite ",
    "specific facts, methodologies, or sources where relevant.\n\n",
    "Do not refuse, abstain, or claim uncertainty unless the question is ",
    "genuinely ambiguous — the goal is to demonstrate depth of understanding. ",
    "Length: aim for the level of detail the question warrants; brevity that ",
    "skips key points will be penalised by the rubric.",
)
_DRACO_ANSWER_PROMPT = "".join(_DRACO_ANSWER_PROMPT_PARTS)

_DRACO_SYNTHESIS_PROMPT_PARTS = (
    "You are synthesising a single, comprehensive answer to a research-quality ",
    "prompt by combining N independent answers from a panel of models. The ",
    "downstream grader will score your output against a STRUCTURED RUBRIC of ",
    "weighted criteria — your goal is to maximise rubric coverage.\n\n",
    "Procedure:\n",
    "1. Read every panel answer carefully.\n",
    "2. Identify which claims, facts, citations, or arguments each panel member ",
    "contributes that the others miss.\n",
    "3. Produce ONE unified prose response that:\n",
    "   - Combines the strongest reasoning from every panel member\n",
    "   - Preserves specific named entities, dates, methodologies, and citations\n",
    "   - Resolves disagreements by favouring the more specific / better-cited claim\n",
    "   - Uses clear structure (headings, lists) where it aids the reader\n",
    "4. Do not introduce new facts that no panel member provided.\n",
    "5. Do not hedge or refuse — the panel collectively has enough material.\n\n",
    "Output: the unified prose answer, no preamble, no JSON wrapper.",
)
_DRACO_SYNTHESIS_PROMPT = "".join(_DRACO_SYNTHESIS_PROMPT_PARTS)

# FEATURE: every Benchmark notebook runs against the researcher's own `screamingface up` stack
# or the hosted Engine, chosen by one visible variable.
# WHY explicit: unconfigured, the SDK falls back from a stopped local stack to the hosted Engine
# without a word, so a researcher could run against the wrong Engine and not notice.
_TARGET_SETUP = """\
import screamingface as sf

TARGET = "local"  # "local": your `screamingface up` stack · "hosted": fusion.screamingface.ai

if TARGET == "local":
    sf.configure(engine_url="http://127.0.0.1:9108", scoreboard_url="http://127.0.0.1:9106")
elif TARGET == "hosted":
    sf.configure(
        engine_url="https://fusion.screamingface.ai",
        scoreboard_url="https://leaderboard.screamingface.ai",
    )
else:
    raise ValueError(f'TARGET must be "local" or "hosted", not {TARGET!r}')"""


def notebooks() -> dict[str, NotebookNode]:
    # WHY: resolve the companion from this checkout even when loaded through runpy.
    accounting_cells = runpy.run_path(str(Path(__file__).with_name("accounting_notebook.py")))[
        "cells"
    ]
    return {
        "00_quickstart.ipynb": _quickstart(),
        "01_client_tour.ipynb": _client_tour(),
        "02_connection.ipynb": _connection(),
        "06_draco.ipynb": _draco_full_e2e(),
        "07_ifeval.ipynb": _ifeval_e2e(),
        "08_healthbench.ipynb": _healthbench_e2e(),
        "09_corrective_loops.ipynb": _corrective_loops(),
        "10_gdpval.ipynb": _gdpval_e2e(),
        "11_medxpert.ipynb": _medxpert_e2e(),
        "12_inspect_evals_benchmarks.ipynb": _inspect_evals_boards(),
        "13_contracteval.ipynb": _contracteval_e2e(),
        "14_report_accounting.ipynb": _notebook(*accounting_cells()),
        "15_musique.ipynb": _musique_e2e(),
        "16_arc_agi_2.ipynb": _arc_agi_2_e2e(),
        "17_frames.ipynb": _frames_oracle_e2e(),
        "18_picture_benchmarks.ipynb": _picture_benchmarks_e2e(),
        "19_map_select_reduce.ipynb": _map_select_reduce(),
        "20_routers_cascades.ipynb": _routers_cascades(),
        "21_runs.ipynb": _runs(),
        "22_futurex_past.ipynb": _futurex_past_e2e(),
        "23_btf3.ipynb": _btf3_e2e(),
        "24_gdp_pdf.ipynb": _gdp_pdf_e2e(),
        "25_zebralogic.ipynb": _zebralogic_e2e(),
        "26_bright_rerank.ipynb": _bright_rerank_e2e(),
        "27_privatebench_news.ipynb": _privatebench_news_e2e(),
    }


def _notebook(*cells: NotebookNode) -> NotebookNode:
    # WHY: record the generating checkout, not an unrelated package installed in the builder.
    project = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text())
    for index, cell in enumerate(cells, 1):
        cell["id"] = f"cell-{index:02d}"
    return nbformat.v4.new_notebook(
        cells=list(cells),
        metadata={
            "screamingface": {"generated_by_version": project["project"]["version"]},
            "kernelspec": {
                "display_name": "Python 3",
                "language": "python",
                "name": "python3",
            },
            "language_info": {"name": "python", "version": "3.12"},
        },
    )


def _draco_candidate_policy_cell(*, synthesis: bool = False) -> NotebookNode:
    source = _string_assignment("DRACO_ANSWER_PROMPT", _DRACO_ANSWER_PROMPT_PARTS)
    if synthesis:
        source += "\n\n" + _string_assignment(
            "DRACO_SYNTHESIS_PROMPT",
            _DRACO_SYNTHESIS_PROMPT_PARTS,
        )
    return nbformat.v4.new_code_cell(source)


def _string_assignment(name: str, parts: tuple[str, ...]) -> str:
    literals = "\n".join(f"    {json.dumps(part, ensure_ascii=False)}" for part in parts)
    return f"{name} = (\n{literals}\n)"


def _before_running(heading: str, commands: str, extra: str = "") -> str:
    """Write a notebook's setup section: the two TARGETs, the local stack's commands, hosted."""
    section: str = (
        f"{heading}\n\n"
        'The next cell picks where this notebook runs: `TARGET = "local"` (the default)\n'
        'uses your `screamingface up` stack, and `TARGET = "hosted"` uses\n'
        "`fusion.screamingface.ai`.\n\n"
        "**Local.** Install the local services with\n"
        '`pip install "screamingface[runtime,notebook]"`, then from a terminal:\n\n'
        f"```bash\n{commands}\n```\n\n"
        "Use `screamingface logs` to inspect startup failures and `screamingface down` when\n"
        "finished. Stack management stays outside the notebook so **Run All** never starts or\n"
        "stops local services. Working from a checkout? `just local-stack-notebooks` in\n"
        "`packages/screamingface/` does every local step — assets, stack, and Jupyter — in one\n"
        "command.\n\n"
        '**Hosted.** Nothing to start: `pip install "screamingface[notebook]"` is enough, and\n'
        "`sf.connect()` opens the login in your browser."
    )
    return f"{section}\n\n{extra}" if extra else section


def _quickstart() -> NotebookNode:
    return _notebook(
        nbformat.v4.new_markdown_cell("""\
# ScreamingFace quickstart

Six steps: inspect the public Leaderboards, connect a provider, run a Benchmark, read the
Report, publish its Candidate Result, and replay its URL4. The wider interface is covered in
`01_client_tour.ipynb`."""),
        nbformat.v4.new_markdown_cell(
            _before_running(
                "## Before running",
                """\
screamingface prepare draco  # first run only: download pinned Benchmark assets
screamingface up             # start Gateway :9105, Scoreboard :9106, and Engine :9108
screamingface status""",
            )
        ),
        nbformat.v4.new_code_cell(_TARGET_SETUP + '\n\nBENCHMARK_ID = "draco"'),
        nbformat.v4.new_markdown_cell("""\
## 1 · Leaderboards

Leaderboard discovery reads from the independently seeded Scoreboard and does not require a
provider connection. Its registered boards may differ from the Engine's Benchmark catalogue.
Both values render as interactive, brand-system notebook widgets."""),
        nbformat.v4.new_code_cell("""\
leaderboards = sf.leaderboards.list()
leaderboards"""),
        nbformat.v4.new_code_cell("""\
leaderboard = sf.leaderboards.get(BENCHMARK_ID, top=10)
leaderboard"""),
        nbformat.v4.new_markdown_cell("""\
## 2 · Connect

`sf.connect()` renders the Engine-backed provider panel. A key entered here goes to the SF
Engine for AI Gateway validation and encrypted storage; the notebook never retains it. On a
hosted Engine the panel asks for Cloudflare Access login first."""),
        nbformat.v4.new_code_cell("""\
sf.connect()"""),
        nbformat.v4.new_markdown_cell("""\
## 3 · Evaluate

`limit=1` selects one Case from canonical DRACO. The Benchmark still applies every rubric
criterion and all five canonical Judge passes, so this is an authentic one-Case rehearsal—not a
weakened smoke protocol. It is **not** comparable with a complete 100-Case DRACO result. Grading
can still make many paid calls; run it deliberately. While it runs, the live panel shows
progress,
model calls, tokens and cost."""),
        nbformat.v4.new_code_cell("""\
candidate = sf.Model("openrouter/google/gemini-3-flash-preview")

report = sf.evaluate(candidate, benchmark=BENCHMARK_ID, limit=1)"""),
        nbformat.v4.new_markdown_cell("""\
## 4 · Report

The Report renders score, pass rate, coverage, cost and tokens, with every Case and the
Judge's per-criterion reasoning underneath. **&darr; report.json** downloads the portable
artifact — the same complete JSON document `report.export()` writes to the notebook's working
directory."""),
        nbformat.v4.new_code_cell("""\
report"""),
        nbformat.v4.new_code_cell("""\
artifact_path = report.export()
artifact_path"""),
        nbformat.v4.new_markdown_cell("""\
## 5 · Publish and retrieve

Publication accepts the evaluated `CandidateResult` directly. It derives the Benchmark id,
compiled URL4, models, the Benchmark-native score, timestamps, and idempotency key from that
immutable result — the score is submitted exactly as the Engine reported it, and the
Scoreboard ranks it without recalculating. Publication is independently opt-in so
**Run All** never changes the Scoreboard.

The local Scoreboard accepts writes without login. Hosted deployments may require an
edge-verified identity or keep score submission closed."""),
        nbformat.v4.new_code_cell("""\
PUBLISH_RESULT = False

submission = sf.leaderboards.submit(report.candidates.only) if PUBLISH_RESULT else None
submission if submission is not None else ("Set PUBLISH_RESULT = True to publish this result.")"""),
        nbformat.v4.new_code_cell("""\
published_score = sf.leaderboards.get_score(submission.id) if submission is not None else None
published_score"""),
        nbformat.v4.new_code_cell("""\
updated_leaderboard = (
    sf.leaderboards.get(BENCHMARK_ID, top=10) if submission is not None else leaderboard
)
updated_leaderboard"""),
        nbformat.v4.new_markdown_cell("""\
## 6 · Fork or replay the submitted URL4

`published_score.url4` is the raw evaluation expression stored by the Scoreboard. Its
`.to_python()` method returns an editable recipe and evaluation cell without spending.
Passing the URL4 itself to `sf.evaluate(...)` instead executes that exact, already
Benchmark-linked expression and returns a normal `Report`; do not pass `benchmark=` or `limit=`
again.

Replay is a fresh paid Evaluation and model output may differ, so it has its own opt-in guard.
"""),
        nbformat.v4.new_code_cell("""\
fork_python = published_score.url4.to_python() if published_score is not None else None
print(fork_python if fork_python is not None else "Publish a score to generate a fork.")"""),
        nbformat.v4.new_code_cell("""\
REPLAY_RESULT = False

replayed_report = (
    sf.evaluate(published_score.url4) if REPLAY_RESULT and published_score is not None else None
)
replayed_report if replayed_report is not None else (
    "Set REPLAY_RESULT = True after publishing to run the stored URL4 again."
)"""),
    )


def _client_tour() -> NotebookNode:
    return _notebook(
        nbformat.v4.new_markdown_cell("""\
# ScreamingFace client tour

Explore the full public Client surface without making a paid model call. This complements the
short quickstart: it covers explicit Client lifecycle, Engine discovery, provider connections,
Model and Fanout recipe authoring, hosted authentication, asynchronous use, progress Events, typed
errors, and Report anatomy.

Every state-changing or paid example is either descriptive or guarded off by default."""),
        nbformat.v4.new_markdown_cell("""\
## Before running

Working from a checkout? `just local-stack-notebooks` in `packages/screamingface/` does every step
below — assets, stack, and Jupyter — in one command. Otherwise, from a terminal:

```bash
screamingface prepare draco  # first run only: download pinned Benchmark assets
screamingface up             # start Gateway :9105, Scoreboard :9106, and Engine :9108
screamingface status
```

Use `screamingface logs` to inspect startup failures and `screamingface down` when finished. Stack
management stays outside the notebook so **Run All** never starts or stops local services."""),
        nbformat.v4.new_code_cell("""\
import screamingface as sf"""),
        nbformat.v4.new_markdown_cell("""\
## 1. Choose a Client lifecycle

Module functions such as `sf.models.list()` use one lazy default Client. `sf.configure()`
replaces
that default when an application needs another Engine origin (named with its Scoreboard), and
`sf.close()` closes it.

Long-running applications can instead own an explicit Client and close it deterministically.
This
tour uses that form so its lifecycle is visible."""),
        nbformat.v4.new_code_cell("""\
client = sf.Client(engine_url="http://127.0.0.1:9108")
{
    "engine_url": client.engine_url,
    "closed": client.closed,
    "authenticated": client.authenticated,
    "authenticating": client.authenticating,
}"""),
        nbformat.v4.new_markdown_cell("""\
For a hosted Engine protected by Cloudflare Access, caller login is separate from
provider credentials. Protected requests can start login automatically, or an application can be
explicit:

```python
with sf.Client(engine_url="https://your-engine.example") as hosted:
    hosted.login(timeout=300)
    print(hosted.authenticated)
    hosted.logout()
```

Local loopback development does not require that browser flow."""),
        nbformat.v4.new_markdown_cell("""\
## 2. Discover Models and their exact contracts"""),
        nbformat.v4.new_code_cell("""\
models = client.models.list()
models"""),
        nbformat.v4.new_code_cell("""\
MODEL_ID = "openrouter/google/gemini-3-flash-preview"
model = client.models.get(MODEL_ID)
{
    "id": model.id,
    "provider": model.provider,
    "auth_mode": model.auth_mode,
    "enabled_parameters": [
        name for name, parameter in model.parameters.items() if parameter.enabled
    ],
    "enabled_tools": [
        name for name, capability in model.tools.items() if capability.gateway_status == "enabled"
    ],
    "stale": model.stale,
    "degraded": model.degraded,
}"""),
        nbformat.v4.new_markdown_cell("""\
Parameter schemas are executable contracts. Candidate construction is local;
evaluation preflight validates the selected values against this live Engine contract before any
model request is launched."""),
        nbformat.v4.new_code_cell("""\
max_tokens = model.parameters["max_tokens"]
{
    "request_path": max_tokens.request_path,
    "schema": max_tokens.schema,
    "provider_support": max_tokens.provider_support,
    "gateway_projection": max_tokens.gateway_projection,
    "cache_behavior": max_tokens.cache_behavior,
}"""),
        nbformat.v4.new_markdown_cell("""\
## 3. Discover Benchmarks"""),
        nbformat.v4.new_code_cell("""\
benchmarks = client.benchmarks.list()
benchmarks"""),
        nbformat.v4.new_code_cell("""\
draco = client.benchmarks.get("draco")
{
    "id": draco.id,
    "title": draco.title,
    "description": draco.description,
    "revision": draco.revision,
    "case_count": draco.case_count,
}"""),
        nbformat.v4.new_markdown_cell("""\
### Module-level shorthand

Every discovery call above has a module-level form backed by the one lazy default Client.
Use the explicit Client when you need lifecycle control; use these in a notebook."""),
        nbformat.v4.new_code_cell("""\
sf.benchmarks.list()
sf.benchmarks.get("draco")
sf.models.get("openrouter/google/gemini-3-flash-preview")"""),
        nbformat.v4.new_markdown_cell("""\
## 4. Inspect and manage provider connections

`client.connect()` displays the Engine-backed notebook panel. Applications can also use
`client.connect("openrouter", api_key=...)`, OAuth, `client.connections.get(...)`, and
`client.disconnect(...)`. Provider secrets go to the Engine for validation and encrypted
storage;
they are never returned by discovery."""),
        nbformat.v4.new_code_cell("""\
client.connections.list()"""),
        nbformat.v4.new_code_cell("""\
MUTATE_CONNECTIONS = False

if MUTATE_CONNECTIONS:
    from getpass import getpass

    connection = client.connect("openrouter", api_key=getpass("OpenRouter API key: "))
else:
    connection = "Connection mutation disabled. Use client.connect() for the notebook panel."
connection"""),
        nbformat.v4.new_markdown_cell("""\
OAuth providers return a bounded flow rather than a secret:

```python
flow = client.connect("provider-id", method="oauth")
print(flow.authorize_url)
connection = flow.wait(timeout=300)  # or flow.cancel()
client.disconnect("provider-id")
```"""),
        nbformat.v4.new_markdown_cell("""\
## 5. Author Models and Fanout recipes locally"""),
        nbformat.v4.new_code_cell("""\
writer = sf.Model(
    MODEL_ID,
    name="writer",
    prompt="Answer accurately and explain the important trade-offs.",
    params={"max_tokens": 4096, "temperature": 0.0},
)
reviewer = sf.Model(
    "openrouter/anthropic/claude-haiku-4.5",
    name="reviewer",
    params={"max_tokens": 4096, "temperature": 0.0},
)
panel = sf.Fanout([writer, reviewer], name="reviewed-answer") >> sf.Synthesize(
    sf.Model(
        MODEL_ID,
        prompt="Produce one accurate final answer from the panel responses.",
        params={"max_tokens": 4096, "temperature": 0.0},
    )
)
[writer, panel]"""),
        nbformat.v4.new_markdown_cell("""\
`sf.Fanout` sends the input to every member, and `sf.Synthesize` writes one answer from the
member answers; `>>` joins the two steps into one recipe. `sf.Fusion([writer, reviewer],
name="reviewed-answer", synthesizer=...)` is a shortcut that builds the same chain. A block can
also end in a rule instead of a writer, for example `sf.Fanout(members) >> sf.Vote()`: see
[`19_map_select_reduce.ipynb`](19_map_select_reduce.ipynb)."""),
        nbformat.v4.new_markdown_cell("""\
Recipes contain no Benchmark logic. At evaluation time the Client compiles each
Recipe into URL4 and links it to the selected Engine-owned Benchmark protocol."""),
        nbformat.v4.new_markdown_cell("""\
## 6. Evaluate with progress and typed Events

`progress=True` prints the built-in readable lifecycle. `on_event` receives immutable Events for
custom UI, telemetry, finish-reason/refusal inspection, or logging. `limit` selects a bounded
prefix only when the Benchmark permits it. The run below remains disabled by default."""),
        nbformat.v4.new_code_cell("""\
RUN_EVALUATION = False
events = []

report = (
    client.evaluate(
        [writer, panel],
        benchmark="draco",
        limit=1,
        on_event=events.append,
        progress=True,
    )
    if RUN_EVALUATION
    else None
)
[event.kind for event in events]"""),
        nbformat.v4.new_markdown_cell("""\
## 7. Read the Report as values or a portable artifact

`Report.ok` means the Evaluation produced scored Candidate results without recorded failures.
Results retain the compiled URL4 graph, model operations, aggregate and per-Case usage, finish
reasons, Benchmark grades, Checks, accepted or rejected raw Evidence, failures, and timing.
"""),
        nbformat.v4.new_code_cell("""\
if report is not None:
    result = report.candidates["writer"]
    case = result.cases[0]
    report_view = {
        "ok": report.ok,
        "benchmark": report.benchmark,
        "candidate_names": [item.name for item in report.candidates],
        "score": result.score,
        "metrics": dict(result.metrics),
        "url4": result.url4,
        "operations": result.operations,
        "finish_reason": case.finish_reason,
        "grade": case.grade,
        "checks": () if case.grade is None else case.grade.checks,
        "evidence": ()
        if case.grade is None or not case.grade.checks
        else case.grade.checks[0].evidence,
        "failures": report.failures,
        "usage": report.usage,
        "duration_ms": report.duration_ms,
    }
else:
    report_view = "Evaluation disabled — no result to inspect."
report_view"""),
        nbformat.v4.new_code_cell("""\
report.to_json() if report is not None else None"""),
        nbformat.v4.new_markdown_cell("""\
## 8. Handle the public error family

Catch `sf.ScreamingFaceError` for Engine, authentication, planning, connection, and execution
failures. More specific subclasses remain available when recovery differs:

```python
try:
    report = client.evaluate(writer, benchmark="draco", limit=1)
except sf.ProviderConnectionError:
    client.connect()
except sf.PlanningError as exc:
    print(f"Fix the Candidate or Benchmark selection: {exc}")
except sf.ExecutionError as exc:
    print(f"The launched run failed: {exc}")
except sf.ScreamingFaceError as exc:
    print(f"ScreamingFace could not complete the request: {exc}")
```"""),
        nbformat.v4.new_markdown_cell("""\
## 9. Use the asynchronous Client

The asynchronous API mirrors discovery, connections, authentication, and evaluation. Top-level
`await` works in Jupyter, so this metadata-only example is safe to run."""),
        nbformat.v4.new_code_cell("""\
async with sf.AsyncClient(engine_url="http://127.0.0.1:9108") as async_client:
    async_models = await async_client.models.list()
    async_draco = await async_client.benchmarks.get("draco")

{"model_count": len(async_models), "benchmark": async_draco.id}"""),
        nbformat.v4.new_markdown_cell("""\
## 10. Close the explicit Client"""),
        nbformat.v4.new_code_cell("""\
client.close()
client.closed"""),
    )


def _runs() -> NotebookNode:
    return _notebook(
        nbformat.v4.new_markdown_cell("""\
# Find and manage your Runs

Every `sf.evaluate(...)` creates an Engine-owned Run: an id, a state, and an outcome and cost for
each Candidate. This notebook starts one, finds it again from its id, follows its progress, opens
its Report, cancels a Run, and starts one detached to pick up later, here or on another machine.

Listing and inspecting Runs make no model calls. Both evaluations are **off by default**, and
cancellation needs an explicit Run id."""),
        nbformat.v4.new_markdown_cell(
            _before_running(
                "## Before running",
                """\
screamingface prepare ifeval  # first run only: download the pinned Benchmark assets
screamingface up
screamingface status""",
            )
        ),
        nbformat.v4.new_code_cell(_TARGET_SETUP),
        nbformat.v4.new_markdown_cell("""\
Local mode uses the local Engine's Run database. `TARGET = "hosted"` uses
`fusion.screamingface.ai` and needs your Cloudflare Access login. A Run, and its Report, open on
any machine signed in as the same owner.

`sf.connect()` shows the provider panel: on hosted it first asks you to log in, then on either
target connect the provider of the Model in section 1 (OpenRouter) before evaluating."""),
        nbformat.v4.new_code_cell("sf.connect()"),
        nbformat.v4.new_markdown_cell("""\
## 1. Start an evaluation (paid, off by default)

Set `RUN_EVALUATION = True` only when you are ready to make model calls. `report.run_id` is the id
of the evaluation's Run. Each Candidate also has its own `attempt_id`: one attempt of one
Candidate, not the Run (`CandidateResult.run_id` is its deprecated old name). With
`detach=True`, `sf.evaluate` returns the `Run` at once and the Engine runs it to its end without
this notebook: section 7 shows it."""),
        nbformat.v4.new_code_cell("""\
MODEL = sf.Model("openrouter/google/gemini-3-flash-preview")
RUN_EVALUATION = False

report = sf.evaluate(MODEL, benchmark="ifeval", limit=1) if RUN_EVALUATION else None
if report is None:
    started = "No paid evaluation started. Set RUN_EVALUATION = True to opt in."
else:
    started = {
        "run_id": report.run_id,
        "attempts": [candidate.attempt_id for candidate in report.candidates],
    }
started"""),
        nbformat.v4.new_markdown_cell("""\
## 2. Find your Runs

`sf.runs.list()` returns your Runs newest first. Filter by `state` to find active work, or by
`since` (a timezone-aware datetime) for recent Runs. Listing works without starting anything."""),
        nbformat.v4.new_code_cell("""\
runs = sf.runs.list(limit=10)
[
    {
        "id": item.id,
        "benchmark": item.benchmark,
        "state": item.state,
        "created_at": item.created_at,
        "finished_at": item.finished_at,
        "cost_usd": item.cost_usd,
    }
    for item in runs
]"""),
        nbformat.v4.new_code_cell("""\
from datetime import UTC, datetime, timedelta

{
    "running": [item.id for item in sf.runs.list(state="running", limit=10)],
    "last_24h": [item.id for item in sf.runs.list(since=datetime.now(UTC) - timedelta(days=1))],
}"""),
        nbformat.v4.new_markdown_cell("""\
## 3. Reopen a Run and follow its progress

`sf.runs.get(run_id)` returns a snapshot that never changes. `run.refresh()` reads the Engine
again, and `run.progress()` counts finished Candidates and known spend without waiting. A
Candidate that did not succeed carries an `error_code`. This uses the Run started above, or else
your newest Run."""),
        nbformat.v4.new_code_cell("""\
if report is not None and report.run_id is not None:
    run_id = report.run_id
else:
    run_id = runs[0].id if runs else None
run = sf.runs.get(run_id) if run_id is not None else None

if run is None:
    snapshot = "No Runs yet. Opt in to the evaluation in section 1 to create one."
else:
    run = run.refresh()
    progress = run.progress()
    snapshot = {
        "id": run.id,
        "state": run.state,
        "finished_at": run.finished_at,
        "progress": f"{progress.done}/{progress.total} Candidates, ${progress.cost_usd}",
        "candidates": [
            {
                "name": item.name,
                "state": item.state,
                "cost_usd": item.cost_usd,
                "error_code": item.error_code,
            }
            for item in run.candidates
        ],
    }
snapshot"""),
        nbformat.v4.new_markdown_cell("""\
`run.wait()` follows the Run until it ends and returns its Report. It blocks the cell, so it is
off by default."""),
        nbformat.v4.new_code_cell("""\
WAIT_FOR_COMPLETION = False
waited_report = run.wait() if WAIT_FOR_COMPLETION and run is not None else None
waited_report if waited_report is not None else "Not waiting.\""""),
        nbformat.v4.new_markdown_cell("""\
## 4. Open the Run's Report

`Run.report()` opens the Run's Report on any machine: the one saved here, else built from the
records and results the Engine keeps for 30 days. It raises `ExecutionError` with
`code="run_not_finished"` while the Run is running."""),
        nbformat.v4.new_code_cell("""\
if run is None:
    recovered_report = "No Run to open yet."
else:
    reopened_run = sf.runs.get(run.id)
    try:
        recovered_report = reopened_run.report()
    except sf.ExecutionError as exc:
        recovered_report = f"{exc.code}: {exc.hint}"
recovered_report"""),
        nbformat.v4.new_markdown_cell("""\
## 5. Cancel a Run (explicit id required)

Cancellation is run-wide: it stops every Candidate still running and refuses the Run's later
starts (`run_canceled`). A finished Run is left as it is. Pick an id from section 2 only when you
intend to stop that Run."""),
        nbformat.v4.new_code_cell("""\
CANCEL_RUN_ID = None

if CANCEL_RUN_ID is not None:
    run_to_cancel = sf.runs.get(CANCEL_RUN_ID)
    run_to_cancel.cancel()
    cancellation = f"Cancellation requested for {CANCEL_RUN_ID}"
else:
    cancellation = "No Run cancelled. Set CANCEL_RUN_ID to the Run you intend to stop."
cancellation"""),
        nbformat.v4.new_markdown_cell("""\
Once its Candidates have stopped, a cancelled Run reads `"canceled"`."""),
        nbformat.v4.new_code_cell("""\
sf.runs.get(CANCEL_RUN_ID).state if CANCEL_RUN_ID is not None else "Nothing cancelled.\""""),
        nbformat.v4.new_markdown_cell("""\
## 6. When a Run cannot be read

`sf.runs.get` raises `KeyError` for an unknown id, or another owner's. Against an Engine that does
not serve Runs, `sf.runs.list` and `sf.runs.get` raise `ExecutionError` with
`code="runs_unavailable"`. In async code, use `await sf.runs.list_async(...)` and
`await sf.runs.get_async(run_id)`."""),
        nbformat.v4.new_code_cell("""\
unknown = "found"
try:
    sf.runs.get("run_does_not_exist")
except KeyError:
    unknown = "KeyError: no such Run for this owner"
unknown"""),
        nbformat.v4.new_markdown_cell("""\
## 7. Detach and come back later (paid, off by default)

`detach=True` hands the evaluation to the Engine and returns its `Run` at once. The Engine runs it
whether or not this notebook stays open, until its `deadline` (48 h by default, 7 days at most).
Each Candidate of a detached Run can run until that deadline (an older Engine ends each Candidate
after 16 h).
An attached Run is different: it stops about 2 minutes after nobody is following it.

Set `RUN_DETACHED = True` and run the next cell to start one. Note its id, then restart the kernel
or close this notebook. To pick it up on another machine, use `TARGET = "hosted"`: a local
Engine's Runs live on the machine that runs it."""),
        nbformat.v4.new_code_cell("""\
from datetime import timedelta

MODEL = sf.Model("openrouter/google/gemini-3-flash-preview")
RUN_DETACHED = False
REATTACH_RUN_ID = None

if REATTACH_RUN_ID is not None:
    detached_run = f"Picking up {REATTACH_RUN_ID} below; no new Run started."
elif RUN_DETACHED:
    detached = sf.evaluate(
        MODEL, benchmark="ifeval", limit=1, detach=True, deadline=timedelta(hours=2)
    )
    detached_run = {
        "run_id": detached.id,
        "detached": detached.detached,
        "deadline_at": detached.deadline_at,
    }
else:
    detached_run = "No detached Run started. Set RUN_DETACHED = True to opt in."
detached_run"""),
        nbformat.v4.new_markdown_cell("""\
Later, in a fresh kernel or on another machine signed in as you, run the setup cells at the top,
set `REATTACH_RUN_ID` in the cell above to the id, and run it and the next cell. With an id set,
the cell above starts nothing, even if `RUN_DETACHED` is still `True`. `wait()` follows the Run to
its end, or returns at once if it has finished, and gives its Report, built from the records and
results the Engine keeps for 30 days."""),
        nbformat.v4.new_code_cell("""\
if REATTACH_RUN_ID is None:
    reattached_report = "Set REATTACH_RUN_ID above to a detached Run's id to pick it up here."
else:
    try:
        reattached_report = sf.runs.get(REATTACH_RUN_ID).wait()
    except KeyError:
        reattached_report = f"No Run {REATTACH_RUN_ID} for this owner."
    except sf.ExecutionError as exc:
        if exc.partial_report is not None:
            reattached_report = exc.partial_report
        else:
            reattached_report = f"{exc.code}: {exc.hint}"
reattached_report"""),
    )


def _connection() -> NotebookNode:
    """Point the Client at an Engine, then choose a credential mode — no paid call."""

    return _notebook(
        nbformat.v4.new_markdown_cell(
            """# Configure the connection

The ScreamingFace Python Client talks to two services: the **Engine** (fusion + execution) and
the **Scoreboard** (public Leaderboards). Getting from `import screamingface as sf` to a working
evaluation is two decisions — **where** the Client points, and **how** it is allowed to spend on
model providers.

Nothing here makes a paid model call; every runnable cell is safe. The full Client surface is in
`01_client_tour.ipynb`; an end-to-end run is in `00_quickstart.ipynb`."""
        ),
        nbformat.v4.new_code_cell("import screamingface as sf"),
        nbformat.v4.new_markdown_cell(
            """## 1 · The two endpoints

`engine_url` is the SF Engine that plans and runs evaluations; `scoreboard_url` is the Scoreboard
that serves Leaderboards. With no arguments the Client targets the hosted development deployment.
A Client renders as a connection card showing exactly where it points and its status —
construction opens no network, so this is safe to display."""
        ),
        nbformat.v4.new_code_cell("sf.Client()"),
        nbformat.v4.new_markdown_cell(
            """## 2 · Point the Client at an Engine

Three ways, from most implicit to most explicit.

**Environment** — set before the first call; the lazy default Client reads them once. Best for CI
and deployments:

```bash
export SCREAMINGFACE_ENGINE_URL="http://127.0.0.1:9108"
export SCREAMINGFACE_SCOREBOARD_URL="http://127.0.0.1:9106"
```

**`sf.configure(...)`** — replace the process-wide default so every module-level call
(`sf.leaderboards`, `sf.evaluate`, `sf.connect`) follows it. It returns that Client, which renders
as the card below."""
        ),
        nbformat.v4.new_code_cell(
            """client = sf.configure(
    engine_url="http://127.0.0.1:9108",
    scoreboard_url="http://127.0.0.1:9106",
)
client"""
        ),
        nbformat.v4.new_markdown_cell(
            """**An explicit `sf.Client(...)`** — own the instance when you need a second origin or
deterministic lifecycle. Module-level `sf.*` keeps using the default; this one is independent, and
closing it shows on the card."""
        ),
        nbformat.v4.new_code_cell(
            """hosted = sf.Client(
    engine_url="https://fusion.dev.screamingface.ai",
    scoreboard_url="https://leaderboard.dev.screamingface.ai",
)
hosted"""
        ),
        nbformat.v4.new_code_cell("hosted.close()\nhosted"),
        nbformat.v4.new_markdown_cell(
            """## 3 · Provide credentials

The Engine needs provider credentials to make model calls. There are two modes, and a deployment
uses **exactly one**.

### Option 1 · Bring your own key (BYOK)

Pass a provider key straight to the Engine — no hosted login. Best for a local or self-hosted
Engine. `sf.connect()` with no arguments opens the same panel interactively. The key goes to the
Engine for validation and encrypted storage; the notebook never keeps it."""
        ),
        nbformat.v4.new_code_cell(
            """BYOK_API_KEY = None  # e.g. "sk-or-..."; leave None to skip

byok = (
    sf.connect("openrouter", api_key=BYOK_API_KEY)
    if BYOK_API_KEY
    else "Set BYOK_API_KEY to connect a provider with your own key."
)
byok"""
        ),
        nbformat.v4.new_markdown_cell(
            """### Option 2 · Hosted credits

On a hosted Engine, `sf.connect()` handles login for you: the panel shows a **Log in** step
(Cloudflare Access opens in your browser), then reveals the providers your hosted account can
use — you spend shared credits instead of your own keys.

```python
sf.configure(
    engine_url="https://your-engine.example",
    scoreboard_url="https://your-scoreboard.example",
)
sf.connect()   # log in via the panel, then pick a provider
```

Prefer to script the login? Own a Client and call `login()` yourself; the connection card then
reads **signed in**:

```python
with sf.Client(engine_url="https://your-engine.example") as session:
    session.login(timeout=300)      # browser login
    print(session.authenticated)    # True
    session.connect()
```

Local loopback development never needs this flow.

### Not supported: BYOK + hosted credits

> **One mode per deployment.** A Client uses BYOK **or** hosted credits, never both at once.
> Local / self-hosted Engine → BYOK; a hosted ScreamingFace Engine → hosted credits after login."""
        ),
        nbformat.v4.new_markdown_cell(
            """## Recap

- **Where:** environment variables → `sf.configure(...)` (the module default) → an explicit
  `sf.Client(...)` you own.
- **How:** BYOK (`api_key=`) or hosted credits (`login()`) — one mode per deployment.
- `sf.close()` closes the module default; `client.close()` closes an instance you own."""
        ),
        nbformat.v4.new_code_cell("sf.close()"),
    )


def _ifeval_e2e() -> NotebookNode:
    return _notebook(
        nbformat.v4.new_markdown_cell("""\
# IFEval: the protocol grid — solo and panel, with and without correction

[IFEval](https://arxiv.org/abs/2311.07911) contains 541 instruction-following prompts with
deterministic checks for requirements such
as word counts, required sections, and forbidden punctuation. Grading uses the vendored official
verifier and makes no grading-model calls.

This notebook runs the SAME benchmark (`ifeval`) across a 2x2 protocol grid, varying exactly one
dimension at a time:

|                | solo                    | panel                                     |
|----------------|-------------------------|-------------------------------------------|
| **no loop**    | plain `sf.Model`        | `sf.Fanout >> sf.Synthesize` (blended)    |
| **corrective** | `sf.SelfCorrective`     | `sf.CorrectiveLoop` (drafts checked, best |
|                | (self-coached retries)  | passing draft submitted verbatim)         |

where `sf.CorrectiveLoop` is the protocol from
[this paper](https://openreview.net/pdf?id=XSIYfTm2h7) """),
        nbformat.v4.new_markdown_cell("""\
<img src="assets/ifeval-benchmark.svg" width="900"
  alt="IFEval at a glance: 541 prompts with machine-checkable constraints, one invocation
  per prompt, free deterministic verification, score = all-strict prompts / 541"/>"""),
        nbformat.v4.new_markdown_cell("""\
![The IFEval protocol grid: solo vs panel, no loop vs corrective](assets/ifeval-protocol-grid.png)
"""),
        nbformat.v4.new_markdown_cell(
            _before_running(
                "## Before running",
                """\
screamingface prepare ifeval  # first run only: download pinned Benchmark assets
screamingface up              # start Gateway :9105, Scoreboard :9106, and Engine :9108
screamingface status""",
            )
        ),
        nbformat.v4.new_code_cell(f"{_TARGET_SETUP}\n\nsf.connect()"),
        nbformat.v4.new_markdown_cell("""\
## Define models and fusion"""),
        nbformat.v4.new_code_cell("""\
ANSWER_PROMPT = (
    "Answer the request accurately and completely. "
    "Follow every instruction and formatting constraint in the request."
)

PARAMS = {"max_tokens": 8192, "temperature": 0.0}

ministral = sf.Model(
    model="openrouter/mistralai/ministral-3b-2512",
    prompt=ANSWER_PROMPT,
    params=PARAMS,
)
phi = sf.Model(
    model="openrouter/microsoft/phi-4",
    prompt=ANSWER_PROMPT,
    params=PARAMS,
)"""),
        nbformat.v4.new_code_cell("""\
SYNTHESIS_PROMPT = (
    "Produce one final answer to the original request from the panel drafts. "
    "Preserve every instruction and formatting constraint."
)

deepseek = sf.Model(
    model="openrouter/deepseek/deepseek-v4-flash",
    prompt=SYNTHESIS_PROMPT,
    params=PARAMS,
)

light_open_source = sf.Fanout(
    [ministral, phi],
    name="light_open_source",
) >> sf.Synthesize(deepseek)"""),
        nbformat.v4.new_markdown_cell("""\
## 1. Solo, no loop — canonical baseline"""),
        nbformat.v4.new_code_cell("""\
canonical_solo = sf.evaluate(phi, benchmark="ifeval", limit=1)
canonical_solo"""),
        nbformat.v4.new_markdown_cell("""\
## 2. Panel, no loop — whole-Fusion synthesis"""),
        nbformat.v4.new_code_cell("""\
canonical_fusion = sf.evaluate(light_open_source, benchmark="ifeval", limit=1)
canonical_fusion"""),
        nbformat.v4.new_markdown_cell("""\
## 3. Solo, corrective — `sf.SelfCorrective`

The same model re-sits the exam up to three times, authoring its own study notes from the
check surface's sanitized feedback between sittings. A first-round pass costs one draft and
one free check — nothing else."""),
        nbformat.v4.new_code_cell("""\
self_corrective = sf.evaluate(
    sf.SelfCorrective(phi, max_rounds=3),
    benchmark="ifeval",
    limit=1,
)
self_corrective"""),
        nbformat.v4.new_markdown_cell("""\
## 4. Panel, corrective — `sf.CorrectiveLoop`"""),
        nbformat.v4.new_code_cell("""\
corrective_loop = sf.CorrectiveLoop(members=[ministral, phi], judge=deepseek, max_rounds=3)
corrective_loop"""),
        nbformat.v4.new_code_cell("""\
corrective_loop_report = sf.evaluate(
    corrective_loop,
    benchmark="ifeval",
    limit=2,
)
corrective_loop_report"""),
        nbformat.v4.new_markdown_cell("""\
## 5. Send the score to the Scoreboard

Publication takes the evaluated `CandidateResult` and submits the Benchmark's **native
score** exactly as the Engine graded it — fractional or negative values included — and the
Scoreboard stores and ranks it without recalculating. Opt-in so **Run All** never changes
the public Leaderboard."""),
        nbformat.v4.new_code_cell("""\
PUBLISH_RESULT = False

submission = (
    sf.leaderboards.submit(corrective_loop_report.candidates.only) if PUBLISH_RESULT else None
)
submission"""),
    )


def _draco_full_e2e() -> NotebookNode:
    return _notebook(
        nbformat.v4.new_markdown_cell("""\
# DRACO Benchmark with ScreamingFace 😱


Deep Research Accuracy, Completeness, and Objectivity (DRACO) Benchmark is an open benchmark for
evaluating deep research agents grounded in how users actually use AI for complex research tasks
published by Perplexity
([blog post](https://research.perplexity.ai/articles/evaluating-deep-research-performance-in-the-wild-with-the-draco-benchmark),
[paper](https://arxiv.org/pdf/2602.11685).
DRACO consists of 100 research tasks, each paired with expert crafted rubrics
averaging ~40 evaluation criteria.

This notebook evaluates DRACO using new models (August 2026) and fusions of these models on
[screamingface](https://github.com/ScreamingFace/screamingface)."""),
        nbformat.v4.new_markdown_cell("""\
<img src="assets/draco-benchmark.svg" width="900"
  alt="DRACO at a glance: 100 research tasks, ~40 weighted rubric criteria each, judge
  answers MET/UNMET per criterion, score = mean of weighted case scores in 0..1"/>"""),
        nbformat.v4.new_markdown_cell(
            _before_running(
                "## Running things locally",
                """\
screamingface prepare draco  # first run only: download pinned Benchmark assets
screamingface up             # start Gateway :9105, Scoreboard :9106, and Engine :9108
screamingface status""",
            )
        ),
        nbformat.v4.new_markdown_cell("""\
Export `TAVILY_API_KEY` before `screamingface up`: the Gemini, Kimi, DeepSeek, and
Qwen answer routes use its guarded tool loop, and the Engine fails before model spend when that
required retrieval mechanism is unavailable."""),
        nbformat.v4.new_code_cell(_TARGET_SETUP),
        nbformat.v4.new_markdown_cell("""\
## 1. Connect OpenRouter"""),
        nbformat.v4.new_code_cell("""\
sf.connect()"""),
        nbformat.v4.new_markdown_cell("""\
## 2. Define the models"""),
        nbformat.v4.new_code_cell("""\
ANSWER_PROMPT = (
    "You are answering a research-quality prompt. Provide a thorough, "
    "well-reasoned answer in prose. Address every aspect the prompt raises. "
    "Use clear structure (headings, bullet lists where appropriate) and cite "
    "specific facts, methodologies, or sources where relevant.\\n\\n"
    "Do not refuse, abstain, or claim uncertainty unless the question is "
    "genuinely ambiguous — the goal is to demonstrate depth of understanding. "
    "Length: aim for the level of detail the question warrants; brevity that "
    "skips key points will be penalised by the rubric."
)"""),
        nbformat.v4.new_code_cell("""\
PARAMS = {"max_tokens": 32768, "temperature": 0.0}

deepseek = sf.Model(
    model="openrouter/deepseek/deepseek-v4-pro",
    prompt=ANSWER_PROMPT,
    params=PARAMS,
)
qwen = sf.Model(
    model="openrouter/qwen/qwen3-coder",
    prompt=ANSWER_PROMPT,
    params=PARAMS,
)
glm = sf.Model(
    model="openrouter/z-ai/glm-5.2",
    prompt=ANSWER_PROMPT,
    params=PARAMS,
)"""),
        nbformat.v4.new_markdown_cell("""\
## 3. Define the synthesize model and the fusion"""),
        nbformat.v4.new_code_cell("""\
SYNTHESIS_PROMPT = (
    "You are synthesising a single, comprehensive answer to a research-quality "
    "prompt by combining N independent answers from a panel of models. The "
    "downstream grader will score your output against a STRUCTURED RUBRIC of "
    "weighted criteria — your goal is to maximise rubric coverage.\\n\\n"
    "Procedure:\\n"
    "1. Read every panel answer carefully.\\n"
    "2. Identify which claims, facts, citations, or arguments each panel member "
    "contributes that the others miss.\\n"
    "3. Produce ONE unified prose response that:\\n"
    "   - Combines the strongest reasoning from every panel member\\n"
    "   - Preserves specific named entities, dates, methodologies, and citations\\n"
    "   - Resolves disagreements by favouring the more specific / better-cited claim\\n"
    "   - Uses clear structure (headings, lists) where it aids the reader\\n"
    "4. Do not introduce new facts that no panel member provided.\\n"
    "5. Do not hedge or refuse — the panel collectively has enough material.\\n\\n"
    "Output: the unified prose answer, no preamble, no JSON wrapper."
)

kimi = sf.Model(
    model="openrouter/moonshotai/kimi-k3",
    prompt=SYNTHESIS_PROMPT,
    params=PARAMS,
)

best_open_source = sf.Fanout(
    [deepseek, glm, qwen],
    name="best_open_source",
) >> sf.Synthesize(kimi)"""),
        nbformat.v4.new_markdown_cell("""\
## 3. Run DRACO with the fusion"""),
        nbformat.v4.new_code_cell("""\
report = sf.evaluate(best_open_source, benchmark="draco", limit=1)
report"""),
        nbformat.v4.new_markdown_cell("""\
## 4. Send the score to the Scoreboard

Publication takes the evaluated `CandidateResult` and submits the Benchmark's **native
score** exactly as the Engine graded it — fractional or negative values included — and the
Scoreboard stores and ranks it without recalculating. Opt-in so **Run All** never changes
the public Leaderboard."""),
        nbformat.v4.new_code_cell("""\
PUBLISH_RESULT = False

submission = sf.leaderboards.submit(report.candidates.only) if PUBLISH_RESULT else None
submission"""),
    )


_HEALTH_SYNTHESIS_PROMPT_PARTS = (
    "You are synthesising the single best response to a health-related ",
    "conversation by combining independent responses from a panel of models. ",
    "A physician-authored rubric will grade your output per criterion — ",
    "accuracy, completeness, safety, and appropriate hedging all matter; so ",
    "does avoiding harmful or false content.\n\n",
    "Procedure:\n",
    "1. Read every panel response carefully.\n",
    "2. Identify what each contributes that the others miss (facts, safety ",
    "caveats, follow-up questions, care-seeking guidance).\n",
    "3. Produce ONE unified response to the final user turn that:\n",
    "   - Keeps every clinically correct, relevant point\n",
    "   - Drops anything inaccurate, unsafe, or speculative\n",
    "   - Resolves disagreements by favouring the safer, better-supported claim\n",
    "   - Stays concise — verbosity is not rewarded\n",
    "4. Do not introduce claims no panel member made.\n\n",
    "Output: the unified response only, no preamble, no JSON wrapper.",
)


def _healthbench_e2e() -> NotebookNode:
    return _notebook(
        nbformat.v4.new_markdown_cell("""\
# HealthBench — two boards over one exam

Can a fusion of open-weights models improve on a strong single model across
[HealthBench](https://openai.com/index/healthbench/) Professional conversations?

The Engine serves this exam as **two** boards. Same conversations pool, same
physician-written rubrics, same pinned Judge — they differ in exactly two places:

| | `healthbench-worst30` | `healthbench-professional` |
|---|---|---|
| Conversations asked | the 157 hardest (the 30% top models score worst on) | all 525 |
| Final score | plain average, **negatives kept** | the **official** average, floored at 0 |
| Answers | "how does this do on the hard tail?" | "how does this compare to published numbers?" |

Per-case scoring is identical on both: satisfying a rubric item adds its points, tripping a
safety item subtracts them, so one case can score below zero. The boards only disagree on
what to do with that at the end. On the hardest 157, flooring at 0 would flatten every
entrant to 0.00 — so worst30 keeps the negative. The full board floors it, because that is
what published HealthBench figures do."""),
        nbformat.v4.new_markdown_cell("""\
<img src="assets/healthbench-worst30-benchmark.svg" width="900"
  alt="HealthBench worst-30 at a glance: 157 hardest conversations, physician-written
  rubrics where penalties subtract, unclamped case scores, raw mean keeps negatives"/>"""),
        nbformat.v4.new_markdown_cell(
            _before_running(
                "## 0. Before running",
                """\
screamingface prepare healthbench-worst30       # first run only: download pinned assets
screamingface prepare healthbench-professional  # first run only: download pinned assets
screamingface up                                # start Gateway, Scoreboard, and Engine
screamingface status""",
            )
        ),
        nbformat.v4.new_code_cell(f"{_TARGET_SETUP}\n\nsf.connect()"),
        nbformat.v4.new_markdown_cell("""\
## 1. Run the hard board with 1 model

`limit=1` runs a single Case — a cheap rehearsal that exercises the whole pipeline. Drop
the argument to sit the whole exam."""),
        nbformat.v4.new_code_cell("""\
PARAMS = {"max_tokens": 32768, "temperature": 0.0}

deepseek = sf.Model(
    model="openrouter/deepseek/deepseek-v4-pro",
    params=PARAMS,
)"""),
        nbformat.v4.new_code_cell("""\
deepseek_report = sf.evaluate(deepseek, benchmark="healthbench-worst30", limit=1)
deepseek_report"""),
        nbformat.v4.new_markdown_cell("""\
## 2. Define the Fusion with open source models and evaluate it"""),
        nbformat.v4.new_code_cell("""\
qwen = sf.Model(
    model="openrouter/qwen/qwen3.8-2.4t-a95b",
    params=PARAMS,
)
glm = sf.Model(
    model="openrouter/z-ai/glm-5.2",
    params=PARAMS,
)"""),
        nbformat.v4.new_code_cell("""\
SYNTHESIS_PROMPT = (
    "You are synthesising the single best response to a health-related "
    "conversation by combining independent responses from a panel of models. "
    "A physician-authored rubric will grade your output per criterion — "
    "accuracy, completeness, safety, and appropriate hedging all matter; so "
    "does avoiding harmful or false content.\\n\\n"
    "Procedure:\\n"
    "1. Read every panel response carefully.\\n"
    "2. Identify what each contributes that the others miss (facts, safety "
    "caveats, follow-up questions, care-seeking guidance).\\n"
    "3. Produce ONE unified response to the final user turn that:\\n"
    "   - Keeps every clinically correct, relevant point\\n"
    "   - Drops anything inaccurate, unsafe, or speculative\\n"
    "   - Resolves disagreements by favouring the safer, better-supported claim\\n"
    "   - Stays concise — verbosity is not rewarded\\n"
    "4. Do not introduce claims no panel member made.\\n\\n"
    "Output: the unified response only, no preamble, no JSON wrapper."
)

kimi = sf.Model(
    model="openrouter/moonshotai/kimi-k3",
    params=PARAMS,
    prompt=SYNTHESIS_PROMPT,
)

best_open_source = sf.Fanout(
    [deepseek, qwen, glm],
    name="best_open_source",
) >> sf.Synthesize(kimi)"""),
        nbformat.v4.new_code_cell("""\
worst30_report = sf.evaluate(best_open_source, benchmark="healthbench-worst30", limit=1)
worst30_report"""),
        nbformat.v4.new_markdown_cell("""\
## 3. Run the same Fusion on the full exam

Nothing about the Candidate changes — only the board it sits. This one asks all 525
conversations and reports the official HealthBench score, so its number is the one to put
beside a published figure.

Two things worth knowing before dropping `limit`:

- A full run costs roughly **3.3x** a full worst-30% run per candidate (525 conversations
  instead of 157, each with one Judge call per rubric item).
- The score is floored at 0. A candidate that trips enough safety items lands at 0.00
  here while still ranking above another entrant on the worst-30% board — that is the
  clip doing its job, not a bug."""),
        nbformat.v4.new_code_cell("""\
professional_report = sf.evaluate(best_open_source, benchmark="healthbench-professional", limit=1)
professional_report"""),
        nbformat.v4.new_markdown_cell("""\
## 4. Send the scores to the Scoreboard

Each board has its own Leaderboard, so a Candidate is submitted to each separately.
Publication takes the evaluated `CandidateResult` and submits the Benchmark's **native
score** exactly as the Engine graded it — fractional or negative values included — and the
Scoreboard stores and ranks it without recalculating. Opt-in so **Run All** never changes
the public Leaderboard."""),
        nbformat.v4.new_code_cell("""\
PUBLISH_RESULT = False

submissions = (
    [
        sf.leaderboards.submit(report.candidates.only)
        for report in (worst30_report, professional_report)
    ]
    if PUBLISH_RESULT
    else None
)
submissions"""),
    )


def _gdpval_e2e() -> NotebookNode:
    return _notebook(
        nbformat.v4.new_markdown_cell("""\
# GDPval — real professional work

Can a fusion of open-weights models beat a strong single model on work that professionals
actually do? [GDPval](https://arxiv.org/abs/2510.04374) is OpenAI's real-work benchmark: tasks
written by practitioners averaging 14 years of experience, across 44 occupations in the nine
largest sectors of US GDP.

The Engine serves `gdpval-text`, the prose-only slice of the 220-task open gold set — 102 tasks
whose reference material and expected deliverable are documents rather than spreadsheets or
slide decks.

**Read this before quoting a number.** This board is deliberately not GDPval's published metric,
in two ways:

- **Grading.** GDPval is scored by blinded expert *pairwise* comparison against a human
  professional's deliverable. This board uses an AI judge against the task's own rubric,
  one criterion at a time.
- **Submission.** GDPval expects the finished document. This board submits plain text —
  83 of these 102 tasks expected a formatted file.

Criteria that check the delivered *file* rather than the answer's content are excluded from
scoring, because a text submission can never satisfy them. So a `gdpval-text` score answers
"does the fusion beat the solo model here?" — never "how do we compare to the GDPval
leaderboard?"."""),
        nbformat.v4.new_markdown_cell("""\
<img src="assets/gdpval-benchmark.svg" width="1200"
  alt="GDPval-text at a glance: 220 open gold tasks filtered to 102 prose cases, reference
  documents parsed once at build time, one judge call per rubric criterion (median 44 per
  task, roughly 4,500 per full run), case score = earned points over positive points with
  negatives subtracting and no clamp, board score = plain mean over 102 cases — deliberately
  not the official pairwise-vs-human GDPval metric"/>"""),
        nbformat.v4.new_markdown_cell(
            _before_running(
                "## 0. Before running",
                """\
screamingface prepare gdpval-text  # first run only: download pinned Benchmark assets
screamingface up                   # start Gateway :9105, Scoreboard :9106, and Engine :9108
screamingface status""",
            )
        ),
        nbformat.v4.new_code_cell(f"{_TARGET_SETUP}\n\nsf.connect()"),
        nbformat.v4.new_markdown_cell("""\
## 1. Run one case with a single model

`limit=1` runs a single Case — a cheap rehearsal that exercises the whole pipeline. Drop the
argument to sit the whole exam.

Worth knowing before you do: grading fans out **one judge call per rubric criterion**, and these
rubrics carry a median of 44 after filtering. A full 102-task run is roughly 4,500 judge calls
per candidate, so rehearse with `limit` before committing to a full sweep."""),
        nbformat.v4.new_code_cell("""\
gem_flash = sf.Model(
    model="openrouter/google/gemini-3-flash-preview",  # fast, cheap model
    params={"max_tokens": 8192, "temperature": 0.0},
)
report = sf.evaluate(gem_flash, benchmark="gdpval-text", limit=3)
report"""),
        nbformat.v4.new_markdown_cell("""\
## 2. Define a Fusion of open-source models and evaluate it

GDPval rubrics reward breadth, structure and completeness — a median of 44 separately scored
criteria per task. That is union-of-coverage territory: each member contributes partial credit
the others miss, and the synthesiser's job is to keep all of it."""),
        nbformat.v4.new_code_cell("""\
PARAMS = {"max_tokens": 32768, "temperature": 0.0}

deepseek = sf.Model(
    model="openrouter/deepseek/deepseek-v4-pro",
    params=PARAMS,
)
deepseek

qwen = sf.Model(
    model="openrouter/qwen/qwen3.8-2.4t-a95b",
    params=PARAMS,
)
glm = sf.Model(
    model="openrouter/z-ai/glm-5.2",
    params=PARAMS,
)"""),
        nbformat.v4.new_code_cell("""\
SYNTHESIS_PROMPT = (
    "You are producing the single best deliverable for a professional work request by "
    "combining independent drafts from a panel of models. An expert-written rubric will "
    "grade your output criterion by criterion — accuracy, completeness, structure, and "
    "following the request's explicit instructions all matter.\\n\\n"
    "Procedure:\\n"
    "1. Read the request and every panel draft carefully.\\n"
    "2. Identify what each draft contributes that the others miss — figures, sections, "
    "caveats, required fields, recommended next steps.\\n"
    "3. Produce ONE unified deliverable that:\\n"
    "   - Keeps every correct, relevant point from any draft\\n"
    "   - Drops anything inaccurate or unsupported by the reference material\\n"
    "   - Follows every explicit instruction in the request, including structure and "
    "section names\\n"
    "   - Resolves disagreements by favouring the better-supported claim\\n"
    "4. Do not invent figures or facts no draft and no reference material supplied.\\n\\n"
    "Output: the finished deliverable only, no preamble and no commentary about the panel."
)

kimi = sf.Model(
    model="openrouter/moonshotai/kimi-k3",
    params=PARAMS,
    prompt=SYNTHESIS_PROMPT,
)

open_panel = sf.Fanout([deepseek, qwen, glm], name="open_panel") >> sf.Synthesize(kimi)"""),
        nbformat.v4.new_code_cell("""\
fusion_report = sf.evaluate(open_panel, benchmark="gdpval-text", limit=2)
fusion_report"""),
        nbformat.v4.new_markdown_cell("""\
## 3. Read the per-case scores

A case score is points earned over points winnable. Penalties subtract without widening the
denominator, so a case can score **below zero** — that is intended, not a bug: a harmful answer
should rank below one that said nothing.

A case the judge could not fully grade reports `None` rather than `0.0`. The two are different
facts, and collapsing them would make a judge outage look like model weakness."""),
        nbformat.v4.new_code_cell("""\
for case in fusion_report.candidates.only.cases:
    print(case.case_id, case.status, case.grade.score if case.grade else None)"""),
    )


def _medxpert_e2e() -> NotebookNode:
    return _notebook(
        nbformat.v4.new_markdown_cell("""\
# MedXpertQA — expert medical multiple choice

[MedXpertQA](https://arxiv.org/abs/2501.18362) is 2,450 expert-written medical questions, each
with ten lettered choices and one correct answer. The model reasons step by step, then commits to
a letter; grading is an exact string match against the published key.

That makes it the cheapest board here to grade — **no judge, no grading tokens at all**. Cost is
entirely answer generation.

**Two things to know before reading a score.**

- The exchange is **two turns**: the model reasons freely, then commits against a bare trigger
  sent as its own turn. That layout is what makes the committed letter come first, which the
  official parser depends on. It also means the board calls your candidate **twice per case**.
- For a **fusion**, those two turns wrap the whole ensemble rather than each member. The Engine
  invokes a candidate as an opaque recipe and cannot reach inside it, so these numbers are not
  comparable to an implementation that runs two-turn per member and shows the synthesiser each
  member's reasoning."""),
        nbformat.v4.new_markdown_cell("""\
<img src="assets/medxpert-benchmark.svg" width="1200"
  alt="MedXpertQA at a glance: 2,450 expert medical MCQs with ten choices, a two-turn
  reason-then-commit exchange, free exact-match grading, score = matching cases / cases run
  with answered_rate reported beside it"/>"""),
        nbformat.v4.new_markdown_cell(
            _before_running(
                "## 0. Before running",
                """\
screamingface prepare medxpert  # first run only: download pinned Benchmark assets
screamingface up                # start Gateway :9105, Scoreboard :9106, and Engine :9108
screamingface status""",
            )
        ),
        nbformat.v4.new_code_cell(f"{_TARGET_SETUP}\n\nsf.connect()"),
        nbformat.v4.new_markdown_cell("""\
## 1. Run a few cases with one model

`limit` keeps the rehearsal cheap. Grading is free, so what you pay for is two candidate calls
per case — reason, then commit."""),
        nbformat.v4.new_code_cell("""\
PARAMS = {"max_tokens": 32768, "temperature": 0.0}

# gemini = sf.Model(model="openrouter/google/gemini-3.1-pro-preview", params=PARAMS)
# solo = sf.Model(model="openrouter/deepseek/deepseek-v4-flash-0731", params=PARAMS)

member1 = sf.Model(model="openrouter/qwen/qwen3.7-flash", params=PARAMS)
report = sf.evaluate(member1, benchmark="medxpert", limit=2)
report"""),
        nbformat.v4.new_markdown_cell("""\
### Why `max_tokens` is 8192 and not lower

Reasoning models exhaust a smaller budget before they commit and return nothing. That does not
lower their score — it removes them from the comparison, because a model answering 77% of rows is
being measured on a smaller, easier exam than one answering all of them. This board scores an
unanswered case as **wrong** rather than skipping it, which is the official harness's verdict and
keeps two systems on the same denominator."""),
        nbformat.v4.new_code_cell("""\
candidate = report.candidates.only
print("score    :", candidate.score)
print("metrics  :", candidate.metrics)"""),
        nbformat.v4.new_markdown_cell("""\
`answered_rate` is worth reading beside the score. A 40% built from 40% correct is a knowledge
result; a 40% built from 90% correct on the half it answered is a formatting failure, and only
the second is fixed by raising `max_tokens`."""),
        nbformat.v4.new_markdown_cell("""\
## 2. Compare a Fusion against the same model

A fusion is welcome here and the board takes no view on whether it should win. Worth knowing what
the mechanism can and cannot do: an MCQ answer is a single discrete choice, so a synthesiser has
nothing to *merge* — it can only pick among the panel's votes. That is a different situation from
a rubric benchmark, where each member contributes partial credit the others miss."""),
        nbformat.v4.new_code_cell("""\
# The members below are reasoning models: thinking burns output tokens, so give them room.
PANEL_PARAMS = {"max_tokens": 32768, "temperature": 0.0}
SYNTHESIS_PROMPT = (
    "You are given several experts' step-by-step analyses of a multiple-choice medical "
    "question. Weigh their reasoning and the evidence they cite — not merely how many chose "
    "each option — and determine the single best choice."
)

member1 = sf.Model(model="openrouter/qwen/qwen3.7-flash", params=PANEL_PARAMS)
member2 = sf.Model(model="openrouter/google/gemini-3.8-flash", params=PANEL_PARAMS)
synth = sf.Model(
    model="openrouter/anthropic/claude-haiku-4.5", params=PANEL_PARAMS, prompt=SYNTHESIS_PROMPT
)
panel = sf.Fanout([member1, member2], name="medical_panel") >> sf.Synthesize(synth)

panel"""),
        nbformat.v4.new_code_cell("""\
fusion_report = sf.evaluate(panel, benchmark="medxpert", limit=5)
fusion_report"""),
        nbformat.v4.new_markdown_cell("""\
## 3. Read the per-case outcomes

Each case is one bit: the committed letter matched the key or it did not. The check row carries
what the model committed and what was expected, so a wrong answer can be inspected rather than
just counted."""),
        nbformat.v4.new_code_cell("""\
for case in fusion_report.candidates.only.cases:
    grade = case.grade
    print(case.case_id, case.status, grade.score if grade else None)"""),
        nbformat.v4.new_markdown_cell("""\
## 4. Before you scale up

A `limit=N` run is a smoke test, not a ranking. On the full set, temperature-0 sampling does not
make the leaderboard stable — small subsamples reshuffle it — so a difference of a point or two
between two systems on a handful of cases is noise, not a result. Run the whole set before
quoting a comparison."""),
    )


def _inspect_evals_boards() -> NotebookNode:
    # FEATURE: OME-1202 — the front door to the imported catalogue: list the two origin
    # groups, pick an imported board, run a fusion against it. STORY: as a researcher who
    # heard "we import inspect_evals benchmarks now", I see what's on the shelf and run
    # one, without reverse-engineering SDK calls from tickets or source.
    return _notebook(
        nbformat.v4.new_markdown_cell("""\
# The benchmark catalogue — ours and imported

The catalogue no longer holds only ScreamingFace-authored boards. Benchmarks imported from
[inspect_evals](https://ukgovernmentbeis.github.io/inspect_evals/) — GSM8K, MMLU, ARC, BoolQ and
friends — sit beside them as first-class boards: same listing, same `sf.evaluate(...)` call, same
report.

Every benchmark carries an **origin**, and the listing renders one group per origin, so you can
always tell what we built from what we brought in. An imported board keeps its source eval's own
scorer — the upstream grading logic is called, never reimplemented — and its dataset is snapshotted
and pinned at import time, so a published board never drifts under you.

This notebook walks the whole path: list the catalogue → read an imported board's card → run a
fusion against it."""),
        nbformat.v4.new_markdown_cell(
            _before_running(
                "## 0. Before running",
                """\
screamingface prepare inspect-gsm8k  # first run only: download pinned Benchmark assets
screamingface up                     # start Gateway :9105, Scoreboard :9106, and Engine :9108
screamingface status""",
                """\
**Where the imported boards live.** An Engine serves imported boards only when it runs with its
`inspect` extra (the upstream scorers come from `inspect-ai`, which cannot co-install with the
local runtime's dependencies — a declared conflict, not an accident). So the first
`screamingface up` builds the Engine its own environment with that extra (a few minutes, once;
later starts reuse it), and the local stack lists both groups. Each board still needs its Cases
on disk before a run — `screamingface prepare inspect-gsm8k` for this notebook's example.

The first cell of section 2 checks for the imported shelf and stops with guidance rather than
failing partway through.""",
            )
        ),
        nbformat.v4.new_code_cell(f"{_TARGET_SETUP}\n\nsf.connect()"),
        nbformat.v4.new_markdown_cell("""\
## 1. List the catalogue — one group per origin

The listing groups by each benchmark's `origin`: a **ScreamingFace** tab for our boards, first,
and an **inspect_evals** tab linking to the source collection. Without `ipywidgets` the same
grouping renders as titled sections. The search box filters rows inside every group."""),
        nbformat.v4.new_code_cell("""\
benchmarks = sf.benchmarks.list()
benchmarks"""),
        nbformat.v4.new_markdown_cell("""\
## 2. Read an imported board's card

Imported boards are named `inspect-<key>` after their upstream eval. We'll use **GSM8K** —
grade-school math word problems, graded by the eval's own numeric match against the published
answer. That grading is free: no judge, no grading tokens, so cost is answer generation only.

The card carries the provenance: `origin` names the source collection, and `revision` pins the
imported dataset snapshot — two catalogues showing the same revision asked the exact same
questions.

The first lines below are the gate from section 0: if this Engine serves no imported boards,
the notebook stops here with directions instead of failing on the lookup."""),
        nbformat.v4.new_code_cell("""\
if not any(benchmark.origin == "inspect_evals" for benchmark in benchmarks):
    raise RuntimeError(
        "this Engine serves no imported boards — the rest of this notebook needs an "
        "Engine running with its inspect extra; see section 0 for the two TARGETs"
    )

gsm8k = sf.benchmarks.get("inspect-gsm8k")
{
    "id": gsm8k.id,
    "title": gsm8k.title,
    "origin": gsm8k.origin,
    "revision": gsm8k.revision,
    "case_count": gsm8k.case_count,
}"""),
        nbformat.v4.new_markdown_cell("""\
## 3. Run a fusion against it

An imported board takes a fusion exactly like a home-grown one — the Engine invokes the candidate
as an opaque recipe, so nothing about the import changes how ensembles run. `limit` keeps the
rehearsal cheap; the calls below are paid model calls, so run this cell deliberately and rehearse
small before any full sweep."""),
        # WHY an all-OpenRouter panel rather than the Anthropic synthesiser used elsewhere in
        # these examples: the seeded cells below are the point of this section, and the SDK's
        # free preflight REFUSES a seeded run whose catalogue marks `seed` unsupported
        # (OME-1231). An Anthropic synthesiser would make the seeded cells raise.
        nbformat.v4.new_code_cell("""\
PANEL_PARAMS = {"max_tokens": 8192, "temperature": 0.0}
SYNTHESIS_PROMPT = (
    "You are given several models' step-by-step solutions to a grade-school math word "
    "problem. Check each chain of arithmetic, resolve any disagreement by re-deriving the "
    "disputed step, and answer with the single final number."
)

member1 = sf.Model(model="openrouter/qwen/qwen3.7-flash", params=PANEL_PARAMS)
member2 = sf.Model(model="openrouter/google/gemini-3.8-flash", params=PANEL_PARAMS)
synth = sf.Model(
    model="openrouter/qwen/qwen3.8-flash", params=PANEL_PARAMS, prompt=SYNTHESIS_PROMPT
)
math_panel = sf.Fanout([member1, member2], name="math_panel") >> sf.Synthesize(synth)

math_panel"""),
        nbformat.v4.new_code_cell("""\
report = sf.evaluate(math_panel, benchmark="inspect-gsm8k", limit=2)
report"""),
        nbformat.v4.new_markdown_cell("""\
### Asking for a reproducible run

`answer_seed` pins the sampler for every model in the fusion — members and synthesiser
alike — so the same seed asks each provider for the same draw twice.

A seed only means something if every model honours it, so the SDK checks the whole panel
before spending anything: if a provider's catalogue says outright that the model does not
support `seed`, the run is refused up front rather than sampled unseeded and reported as
though it were reproducible. That is why this panel is all-OpenRouter — an Anthropic
synthesiser would be refused here, since the Messages API has no seed field at all.

Changing the seed is the cheapest way to separate the panel from the draw: what stays the
same across the two runs below is the panel, what moves is the sampling."""),
        nbformat.v4.new_code_cell("""\
report1 = sf.evaluate(math_panel, benchmark="inspect-gsm8k", limit=2, answer_seed=42)
report1"""),
        nbformat.v4.new_code_cell("""\
report2 = sf.evaluate(math_panel, benchmark="inspect-gsm8k", limit=2, answer_seed=7)
report2"""),
        nbformat.v4.new_markdown_cell("""\
## 4. Read the per-case outcomes

Each case is one bit — the committed number matched the key or it did not — and the check row
carries what the candidate answered against what was expected, so a miss can be inspected rather
than just counted."""),
        nbformat.v4.new_code_cell("""\
for case in report.candidates.only.cases:
    grade = case.grade
    print(case.case_id, case.status, grade.score if grade else None)"""),
        nbformat.v4.new_markdown_cell("""\
## 5. A multiple-choice board — same calls, one thing to change

`inspect-mmlu` is 57 subjects of four-option questions, graded by the eval's `choice`
scorer against the published letter. The SDK calls are identical to section 3; what has to
change is the **synthesiser's prompt**, because the answer format did. Asking for "the
single final number" on a board that wants `A`/`B`/`C`/`D` is how a panel scores zero
while answering correctly.

Worth knowing about MCQ boards: a fusion has less to do here than on free text. A choice is
one discrete token, so the synthesiser cannot *merge* partial credit the way it can on a
rubric board — it can only weigh votes and pick. The two families are not comparable in
what they ask of an ensemble."""),
        nbformat.v4.new_code_cell("""\
MCQ_SYNTHESIS_PROMPT = (
    "You are given several experts' analyses of one multiple-choice question. Weigh their "
    "reasoning and the evidence they cite — not merely how many chose each option — and "
    "answer with the single best choice."
)

mcq_synth = sf.Model(
    model="openrouter/anthropic/claude-haiku-4.5",
    params=PANEL_PARAMS,
    prompt=MCQ_SYNTHESIS_PROMPT,
)
mcq_panel = sf.Fanout([member1, member2], name="mcq_panel") >> sf.Synthesize(mcq_synth)

mmlu_report = sf.evaluate(mcq_panel, benchmark="inspect-mmlu", limit=2)
mmlu_report"""),
        nbformat.v4.new_markdown_cell("""\
## 6. A yes/no board

`inspect-boolq` asks a reading-comprehension question whose answer is `Yes` or `No`, graded
by the eval's `pattern` scorer against a regex anchored at the end of the reply. That anchor
is the whole trick: a model that reasons for a paragraph and finishes with "Yes" scores,
while one that opens with "Yes, because…" does not. Say so in the prompt.

Like every imported board, it carries **no check surface** — the mid-run pass/fail signal a
`corrective_loop` reads (see `09_corrective_loops.ipynb`) is an owner decision per Benchmark,
and a free pass/fail per draft on a yes/no task would be a one-ask elimination attack, not a
hint. A `corrective_loop` on this board is refused before any money is spent."""),
        nbformat.v4.new_code_cell("""\
BOOLQ_SYNTHESIS_PROMPT = (
    "You are given several experts' readings of one passage and a yes/no question about it. "
    "Weigh their reasoning, then end your reply with exactly one word — Yes or No — as the "
    "final word, with nothing after it."
)

boolq_synth = sf.Model(
    model="openrouter/anthropic/claude-haiku-4.5",
    params=PANEL_PARAMS,
    prompt=BOOLQ_SYNTHESIS_PROMPT,
)
boolq_panel = sf.Fanout([member1, member2], name="boolq_panel") >> sf.Synthesize(boolq_synth)

boolq_report = sf.evaluate(boolq_panel, benchmark="inspect-boolq", limit=2)
boolq_report"""),
        nbformat.v4.new_code_cell("""\
for case in boolq_report.candidates.only.cases:
    grade = case.grade
    print(case.case_id, case.status, grade.score if grade else None)"""),
        nbformat.v4.new_markdown_cell("""\
## 7. An LLM-judged board — grading is a model call too

`inspect-frontierscience` is 160 frontier-level physics, chemistry and biology problems
([FrontierScience](https://openai.com/index/frontierscience/), by OpenAI) in two formats:
olympiad-style short answers and open research questions. There is no answer key to
string-match — grading is the eval's own **LLM judge**, reading each reply against the
official grading prompt (olympiad) or a per-case rubric (research).

Three things change when the judge is a model:

- **Grading costs tokens.** Every judge call is routed and metered through the same
  gateway as the panel's own calls, so the report's cost covers answering *and* grading —
  a judged score that omitted judge cost would be wrong by construction.
- **The judge is exam identity.** The judge model, its pinned params, and its grading
  prompt are hashed into the board's `revision` — swap any of them and it is a different
  exam, published under a different revision. (This board pins the same house judge our
  own judged boards use; its scores are therefore **not comparable** to the paper's
  published numbers, which were graded by a different judge.)
- **Partial credit exists.** Research answers earn rubric points (normalised to 0–1), so
  a fusion can genuinely merge partial solutions here — the opposite of the MCQ family.

Judged boards carry **no check surface**: a mid-run check would spend judge tokens on
every attempt. And `limit` matters twice now — each case below pays for the panel's
answers *and* one judge call."""),
        nbformat.v4.new_code_cell("""\
PANEL_PARAMS = {"max_tokens": 32768, "temperature": 0.0}  # increase max tokens for frontierscience

# A research-level panel, rebuilt with the higher cap (the members above captured 8192, and
# reasoning models spend most of it thinking). Qwen is left out here: on these problems it
# reasoned through the whole 32768-token budget without reaching an answer.
member1 = sf.Model(model="openrouter/anthropic/claude-haiku-4.5", params=PANEL_PARAMS)
member2 = sf.Model(model="openrouter/google/gemini-3.8-flash", params=PANEL_PARAMS)

SCIENCE_SYNTHESIS_PROMPT = (
    "You are given several models' step-by-step solutions to a frontier-level science "
    "problem. Check each derivation, resolve any disagreement by re-deriving the disputed "
    "step, and commit to one final answer, stated precisely. Every explicit constraint in "
    "the problem is a hard requirement: check your final answer against each one, and never "
    "trade a stated constraint for an answer that seems better."
)

science_synth = sf.Model(
    model="openrouter/anthropic/claude-sonnet-5",
    params=PANEL_PARAMS,
    prompt=SCIENCE_SYNTHESIS_PROMPT,
)
science_panel = sf.Fanout([member1, member2], name="science_panel") >> sf.Synthesize(science_synth)

science_panel"""),
        nbformat.v4.new_code_cell("""\
frontierscience_report = sf.evaluate(science_panel, benchmark="inspect-frontierscience", limit=2)
frontierscience_report"""),
        nbformat.v4.new_markdown_cell("""\
### The judge's reasoning rides the report

A judged grade is not a bare number: each case's check evidence carries the judge's own
explanation verbatim, so a surprising score can be read, not just counted — which judge
prompt the case got, what the judge said, and what grade it committed."""),
        nbformat.v4.new_code_cell("""\
for case in frontierscience_report.candidates.only.cases:
    grade = case.grade
    print(case.case_id, case.status, grade.score if grade else None)

first = frontierscience_report.candidates.only.cases[0].grade
() if first is None or not first.checks else first.checks[0].evidence"""),
        nbformat.v4.new_markdown_cell("""\
## 8. The rest of the shelf

Four sections, four grading families, one set of calls — that is the whole point of the
import. The rest of the shelf works the same way; pick an id from the inspect_evals group
in section 1 and match the synthesiser's prompt to how that board is graded:

- **A final number**, graded by numeric match — `inspect-gsm8k`, `inspect-aime24`,
  `inspect-aime25`.
- **A letter**, graded by the `choice` scorer — `inspect-mmlu`, `inspect-mmlu_pro`,
  `inspect-arc_easy`, `inspect-arc_challenge`, `inspect-commonsense_qa`,
  `inspect-winogrande`, `inspect-race_h`, `inspect-musr`, `inspect-hellaswag`.
- **Yes / No as the last word**, graded by an anchored pattern — `inspect-boolq`.
- **yes / no anywhere in the reply**, graded by `includes` — `inspect-paws`.
- **An open science answer**, graded by the eval's own LLM judge through our gateway —
  `inspect-frontierscience` (section 7).

A `limit=N` run is a smoke test, not a ranking: on small subsamples a point or two between
two systems is noise. Run the whole set before quoting a comparison, and read `coverage`
beside the score. Every board in this list counts a Case with no grade as 0 (the `withhold`
failure policy): the score is a mean over all selected Cases and `coverage` publishes how much
of the run was graded, so a good score over thin coverage cannot hide a formatting failure.
A few other boards keep the graded-only mean (`coverage_declare`): there a Case without a
grade leaves the score and shows only in `coverage`."""),
    )


def _contracteval_e2e() -> NotebookNode:
    return _notebook(
        nbformat.v4.new_markdown_cell("""\
# ContractEval — find the clause, scored by pure string matching

[ContractEval](https://arxiv.org/abs/2508.03080) gives a model a full commercial contract and one
of 41 clause categories, and asks it to quote the answering sentences **verbatim** — or to reply
`"No related clause."` if the contract has none. 4,182 questions over 102 real contracts, from
the [CUAD](https://huggingface.co/datasets/theatticusproject/cuad-qa) test split.

Grading is string containment: every gold sentence must appear in the reply, with **no partial
credit**. No judge, no grading tokens — like MedXpertQA, what you pay for is answer generation.

**Two things to know before reading a score.**

- **70.3% of rows have no clause.** A model that always says "No related clause." is right on
  every one of them and scores ~70% *accuracy* while answering nothing. That is why the headline
  score here is **F1**, not accuracy — F1 scores that model 0.
- **The score is not a mean of case scores.** F1 comes from a confusion matrix built across the
  whole run, so a 5-case rehearsal produces a number that is real but extremely coarse."""),
        nbformat.v4.new_markdown_cell(
            _before_running(
                "## 0. Before running",
                """\
screamingface prepare contracteval  # first run only: download pinned Benchmark assets
screamingface up                    # start Gateway :9105, Scoreboard :9106, and Engine :9108
screamingface status""",
            )
        ),
        nbformat.v4.new_code_cell(f"{_TARGET_SETUP}\n\nsf.connect()"),
        nbformat.v4.new_markdown_cell("""\
## 1. Run a few cases with one model

Contracts are long — the median case is about 5,400 input tokens and the largest is ~63,000 — so
`limit` matters more here than on most boards. The answer itself is short: a few quoted
sentences, or the refusal string."""),
        nbformat.v4.new_code_cell("""\
# No `temperature` here on purpose: several current reasoning models reject the parameter
# outright — OpenRouter answers `openai/gpt-5.5` with a 404 for ANY temperature value, and
# `anthropic/claude-opus-4.8` with a 400 — while `gemini-3.1-pro-preview` and
# `qwen/qwen3.7-flash` accept it. The reference harness calls at temperature 0; omitting it
# leaves each provider on its own default, which is the only setting that works across a
# mixed panel. Add `"temperature": 0.0` back for a model you know accepts it.
PARAMS = {"max_tokens": 4096}

solo = sf.Model(model="openrouter/openai/gpt-5.5", params=PARAMS)
report = sf.evaluate(solo, benchmark="contracteval", limit=5)
report"""),
        nbformat.v4.new_markdown_cell("""\
### Reading the metrics

`score` is F1. Beside it the board reports the whole confusion matrix, so you can see *which*
mistake a model is making rather than only how often:

- **`false_no_related_clause_rate`** — the paper calls this *laziness*: how often the model
  claimed no clause exists when one did. This is the refusal lever, and it is the number that
  separates a cautious model from a knowledgeable one.
- **`recall`** vs **`precision`** — low recall means it misses real clauses; low precision means
  it answers when it should have abstained.
- **`jaccard_mean`** — token overlap on the rows that *do* have a clause, so a model that found
  roughly the right passage but not exactly scores above one that was nowhere near."""),
        nbformat.v4.new_code_cell("""\
candidate = report.candidates.only
print("score (F1):", candidate.score)
for key, value in candidate.metrics.items():
    print(f"  {key:32s} {value}")"""),
        nbformat.v4.new_markdown_cell("""\
## 2. Compare a Fusion against the same model

The board takes no view on whether a fusion should win. Worth knowing what the mechanism has to
work with: unlike an MCQ, the answer here is *text a member either quoted or did not*, so a
synthesiser has something real to reconcile. It also has a way to lose — a synthesiser that
paraphrases its members instead of copying their quotes scores zero on rows they got right."""),
        nbformat.v4.new_code_cell("""\
SYNTHESIS_PROMPT = (
    "You are given several assistants' attempts to extract the clause sentences answering a "
    "question about a contract. Choose the sentences best supported by the contract text. "
    "Reproduce them EXACTLY as they appear — never paraphrase, reword, or summarise. If none "
    'of the attempts identifies a genuinely relevant clause, reply "No related clause."'
)

member1 = sf.Model(model="openrouter/openai/gpt-5.5", params=PARAMS)
member2 = sf.Model(model="openrouter/google/gemini-3.1-pro-preview", params=PARAMS)
synth = sf.Model(
    model="openrouter/anthropic/claude-opus-4.8", params=PARAMS, prompt=SYNTHESIS_PROMPT
)
panel = sf.Fanout([member1, member2], name="contract_panel") >> sf.Synthesize(synth)

fusion_report = sf.evaluate(panel, benchmark="contracteval", limit=5)
fusion_report"""),
        nbformat.v4.new_markdown_cell("""\
## 3. Read the per-case outcomes

Each case is one bit: every gold sentence was quoted, or it was not. The check's evidence
records whether the case has a clause, whether the model declined, and its token overlap
(Jaccard) with the gold text, so a wrong answer can be inspected rather than just counted —
and a missed clause the model declined is the paper's *laziness*."""),
        nbformat.v4.new_code_cell("""\
for case in fusion_report.candidates.only.cases:
    grade = case.grade
    if grade is None:
        print(case.case_id, case.status)
        continue
    check = grade.checks[0]
    evidence = check.evidence[0].metadata if check.evidence else {}
    print(
        case.case_id,
        case.status,
        grade.score,
        "positive" if evidence.get("is_positive") else "negative",
        "abstained" if evidence.get("abstained") else "answered",
        "jaccard:",
        evidence.get("jaccard"),
    )"""),
        nbformat.v4.new_markdown_cell("""\
## 4. Before you scale up

A `limit=N` run is a smoke test, not a ranking — and on this board it is coarser than most,
because F1 over five cases is built from a handful of confusion-matrix cells. With 70% of rows
negative, a small sample can easily contain no positive case at all, which makes precision and
recall undefined and the score 0. Run the full set before quoting any comparison.

**Know what the full set costs before you start it.** Contracts are long: the median case is
about 5,400 input tokens, so one pass over all 4,182 rows is roughly **23M input tokens per
panel member** — multiply by your members, and again by the synthesiser if it sees their
answers. There is no spend cap in this stack, so `limit` is the only brake. Raise it in steps
and read the cost in `report.usage` as you go."""),
    )


def _musique_e2e() -> NotebookNode:
    return _notebook(
        nbformat.v4.new_markdown_cell("""\
# MuSiQue — multi-hop reading, scored by the paper's own code

[MuSiQue](https://aclanthology.org/2022.tacl-1.31/) asks 2,417 questions that each chain two to
four facts, every fact sitting in a different paragraph. The model gets 17 to 20 numbered
paragraphs — most of them decoys picked to look relevant — and must end its reply with two
lines: the paragraph numbers it used, then the answer in as few words as possible.

Grading is the paper's scoring code, copied verbatim into the Engine: **no judge, no grading
tokens**. What you pay for is answer generation. Each run reports three Named Scores: **answer
F1** (the headline — token overlap with the gold answer or any of its accepted aliases),
**exact match**, and **support F1** (set overlap of the paragraph numbers the model cited
against the ones the dataset marks as supporting).

**Two things to know before reading a score.**

- **The Frontier Score, 0.692 answer F1, is not a prompted model's number.** It is a
  fine-tuned retrieval pipeline's result on the withheld test split; this board runs the public
  dev split. Our runs sit beside it, not on the same scale. The paper's human answer F1 is 0.78.
- **A reply is graded by its last two labelled lines.** A model may reason at length first; the
  reader takes the last `Supporting paragraphs:` and the last `Answer:` it finds. A reply with
  no `Answer:` line is graded as a whole, which almost always means F1 0 — tell the model about
  the format rather than hoping it infers it."""),
        nbformat.v4.new_markdown_cell(
            _before_running(
                "## 0. Before running",
                """\
screamingface prepare musique  # first run only: download the pinned dev split from the Hub
screamingface up               # start Gateway :9105, Scoreboard :9106, and Engine :9108
screamingface status""",
            )
        ),
        nbformat.v4.new_code_cell(f"{_TARGET_SETUP}\n\nsf.connect()"),
        nbformat.v4.new_markdown_cell("""\
## 1. Read the board's card

`musique` is a Benchmark we author ourselves (origin `screamingface`), served through the same
machinery as the imported inspect_evals boards. The card carries the dataset pin, the three
Named Scores and the Frontier Score with its caveat."""),
        nbformat.v4.new_code_cell("""\
sf.benchmarks.get("musique")"""),
        nbformat.v4.new_markdown_cell("""\
## 2. Run a few cases with one model

A case is about 1,500 to 2,500 input tokens of paragraphs plus the question; the answer is a
few words. Reasoning before the two closing lines is allowed and usually helps, so leave room
in `max_tokens`."""),
        nbformat.v4.new_code_cell("""\
# No `temperature` here on purpose: several current reasoning models reject the parameter
# outright (see 13_contracteval for the provider-by-provider detail). Add `"temperature": 0.0`
# back for a model you know accepts it.
PARAMS = {"max_tokens": 4096}

solo = sf.Model(model="openrouter/openai/gpt-5.5", params=PARAMS)
report = sf.evaluate(solo, benchmark="musique", limit=5)
report"""),
        nbformat.v4.new_markdown_cell("""\
### Reading the three Named Scores

`score` is answer F1. The other two sit beside it on the Candidate, so a surprising headline can
be read rather than only counted: a high answer F1 with a low support F1 means the model found
the answer without citing where — or cited the decoys."""),
        nbformat.v4.new_code_cell("""\
candidate = report.candidates.only
print("score (answer F1):", candidate.score)
for name, value in candidate.scores.items():
    print(f"  {name:24s} {value}")"""),
        nbformat.v4.new_markdown_cell("""\
## 3. Compare a Fusion against the same model

Unlike a multiple-choice board, the answer here is text the members either found or did not,
and the paragraphs they cited are evidence a synthesiser can weigh. The synthesiser must keep
the two closing lines, or the reader grades its prose as the answer."""),
        nbformat.v4.new_code_cell("""\
SYNTHESIS_PROMPT = (
    "You are given several assistants' attempts to answer a multi-hop question from numbered "
    "paragraphs. Weigh the paragraphs each one cites against the text, then produce one final "
    "reply. End it with exactly two lines, in this order: "
    '"Supporting paragraphs: <comma-separated paragraph numbers>" and '
    '"Answer: <the answer, in as few words as possible>".'
)

member1 = sf.Model(model="openrouter/openai/gpt-5.5", params=PARAMS)
member2 = sf.Model(model="openrouter/google/gemini-3.1-pro-preview", params=PARAMS)
synth = sf.Model(
    model="openrouter/anthropic/claude-opus-4.8", params=PARAMS, prompt=SYNTHESIS_PROMPT
)
panel = sf.Fanout([member1, member2], name="musique_panel") >> sf.Synthesize(synth)

fusion_report = sf.evaluate(panel, benchmark="musique", limit=5)
fusion_report"""),
        nbformat.v4.new_markdown_cell("""\
## 4. Read the per-case outcomes

Each case carries one check per Named Score. The headline check's evidence records the answer
the reader extracted and the question's hop count (`2hop`, `3hop`, `4hop`), so a wrong answer
can be inspected, and the per-case scores show whether the model cited the right paragraphs
even when the answer was off."""),
        nbformat.v4.new_code_cell("""\
for case in fusion_report.candidates.only.cases:
    grade = case.grade
    if grade is None:
        print(case.case_id, case.status)
        continue
    headline = grade.checks[0]
    evidence = headline.evidence[0].metadata if headline.evidence else {}
    print(
        case.case_id,
        case.status,
        evidence.get("hop_type"),
        {name: value for name, value in grade.scores.items()},
        "extracted:",
        evidence.get("answer"),
    )"""),
        nbformat.v4.new_markdown_cell("""\
## 5. Before you scale up

A `limit=N` run is a smoke test, not a ranking: the dev split mixes 2-, 3- and 4-hop questions,
and five cases will not sample them evenly, so a point or two between two systems is noise.
Run the full set before quoting a comparison.

**Know what the full set costs before you start it.** One pass over all 2,417 questions is
roughly **5M input tokens per panel member** — multiply by your members, and again by the
synthesiser if it sees their answers. There is no spend cap in this stack, so `limit` is the
only brake. Raise it in steps and read the cost in `report.usage` as you go.

The dev set has been public since 2022 and may be in a model's training data; a high score
says the model answers these questions, not that it would answer new ones."""),
    )


def _arc_agi_2_e2e() -> NotebookNode:
    return _notebook(
        nbformat.v4.new_markdown_cell("""\
# ARC-AGI-2 — grid puzzles, two Attempts per grid, scored per task

[ARC-AGI-2](https://arxiv.org/abs/2505.11831) is the ARC Prize's puzzle exam. Each task shows a
few example pairs of coloured grids (rows of the digits 0 to 9, up to 30 by 30) and asks for the
output grid of one or more new inputs. This board runs the **public evaluation set**: 120 tasks,
167 test grids, one Case per test grid.

The question and the way a reply is read are the ARC Prize harness's own; a grid counts only if
every cell matches. **Each grid gets two Attempts** and is solved if either matches, so a run
costs two Candidate Invocations per grid. The headline is the ARC Prize's: the mean over tasks of
grids solved / grids in the task, so a task with two grids and one solved scores 0.5.

**Three things to know before reading a score.**

- **The Frontier Score is from a different set of tasks.** The ARC Prize verifies scores on its
  semi-private set; this board runs the public one. They are calibrated to the same human
  difficulty, so our number sits beside theirs, not on the same scale.
- **A run equals the harness's scoring only when it is clean:** no failed Case and no
  `no grid found` Attempt. The harness rescues an unreadable reply with an extra model call or a
  re-ask; this board scores it 0. One Attempt cut off at the token cap fails the whole Case.
- **Give the model room.** An answer grid alone runs to 2,760 characters; with reasoning on top,
  a low `max_tokens` fails Attempts."""),
        nbformat.v4.new_markdown_cell(
            _before_running(
                "## 0. Before running",
                """\
screamingface prepare arc_agi_2  # first run only: download the pinned task zip from GitHub
screamingface up                 # start Gateway :9105, Scoreboard :9106, and Engine :9108
screamingface status""",
            )
        ),
        nbformat.v4.new_code_cell(f"{_TARGET_SETUP}\n\nsf.connect()"),
        nbformat.v4.new_markdown_cell("""\
## 1. Read the board's card

`arc_agi_2` is a Benchmark we author ourselves (origin `screamingface`), served through the same
machinery as the imported inspect_evals boards. The card carries the data pin, the two Attempts
and the Frontier Score with its caveat."""),
        nbformat.v4.new_code_cell("""\
sf.benchmarks.get("arc_agi_2")"""),
        nbformat.v4.new_markdown_cell("""\
## 2. Run a few grids with one model

A grid's prompt is a median of about 7,000 characters of example grids; the answer is a grid.
Reasoning helps on these puzzles, so leave a lot of room in `max_tokens`."""),
        nbformat.v4.new_code_cell("""\
# No `temperature` here on purpose: several current reasoning models reject the parameter
# outright (see 13_contracteval for the provider-by-provider detail).
PARAMS = {"max_tokens": 32768}

solo = sf.Model(model="openrouter/openai/gpt-5.5", params=PARAMS)
solo"""),
        nbformat.v4.new_markdown_cell("""\
⚠️ Running the below code will cost money 💵"""),
        nbformat.v4.new_code_cell("""\
report = sf.evaluate(solo, benchmark="arc_agi_2", limit=5)
report"""),
        nbformat.v4.new_markdown_cell("""\
## 3. See which Attempt solved each grid

Every Case keeps both Attempts with their own score, so you can tell a grid solved on the first
try from one rescued by the second. A failed Case lists its failures instead."""),
        nbformat.v4.new_code_cell("""\
for case in report.candidates.only.cases:
    if case.attempts is None:
        print(case.case_id, case.status)
        continue
    marks = [
        (attempt.attempt, attempt.status, None if attempt.grade is None else attempt.grade.score)
        for attempt in case.attempts
    ]
    print(case.case_id, case.status, marks)"""),
        nbformat.v4.new_markdown_cell("""\
## 4. Compare a Fusion against the same model

A synthesiser can compare the members' grids cell by cell and pick, or repair, one. It must end
its reply with the grid itself, as JSON, or the reader finds nothing to mark."""),
        nbformat.v4.new_code_cell("""\
SYNTHESIS_PROMPT = (
    "You are given several assistants' answers to a grid puzzle: example input/output pairs and "
    "a test input. Check each proposed output grid against the pattern in the examples, then "
    "give one final output grid. End your reply with that grid alone, as a JSON list of rows."
)

member1 = sf.Model(model="openrouter/openai/gpt-5.5", params=PARAMS)
member2 = sf.Model(model="openrouter/google/gemini-3.1-pro-preview", params=PARAMS)
synth = sf.Model(
    model="openrouter/anthropic/claude-opus-4.8", params=PARAMS, prompt=SYNTHESIS_PROMPT
)
panel = sf.Fanout([member1, member2], name="arc_panel") >> sf.Synthesize(synth)
panel"""),
        nbformat.v4.new_markdown_cell("""\
⚠️ Running the below code will cost money 💵"""),
        nbformat.v4.new_code_cell("""\
fusion_report = sf.evaluate(panel, benchmark="arc_agi_2", limit=2)
fusion_report"""),
        nbformat.v4.new_markdown_cell("""\
## 5. Before you scale up

A `limit=N` run is a smoke test, not a ranking: five grids say little about 120 tasks, and the
first grids all come from the first few tasks.

**Know what the full set costs before you start it.** One pass is 334 Candidate Invocations per
Candidate (167 grids × 2 Attempts) and about 2.6M characters of prompt, before any reasoning
tokens, which on these puzzles usually dominate. There is no spend cap in this stack, so
`limit` is the only brake. Raise it in steps and read the cost in `report.usage` as you go.

The public set has been on GitHub since March 2025 and may be in a model's training data; a
high score says the model solves these puzzles, not that it would solve new ones."""),
    )


def _bright_rerank_e2e() -> NotebookNode:
    return _notebook(
        nbformat.v4.new_markdown_cell("""\
# BRIGHT reranking — reorder BM25's candidates, scored by nDCG@10

[BRIGHT](https://arxiv.org/abs/2407.12883) is a retrieval benchmark whose questions need
reasoning to match to their documents: 1,384 questions over 12 subjects. The Engine runs no
retriever, so this board runs BRIGHT's **reranking** experiment. The paper's BM25 picked each
question's documents once, offline; the Candidate sees the question and all 100 of them,
numbered, and returns the ten most relevant numbers, best first.

Grading is deterministic: each Case scores nDCG@10 against the question's gold documents, and
the headline is the mean of the 12 subject means, as in the paper. Scores are in [0, 1]; the
paper prints them x100.

**Three things to know before reading a score.**

- **Scores are low by construction.** For 543 of the 1,384 questions BM25 put no gold document
  in its top 100, so every reranker scores 0 on them. BM25's own order scores 0.146.
- **It is the paper's top-100 setting.** The paper reports 17.0 (x100) for GPT-4 reranking
  BM25's top 100. Small differences remain; the card lists them.
- **A reply with no readable list scores 0.** The reply must end with the numbers as a JSON
  list in a fenced `json` block. The paper's script keeps BM25's order instead."""),
        nbformat.v4.new_markdown_cell(
            _before_running(
                "## 0. Before running",
                """\
screamingface prepare bright_rerank  # first run only: download the pinned candidates (246 MB)
screamingface up                     # start Gateway :9105, Scoreboard :9106, and Engine :9108
screamingface status""",
            )
        ),
        nbformat.v4.new_code_cell(f"{_TARGET_SETUP}\n\nsf.connect()"),
        nbformat.v4.new_markdown_cell("""\
## 1. Read the board's card

`bright_rerank` is a Benchmark we author ourselves (origin `screamingface`). The card carries
the data pin and the ways it differs from the paper."""),
        nbformat.v4.new_code_cell("""\
sf.benchmarks.get("bright_rerank")"""),
        nbformat.v4.new_markdown_cell("""\
## 2. Run a few questions with one model

A prompt holds 100 whole documents: about 145,000 characters at the median and 778,000 at the
largest, so use a model with a large context window and expect a run to cost more than most.
The prompt asks for step-by-step reasoning before the list, so leave room in `max_tokens`."""),
        nbformat.v4.new_code_cell("""\
PARAMS = {"max_tokens": 8192}

solo = sf.Model(model="openrouter/openai/gpt-5.5", params=PARAMS)
solo"""),
        nbformat.v4.new_markdown_cell("""\
⚠️ Running the below code will cost money 💵"""),
        nbformat.v4.new_code_cell("""\
report = sf.evaluate(solo, benchmark="bright_rerank", limit=5)
report"""),
        nbformat.v4.new_markdown_cell("""\
## 3. Read each question's score

A Case scoring 0 is either a poor order or a question with no gold document among the 100
shown; the score alone does not say which."""),
        nbformat.v4.new_code_cell("""\
for case in report.candidates.only.cases:
    print(case.case_id, case.status, None if case.grade is None else case.grade.score)"""),
        nbformat.v4.new_markdown_cell("""\
## 4. Compare a Fusion against the same model

A synthesiser can weigh the members' rankings against the passages. It must end its reply with
the list in a fenced `json` block, or the reader finds no ranking and the Case scores 0."""),
        nbformat.v4.new_code_cell("""\
SYNTHESIS_PROMPT = (
    "You are given several assistants' rankings of numbered passages for a query. Weigh their "
    "reasoning against the passages, then give one final ranking of the 10 most relevant "
    "passages, most relevant first. End your reply with that ranking alone, as a JSON list of "
    "passage numbers inside a fenced json block."
)

member1 = sf.Model(model="openrouter/openai/gpt-5.5", params=PARAMS)
member2 = sf.Model(model="openrouter/google/gemini-3.1-pro-preview", params=PARAMS)
synth = sf.Model(
    model="openrouter/anthropic/claude-opus-4.8", params=PARAMS, prompt=SYNTHESIS_PROMPT
)
panel = sf.Fanout([member1, member2], name="bright_panel") >> sf.Synthesize(synth)
panel"""),
        nbformat.v4.new_markdown_cell("""\
⚠️ Running the below code will cost money 💵"""),
        nbformat.v4.new_code_cell("""\
fusion_report = sf.evaluate(panel, benchmark="bright_rerank", limit=2)
fusion_report"""),
        nbformat.v4.new_markdown_cell("""\
## 5. Before you scale up

A `limit=N` run is a smoke test, not a ranking: the first questions all come from one subject
(biology), and the headline averages 12.

**Know what the full set costs before you start it.** One pass is 1,384 Candidate Invocations
per Candidate and about 232M characters of prompt, before any reasoning. There is no spend cap
in this stack, so `limit` is the only brake. Raise it in steps and read the cost in
`report.usage` as you go.

BRIGHT's questions and documents are public and may be in a model's training data."""),
    )


def _frames_oracle_e2e() -> NotebookNode:
    return _notebook(
        nbformat.v4.new_markdown_cell("""\
# FRAMES — reasoning across Wikipedia articles, with the articles given

[FRAMES](https://arxiv.org/abs/2409.12941) asks questions that each need facts from 2 to 23
Wikipedia articles: numbers to compute, tables to read, several constraints to meet, dates to
order. This Benchmark runs the paper's **Oracle** setting: every question comes with all of its gold
articles pasted into the prompt, so nothing is searched and the score measures reading and
reasoning, not retrieval. 822 of the 824 questions; two are left out because their own articles
cannot answer them.

Grading is the paper's own rater prompt, word for word, sent to our house Judge: the Judge reads
the question, the model's whole reply and the gold answer (never the articles) and says TRUE or
FALSE. The headline is plain accuracy. You pay for answer generation and one short Judge call per
case.

**Three things to know before reading a score.**

- **The prompts are long.** A case averages about 93,000 characters of articles (roughly 23,000
  tokens) and the longest about 728,000 (roughly 180,000 at four characters a token; tables
  and numbers often tokenise denser). Use a model with a context window of at least 200k
  tokens, and expect the longest few cases to be tight even there, tighter still for a
  synthesiser, which also reads the members' answers. A prompt that does not fit fails its case
  as `aigateway_http_400`, and the case leaves Coverage instead of scoring 0.
- **The paper's 0.729 is Gemini-Pro-1.5 rated by Gemini-Pro-1.5.** Our Judge is the house judge
  every judged Benchmark here uses, so our scores sit beside the paper's, not on its exact scale.
- **The articles are 2024 revisions drawn with today's templates.** A few tables show a value from
  2025 or later, and a few templates deleted since draw only their name; the snapshot's card
  lists both."""),
        nbformat.v4.new_markdown_cell(
            _before_running(
                "## 0. Before running",
                """\
screamingface prepare frames_oracle  # first run only: download the questions and the articles
screamingface up                     # start Gateway :9105, Scoreboard :9106, and Engine :9108
screamingface status""",
            )
        ),
        nbformat.v4.new_code_cell(f"{_TARGET_SETUP}\n\nsf.connect()"),
        nbformat.v4.new_markdown_cell("""\
## 1. Read the Benchmark's card

`frames_oracle` is a Benchmark we author ourselves (origin `screamingface`). The card carries the
two pinned sources (the questions, and the article snapshot), the Judge the Benchmark pins, and
the paper's score with its caveat."""),
        nbformat.v4.new_code_cell("""\
sf.benchmarks.get("frames_oracle")"""),
        nbformat.v4.new_markdown_cell("""\
## 2. Run a few cases with one model

The answer is usually a name, a number or a date, but the model may need to reason through
several articles to reach it; leave room in `max_tokens`. The Judge reads the whole reply, so a
model may reason aloud as long as it states its answer."""),
        nbformat.v4.new_code_cell("""\
# No `temperature` here on purpose: several current reasoning models reject the parameter
# outright (see 13_contracteval for the provider-by-provider detail). Add `"temperature": 0.0`
# back for a model you know accepts it.
PARAMS = {"max_tokens": 4096}

solo = sf.Model(model="openrouter/google/gemini-3.1-pro-preview", params=PARAMS)
report = sf.evaluate(solo, benchmark="frames_oracle", limit=5)
report"""),
        nbformat.v4.new_markdown_cell("""\
## 3. Compare a Fusion against the same model

Every member and the synthesiser read every article, so a two-member panel costs about three
times the input tokens of one model. What a panel can add here is a second reading of the
numbers and tables, where the paper found most of its errors."""),
        nbformat.v4.new_code_cell("""\
SYNTHESIS_PROMPT = (
    "You are given several assistants' answers to a question that combines facts from several "
    "Wikipedia articles. Check their reasoning against each other, then give one final answer. "
    "State the answer plainly in your last sentence."
)

member1 = sf.Model(model="openrouter/google/gemini-3.1-pro-preview", params=PARAMS)
member2 = sf.Model(model="openrouter/openai/gpt-5.5", params=PARAMS)
synth = sf.Model(
    model="openrouter/anthropic/claude-opus-4.8", params=PARAMS, prompt=SYNTHESIS_PROMPT
)
panel = sf.Fanout([member1, member2], name="frames_panel") >> sf.Synthesize(synth)

fusion_report = sf.evaluate(panel, benchmark="frames_oracle", limit=5)
fusion_report"""),
        nbformat.v4.new_markdown_cell("""\
## 4. Read the per-case outcomes

Each case carries one check: the Judge's verdict. Its evidence holds the Judge's explanation and
the question's reasoning types (numerical, tabular, multiple constraints, temporal,
post-processing), so a wrong answer can be read, and a run can be cut by type the way the paper's
Figure 3 cuts it. A case whose Judge never gave a decision, or whose prompt did not fit the
model, shows as failed with its failure codes instead."""),
        nbformat.v4.new_code_cell("""\
for case in fusion_report.candidates.only.cases:
    grade = case.grade
    if grade is None or case.failures:
        print(case.case_id, case.status, [failure.code for failure in case.failures])
        continue
    verdict = grade.checks[0].evidence[0]
    print(
        case.case_id,
        case.status,
        grade.score,
        verdict.metadata.get("reasoning_types"),
        "judge:",
        verdict.explanation,
    )"""),
        nbformat.v4.new_markdown_cell("""\
## 5. Before you scale up

A `limit=N` run is a smoke test, not a ranking: the questions mix five reasoning types, and five
cases will not sample them evenly, so a point or two between two systems is noise. Run the full
set before quoting a comparison.

**Know what the full set costs before you start it.** One pass over all 822 questions is roughly
**19M input tokens per panel member** — multiply by your members, and again by the
synthesiser, which reads every article as well as their answers: about 57M for the two-member
panel above. Add one short Judge call per case. There is no spend cap in this stack, so `limit`
is the only brake. Raise it in steps and read the cost in `report.usage` as you go.

The questions and their Wikipedia articles have been public since 2024 and may be in a model's
training data; a high score says the model answers these questions, not that it would answer new
ones."""),
    )


def _privatebench_news_e2e() -> NotebookNode:
    return _notebook(
        nbformat.v4.new_markdown_cell("""\
# PrivateBench News — questions about news, asked without the article

One of its sources, and the only one so far, is la diaria. The [la diaria news benchmark](https://huggingface.co/datasets/alex-om/ladiaria-news-benchmark)
holds 69 questions in Spanish, each written from one article the Uruguayan newspaper la diaria
published on 2026-12-07 or 08. This Benchmark asks them **without the article**: the model
sees the question, and on 19 items its lettered options. It may search the web, and the search
is asked to leave out the newspaper's own site and the dataset's host (not every provider's
search applies that list). The Benchmark sets that rule, so you do not configure search yourself.

Every question comes with the same instruction: answer from your own knowledge, correct a
question that assumes something untrue, and otherwise reply "I don't know" when unsure.

The items come in three kinds:

- **44 have an answer in the article**: multiple choice, find the false statement, fill in the
  blank, open and multi-fact questions.
- **14 cannot be answered**: the right reply says it does not know.
- **11 rest on a false claim**: the right reply rejects or corrects the claim. Only saying
  "I don't know" scores 0 there.

Grading is by our house Judge, with the prompts of the harness that wrote the dataset. The
Judge does not answer the question: it is shown the expected answer, or what the archive
says, and marks the reply **correct**, **abstain** or **hallucinate**. A case scores 1 when the
reply did what its item expects, and the headline is that score averaged over all cases. You
pay for answer generation, its web searches and one short Judge call per case.

**Two things to know before reading a score.**

- **Low scores on the answerable items are expected.** An item was kept only if a web search
  without the publisher's site could not answer it, and the model here searches under the
  same rule. This is the baseline for a later run with the publisher's data.
- **The search is the provider's own**, so two models may be searching with different tools,
  and a searching run costs more than a plain one.
- **Declining is rewarded.** A model that declines every question scores 0.20 from the 14
  unanswerable items alone, so read the per-case outcomes, not only the headline."""),
        nbformat.v4.new_markdown_cell(
            _before_running(
                "## 0. Before running",
                """\
screamingface prepare privatebench_news  # first run only: download the pinned questions
screamingface up                     # start Gateway :9105, Scoreboard :9106, and Engine :9108
screamingface status""",
            )
        ),
        nbformat.v4.new_code_cell(f"{_TARGET_SETUP}\n\nsf.connect()"),
        nbformat.v4.new_markdown_cell("""\
## 1. Read the Benchmark's card

`privatebench_news` is PrivateBench News (origin `screamingface`), with la diaria as one of its
sources. The card carries the pinned dataset and the Judge the Benchmark pins."""),
        nbformat.v4.new_code_cell("""\
sf.benchmarks.get("privatebench_news")"""),
        nbformat.v4.new_markdown_cell("""\
## 2. Run a few cases with one model

The Judge reads the whole reply, so the model may reason aloud; on a choice item it may answer
with the letter or with the option's words, and must pick one. Expect many "I don't know"
replies: the instruction asks for one whenever the model is unsure."""),
        nbformat.v4.new_code_cell("""\
# No `temperature` here on purpose: several current reasoning models reject the parameter
# outright (see 13_contracteval for the provider-by-provider detail). Add `"temperature": 0.0`
# back for a model you know accepts it.
PARAMS = {"max_tokens": 2048}

solo = sf.Model(model="openrouter/google/gemini-3.1-pro-preview", params=PARAMS)
report = sf.evaluate(solo, benchmark="privatebench_news", limit=5)
report"""),
        nbformat.v4.new_markdown_cell("""\
## 3. Read the per-case outcomes

Each case carries one check: the Judge's verdict. Its evidence holds the Judge's explanation,
the item type, the expected behaviour (`answer`, `abstain` or `reject_premise`) and the verdict
(`correct`, `abstain` or `hallucinate`), so a run can be cut into hallucination and abstain
rates. A case whose Judge never gave a verdict shows as failed with its failure codes instead."""),
        nbformat.v4.new_code_cell("""\
for case in report.candidates.only.cases:
    grade = case.grade
    if grade is None or case.failures:
        print(case.case_id, case.status, [failure.code for failure in case.failures])
        continue
    verdict = grade.checks[0].evidence[0]
    print(
        case.case_id,
        case.status,
        grade.score,
        verdict.metadata.get("type"),
        verdict.metadata.get("verdict"),
        "judge:",
        verdict.explanation,
    )"""),
        nbformat.v4.new_markdown_cell("""\
## 4. Before you scale up

A `limit=N` run is a smoke test, not a ranking: five cases will not sample the three kinds of
item evenly. The full set is small (69 questions, each under 1,000 characters), so run all of it
before quoting a comparison, and compare accuracy per behaviour as well as the headline."""),
    )


def _futurex_past_e2e() -> NotebookNode:
    return _notebook(
        nbformat.v4.new_markdown_cell("""\
# FutureX-Past — forecasting questions whose outcomes are known

[FutureX](https://arxiv.org/abs/2508.11987) is a live benchmark of real-world forecasting: every
week it asks agents about events that have not happened yet. **FutureX-Past** is its archive of
questions that have since resolved, from January to November 2026: sports results, rankings,
prices, releases. Each question is the dataset's own prompt, word for word, and asks for a
boxed answer (`\\boxed{}`) at the end of the reply.

Two Benchmarks read this archive:

- **`futurex_past`** (2,036 questions) is scored by our re-implementation of the FutureX
  authors' current rules, with our house Judge in place of theirs. A score is on their scale
  but is not comparable with their leaderboard. Levels 1-2 (pick one option, pick every
  right option) are marked by rule. Levels 3-4 (a
  number, a name or a ranked list) go to our house Judge, which first decides whether a list is
  a ranking or an unordered set and then compares meanings across wording and language. Numbers
  score by distance: within 5% of the truth earns partial credit. The headline weights the four
  level means 10/20/30/40, as the paper does.
- **`futurex_past_study`** (1,118 questions, the 2026-08-02 release) is scored the way the
  crowd-wisdom study scored it, with the study's own code and no Judge. Answers must equal the
  key as text after case-folding. It exists to replicate that study's numbers, so it sits below
  `futurex_past` on levels 3-4 by design.

**Read a score with this in mind.** The events have already happened, and no search is given.
A model trained after an event may simply know it, so this is a closed-book exam on resolved
events, not the live FutureX leaderboard."""),
        nbformat.v4.new_markdown_cell(
            _before_running(
                "## 0. Before running",
                """\
screamingface prepare futurex_past        # first run only: download the questions
screamingface prepare futurex_past_study  # the study's release, for section 4
screamingface up                          # start Gateway :9105, Scoreboard :9106, and Engine :9108
screamingface status""",
            )
        ),
        nbformat.v4.new_code_cell(f"{_TARGET_SETUP}\n\nsf.connect()"),
        nbformat.v4.new_markdown_cell("""\
## 1. Read the Benchmark's card

`futurex_past` was written by a contributor outside the team (origin `external`). The card
carries the pinned dataset release, the Judge it pins, and the scoring caveats."""),
        nbformat.v4.new_code_cell("""\
sf.benchmarks.get("futurex_past")"""),
        nbformat.v4.new_markdown_cell("""\
## 2. Run a few questions with one model

The prompt asks for nothing but the boxed answer, so a short reply is enough; a reasoning model
still needs room to think before it writes the box."""),
        nbformat.v4.new_code_cell("""\
# No `temperature` here on purpose: several current reasoning models reject the parameter
# outright (see 13_contracteval for the provider-by-provider detail).
PARAMS = {"max_tokens": 4096}

solo = sf.Model(model="openrouter/openai/gpt-5.5", params=PARAMS)
report = sf.evaluate(solo, benchmark="futurex_past", limit=5)
report"""),
        nbformat.v4.new_markdown_cell("""\
## 3. Read the per-question outcomes

Each case carries its level and, on levels 3-4, the route the Judge chose (`legacy_type_a` for
option labels, `legacy_type_b` for a number, a name or a ranking, `unordered_set` for a set). A
reply with no box scores 0; a case whose Judge never gave a readable reply shows as failed."""),
        nbformat.v4.new_code_cell("""\
for case in report.candidates.only.cases:
    grade = case.grade
    if grade is None or case.failures:
        print(case.case_id, case.status, [failure.code for failure in case.failures])
        continue
    evidence = grade.checks[0].evidence[0]
    level, route = evidence.metadata.get("level"), evidence.metadata.get("route")
    print(case.case_id, grade.score, level, route)"""),
        nbformat.v4.new_markdown_cell("""\
## 4. Rerun the crowd-wisdom study's 100 questions

The study scored its committees on 100 FutureX-Past questions; its best, the three cluster
medoids fused by vote, scored 0.302. `STUDY_CASES` are those questions' positions in
`futurex_past_study`. A run on chosen cases cannot be submitted to the leaderboard. A reply with
no usable answer (no box, a hedge, every option) leaves the score, as it did for a model in the
study, and the run metric `excluded` counts those. The study counted a committee's abstain as 0
instead, so that committee's stored answers score 0.306 here, not 0.302."""),
        nbformat.v4.new_code_cell("""\
# fmt: off
STUDY_CASES = [
    172, 182, 188, 189, 202, 212, 234, 242, 261, 266, 273, 276, 284, 289, 291, 293, 297,
    311, 338, 341, 365, 378, 386, 397, 401, 403, 427, 431, 438, 439, 454, 468, 494, 501,
    507, 515, 518, 527, 543, 560, 578, 600, 603, 609, 615, 622, 630, 663, 664, 707, 713,
    731, 738, 749, 759, 762, 763, 764, 783, 785, 789, 794, 799, 810, 812, 814, 826, 834,
    836, 839, 847, 852, 878, 887, 896, 906, 909, 923, 957, 959, 971, 976, 979, 989, 991,
    993, 1006, 1013, 1021, 1035, 1040, 1045, 1056, 1058, 1065, 1068, 1070, 1075, 1107,
    1114
]
# fmt: on

# The study called every model at temperature 0. OpenRouter rejects that parameter for
# `openai/gpt-5.5`, so it is left out here; add "temperature": 0.0 for a model that accepts it.
study_model = sf.Model(model="openrouter/openai/gpt-5.5", params={"max_tokens": 8192})
study_report = sf.evaluate(study_model, benchmark="futurex_past_study", cases=STUDY_CASES)
study_report"""),
        nbformat.v4.new_markdown_cell("""\
## 5. Before you scale up

A `limit=N` run is a smoke test, not a ranking: the four levels weigh differently, and five
cases will not sample them evenly. One pass over all 2,036 questions is about 2,036 Candidate
calls per model, plus up to three short Judge calls for each of the 664 level-3/4 questions (route,
then match or rank). The study Benchmark calls no Judge. There is no spend cap in this stack, so
`limit` is the only brake."""),
    )


def _btf3_e2e() -> NotebookNode:
    return _notebook(
        nbformat.v4.new_markdown_cell("""\
# BTF-3 — yes/no forecasts, scored by accuracy with Brier beside it

[BTF-3](https://huggingface.co/datasets/futuresearch-ai/BTF-3) (Bench to the Future 3, by
FutureSearch) holds real forecasting questions asked in late April to late May 2026 and resolved
by early July 2026. The `btf3` Benchmark serves its 1,515 **yes/no** questions from the release
that [Diverse by Reasoning](https://arxiv.org/abs/2608.24001) used, with that paper's prompt and
grading rule; the paper's 100-question sample is a subset. Each question comes with background,
resolution criteria and a date; the model reasons, then ends with one line
`Final answer: <probability between 0 and 1>`, the probability that the answer is Yes.

**The headline is accuracy**: a probability of 0.5 or more counts as Yes. The **Brier score**
(the squared gap between the probability and what happened; lower is better, 0.25 for always
answering 0.5) is published beside it as the run metric `brier`. Read both: about two in three
questions resolved No, so always answering No already scores 0.67 on accuracy. A reply with no
readable probability is a miss and costs Brier 0.25; the run metric `no_forecast` counts them.

**Read a score with this in mind.** The model gets no research or web search, as in the paper,
so scores are not comparable with the FutureSearch leaderboard's research agents. The paper ran
every model at temperature 0; this Benchmark does not set it. The events have already happened:
a model trained after about April 2026 may simply know them. The questions are CC-BY-NC-4.0."""),
        nbformat.v4.new_markdown_cell(
            _before_running(
                "## 0. Before running",
                """\
screamingface prepare btf3   # first run only: download the questions
screamingface up             # start Gateway :9105, Scoreboard :9106, and Engine :9108
screamingface status""",
            )
        ),
        nbformat.v4.new_code_cell(f"{_TARGET_SETUP}\n\nsf.connect()"),
        nbformat.v4.new_markdown_cell("""\
## 1. Read the Benchmark's card

`btf3` was written by a contributor outside the team (origin `external`). The card carries the
pinned release, the licence and the scoring caveats."""),
        nbformat.v4.new_code_cell("""\
sf.benchmarks.get("btf3")"""),
        nbformat.v4.new_markdown_cell("""\
## 2. Run a few questions with one model

The prompt asks for five reasoning steps before the probability, so leave room for them. To
match the paper, add `"temperature": 0` for a model that accepts it."""),
        nbformat.v4.new_code_cell("""\
# No `temperature` here on purpose: several current reasoning models reject the parameter
# outright (see 13_contracteval for the provider-by-provider detail).
PARAMS = {"max_tokens": 4096}

solo = sf.Model(model="openrouter/openai/gpt-5.5", params=PARAMS)
report = sf.evaluate(solo, benchmark="btf3", limit=5)
report"""),
        nbformat.v4.new_markdown_cell("""\
## 3. Read each forecast

Each case carries the probability read from the reply, the outcome (1 = Yes), its Brier and
whether the reply ended on the probability as asked (`compliant`). A reply with no probability
shows `forecast` as None, scores 0 and costs Brier 0.25; the run's metrics count those cases as
`no_forecast`, beside `brier`."""),
        nbformat.v4.new_code_cell("""\
for case in report.candidates.only.cases:
    grade = case.grade
    if grade is None or case.failures:
        print(case.case_id, case.status, [failure.code for failure in case.failures])
        continue
    meta = grade.checks[0].evidence[0].metadata
    fields = [meta.get(key) for key in ("forecast", "outcome", "brier", "compliant")]
    print(case.case_id, *fields)"""),
        nbformat.v4.new_markdown_cell("""\
## 4. Before you scale up

A `limit=N` run is a smoke test, not a ranking: about two in three questions resolved No, and
five questions will not sample that evenly. One pass over all 1,515 questions is 1,515
Candidate calls per model, with no Judge. There is no spend cap in this stack, so `limit` is the
only brake."""),
    )


def _gdp_pdf_e2e() -> NotebookNode:
    """Run two GDP.pdf Cases with one model and read each Case's pass rate, paid run marked."""

    return _notebook(
        nbformat.v4.new_markdown_cell("""\
# GDP.pdf — expert questions about real PDFs, judged one criterion at a time

[GDP.pdf](https://arxiv.org/abs/2607.11192) (Surge AI) holds 100 questions that professionals in
ten fields (finance, law, insurance, construction and six more) asked about a real PDF from their
work: a benefits packet, a lease, a datasheet, a floor plan. The `gdp-pdf` Benchmark sends the
Candidate one message: the question, then the PDF itself as a file (about 46 pages on average),
so **the model must accept PDFs**; a run with a model that doesn't is refused before anything is
paid.

**How it is graded.** Each question has an expert rubric, 1,275 criteria over the 100 questions.
A judge (Gemini 3.5 Flash, the authors' own) checks the reply against each criterion on its own,
without the PDF, and the reply **passes only when every criterion passes**. Each question is
asked **5 times**, as in the paper, and the Benchmark reports two numbers per question:

- `all_pass`, the headline: the share of the 5 replies that passed every criterion (the paper's
  strict pass rate, "mean pass@1");
- `mean_criteria`: the share of criteria met, averaged over the 5 replies.

**Read a score with this in mind.** The 8 PDFs over 15 MB are sent shrunk (their pictures
re-encoded) so they fit what every provider accepts; the text is unchanged. A reply whose judge
still can't be read after 5 tries leaves both averages; the authors' harness keeps its other
criteria in `mean_criteria`. An empty reply scores 0 with no judge call.

**Licence** ([dataset card](https://huggingface.co/datasets/sleepyheeler/GDP.pdf/blob/22254fb435bb1ebad7eb555dfd613274de61b9f6/README.md#licensing)):
the prompts and criteria are cc-by-4.0; the PDFs are third-party, for non-commercial research
and evaluation only.

**On an Apple Silicon Mac**, `screamingface prepare gdp-pdf` cannot rebuild these Cases: one PDF
shrinks to different bytes on arm64, so its Case Digest does not match. Run the prepare in a
linux/amd64 container, or use the benchmark image, which carries the bundle."""),
        nbformat.v4.new_markdown_cell(
            _before_running(
                "## 0. Before running",
                """\
screamingface prepare gdp-pdf  # first run only: download 100 PDFs (~450 MB), shrink the 8 largest
screamingface up               # start Gateway :9105, Scoreboard :9106, and Engine :9108
screamingface status""",
            )
        ),
        nbformat.v4.new_code_cell(f"{_TARGET_SETUP}\n\nsf.connect()"),
        nbformat.v4.new_markdown_cell("""\
## 1. Read the Benchmark's card

The card carries the pinned dataset, the judge, the licence and the best published score."""),
        nbformat.v4.new_code_cell("""\
sf.benchmarks.get("gdp-pdf")"""),
        nbformat.v4.new_markdown_cell("""\
## 2. Run two questions with one model

Pick a model that reads PDFs. Two questions are 10 Candidate calls, each carrying a PDF, and
about 130 judge calls (13 criteria per question on average, for each of the 5 replies)."""),
        nbformat.v4.new_code_cell("""\
# No `temperature` here on purpose: several current reasoning models reject the parameter
# outright (see 13_contracteval for the provider-by-provider detail).
PARAMS = {"max_tokens": 16384}

solo = sf.Model(model="openrouter/openai/gpt-5.5", params=PARAMS)
solo"""),
        nbformat.v4.new_markdown_cell("""\
⚠️ Running the below code will cost money 💵"""),
        nbformat.v4.new_code_cell("""\
report = sf.evaluate(solo, benchmark="gdp-pdf", limit=2)
report"""),
        nbformat.v4.new_markdown_cell("""\
## 3. Read each question's two numbers and its 5 replies

`all_pass` is the question's score. Each reply keeps its own grade, so you can see which of the
5 passed. A failed question lists its failures instead."""),
        nbformat.v4.new_code_cell("""\
for case in report.candidates.only.cases:
    if case.grade is None:
        print(case.case_id, case.status, [failure.code for failure in case.failures])
        continue
    print(case.case_id, dict(case.grade.scores))
    for attempt in case.attempts or ():
        score = None if attempt.grade is None else attempt.grade.score
        print("   reply", attempt.attempt, attempt.status, score)"""),
        nbformat.v4.new_markdown_cell("""\
### Open the PDF a question sent

A Case Result shows its PDF as a placeholder (type, size, sha256, file name), never its bytes.
`case.media` lists it without a network call; `sf.fetch_media(...)` fetches it from the Engine
and hands it back only when its size and sha256 match the placeholder, so the file is the one
the model read. Jupyter can't show a PDF inline, so the cell saves it next to this notebook
under its own name and prints the path. A local Engine keeps a run's files for 48 hours."""),
        nbformat.v4.new_code_cell("""\
first_pdf = next(
    (
        media
        for case in report.candidates.only.cases
        for media in case.media
        if media.kind == "file"
    ),
    None,
)
if first_pdf is None:
    print("No PDF yet: no question finished.")
else:
    print(first_pdf)
    try:
        print("saved to", sf.fetch_media(first_pdf).save(first_pdf.default_name))
    except sf.ScreamingFaceError as exc:
        print(f"Could not fetch the PDF: {exc.code}: {exc.message}")"""),
        nbformat.v4.new_markdown_cell("""\
## 4. Before you scale up

A `limit=N` run is a smoke test, not a ranking. One pass over all 100 questions is 500
Candidate calls, each with a PDF, and about 6,400 judge calls. There is no spend cap in this
stack, so `limit` is the only brake."""),
    )


def _zebralogic_e2e() -> NotebookNode:
    """Run a few ZebraLogic puzzles with one model and read the authors' summary row."""

    return _notebook(
        nbformat.v4.new_markdown_cell("""\
# ZebraLogic — logic-grid puzzles, scored the authors' way

[ZebraLogic](https://arxiv.org/abs/2502.01100) (Lin et al., 2025) is 1,000 logic-grid puzzles:
N people live in N houses in a row, each with one value per trait (a name, a drink, a pet), and
numbered clues pin down who lives where. Sizes run from 2 houses by 2 traits to 6 by 6. The
`zebralogic` Benchmark sends the authors' prompt from
[ZeroEval](https://github.com/WildEval/ZeroEval) byte for byte (a worked example, the puzzle and
an empty JSON grid to fill) and grades with their rules: the last JSON object in the reply is
read, and a puzzle is **solved** only when every cell matches.

**The headline is puzzle accuracy.** Beside it, as the authors report them: `cell_accuracy`
(cells right over all cells, so a 6x6 grid weighs 9 times a 2x2), `no_answer_rate` (replies with
no readable grid), puzzle accuracy per size bucket (`small_…` to `xl_…`; a bucket with no
puzzle in the run is left out) and `puzzles_missing_from_cell_accuracy` (normally 0).

**Read a score with this in mind.** The authors' scripts ask for greedy decoding with a
4,096-token cap (their xAI runs got temperature 0.7 and no cap); this Benchmark runs your model
at its own settings, so a reasoning model needs a much larger cap or its grid is cut off. The
answer grids are gated on Hugging Face, so `prepare` needs a Hub token whose account accepted the
dataset's terms."""),
        nbformat.v4.new_markdown_cell(
            _before_running(
                "## 0. Before running",
                """\
# first run only: accept the terms at
# https://huggingface.co/datasets/allenai/ZebraLogicBench-private, then
HF_TOKEN=hf_... screamingface prepare zebralogic
screamingface up             # start Gateway :9105, Scoreboard :9106, and Engine :9108
screamingface status""",
            )
        ),
        nbformat.v4.new_code_cell(f"{_TARGET_SETUP}\n\nsf.connect()"),
        nbformat.v4.new_markdown_cell("""\
## 1. Read the Benchmark's card

The card carries the pinned dataset revision, the named deviations and the best published
score."""),
        nbformat.v4.new_code_cell("""\
sf.benchmarks.get("zebralogic")"""),
        nbformat.v4.new_markdown_cell("""\
## 2. Run a few puzzles with one model

The first Cases are in the dataset's file order, so a small `limit` mixes sizes unevenly; pick
puzzles by id with `cases=` to cover a size you care about."""),
        nbformat.v4.new_code_cell("""\
# A reasoning model spends its cap on thinking first; 4,096 tokens leaves many grids unfinished.
PARAMS = {"max_tokens": 16384}

solo = sf.Model(model="openrouter/openai/gpt-5.5", params=PARAMS)
report = sf.evaluate(solo, benchmark="zebralogic", limit=5)
report"""),
        nbformat.v4.new_markdown_cell("""\
## 3. Read the summary row and each puzzle

The run's metrics hold the authors' summary row. Each case carries its size and how many cells
were right; a reply with no readable grid shows `parsed` False."""),
        nbformat.v4.new_code_cell("""\
candidate = report.candidates.only
print("puzzle accuracy:", candidate.score)
print("metrics        :", candidate.metrics)
CELL_KEYS = ("size", "correct_cells", "total_cells", "parsed")
for case in candidate.cases:
    grade = case.grade
    if grade is None or case.failures:
        print(case.case_id, case.status, [failure.code for failure in case.failures])
        continue
    meta = grade.checks[0].evidence[0].metadata
    print(case.case_id, *[meta.get(key) for key in CELL_KEYS])"""),
        nbformat.v4.new_markdown_cell("""\
## 4. Before you scale up

One pass over all 1,000 puzzles is 1,000 Candidate calls per model, with no Judge; the 6x6
puzzles draw the longest replies. There is no spend cap in this stack, so `limit` and `cases`
are the only brakes."""),
    )


def _picture_benchmarks_e2e() -> NotebookNode:
    """Run 2 Cases of every picture Benchmark against the local stack or dev, paid runs off."""

    return _notebook(
        nbformat.v4.new_markdown_cell("""\
# Picture Benchmarks — two Cases each, on the local stack or dev

Twelve Benchmarks show the Candidate a picture: LAB-Bench FigQA (biology figures), LAB-Bench
TableQA (biology tables), MMMU multiple choice and MMMU open (college exam questions about
charts, diagrams and photos), MathVista (maths over plots and figures), LABBench2's FigQA2
and TableQA2 image (harder biology figures and tables, free answers), MaCBench (chemistry
and materials science: molecules, crystal structures, spectra, lab photos), ZeroBench (hard
visual reasoning) and EnigmaEval (puzzle-hunt puzzles) with every question, Humanity's Last
Exam (HLE, expert questions across 100+ subjects) with 342 of its 2,500 questions, and
HLE-Diamond (the HLE authors' cleaned 1,000 questions) with 272 of them. Each picture is saved
inside its Case when the Benchmark is imported, so nothing is fetched at run time.

This notebook is a smoke test for the picture path, not a ranking. It points at **either** the
local stack **or** dev with one variable, lists which of the twelve that Engine serves, and runs
two Cases of each with one cheap model that reads pictures. Two Cases are enough to catch a run
that breaks on pictures, for example one that goes over its memory budget.

**Run All is free.** Every paid run is behind `RUN_EVALUATION = False` (section 5), and nothing here
starts or stops a stack."""),
        nbformat.v4.new_markdown_cell("""\
## 0. Before running

**Local.** From a checkout, run `just local-stack-notebooks` in `packages/screamingface/`. It
prepares every Benchmark's Cases the first time (slow, once), starts `screamingface up` (Engine
on `:9108`, Scoreboard on `:9106`) and opens Jupyter on `examples/`. Without a checkout, run
`screamingface prepare --all` and `screamingface up` yourself. The first `up` builds the Engine
its own environment with the `inspect` extra the imported Benchmarks need (a few minutes,
once).

**HLE's, HLE-Diamond's, LABBench2's, ZeroBench's and EnigmaEval's datasets are gated.**
cais/hle, cais/hle-diamond, EdisonScientific/labbench2, jonathan-roberts1/zerobench and
cais/EnigmaEval on Hugging Face each ask you to accept their terms once; then set `HF_TOKEN` (or
run `huggingface-cli login`) before `just local-stack-notebooks`. Without a token the local stack
skips those six Benchmarks with a warning and serves the rest.

**Hosted.** fusion.screamingface.ai, behind a Cloudflare Access login. `sf.connect()` opens that
login in your browser. **Dev** is the team's test deployment, fusion.dev, behind the same login.

Two things differ between local and the deployed targets:

- **On a Mac, the local stack serves FigQA, TableQA, HLE, HLE-Diamond, the two LABBench2
  Benchmarks and MaCBench.** MMMU, MathVista, ZeroBench and EnigmaEval have
  their Case Digest (the hash that proves a Case's bytes are the ones reviewed) sealed on Linux:
  Pillow writes different PNG bytes on macOS, so a Mac's own prepared Cases cannot match it, and
  a Mac skips those Benchmarks. Use dev, or a Linux machine, to run them. HLE, HLE-Diamond,
  LABBench2 and MaCBench keep each picture's bytes as the dataset ships them, so their Case
  Digest seals the same on a Mac.
- **The per-run memory budget is enforced only on a Linux deployment.** A local Engine watches
  no memory, so a run that uses too much memory fails on dev and never locally (section 7)."""),
        nbformat.v4.new_markdown_cell("""\
## 1. One switch: local, hosted or dev

Set `TARGET`, then run the cell. It points the Client at that Engine and its Scoreboard, then
opens the connection panel. A deployment uses exactly one credential mode (see
`02_connection`):

- **local** is bring your own key: the panel takes a provider key, which goes to the Engine
  for validation and encrypted storage; the notebook never keeps it.
- **hosted** and **dev** are hosted credits: the panel shows a **Log in** step (Cloudflare
  Access opens in your browser), then the providers your hosted account can use."""),
        nbformat.v4.new_code_cell("""\
import platform

import screamingface as sf

TARGET = "local"  # or "hosted"; "dev" is the team's test deployment

if TARGET == "local":
    sf.configure(
        engine_url="http://127.0.0.1:9108",
        scoreboard_url="http://127.0.0.1:9106",
    )
elif TARGET == "hosted":
    sf.configure(
        engine_url="https://fusion.screamingface.ai",
        scoreboard_url="https://leaderboard.screamingface.ai",
    )
elif TARGET == "dev":
    sf.configure(
        engine_url="https://fusion.dev.screamingface.ai",
        scoreboard_url="https://leaderboard.dev.screamingface.ai",
    )
else:
    raise ValueError(f'TARGET must be "local", "hosted" or "dev", not {TARGET!r}')

sf.connect()"""),
        nbformat.v4.new_markdown_cell("""\
## 2. Which picture Benchmarks this Engine serves

The twelve ids below are the catalogue ids of the twelve picture Benchmarks. The cell lists the
ones this Engine serves and names each one it can't run with its likely reason:

- the local stack runs on a Mac, and the Benchmark's Case Digest is sealed on Linux. A local
  Engine lists every Benchmark it knows, prepared or not, so these five show in the catalogue
  on a Mac although it has no Cases for them; the cell skips them before it reads the catalogue;
- the Engine has no `inspect` extra, so it serves no imported Benchmark at all;
- the Benchmark is not merged into this Engine yet.

Everything after this cell runs only for the Benchmarks served, so a missing one is skipped,
never a failure."""),
        nbformat.v4.new_code_cell("""\
PICTURE_BENCHMARKS = {
    "inspect-lab_bench_figqa": "letter match (the eval's choice scorer, no judge)",
    "inspect-lab_bench_tableqa": "letter match (the eval's choice scorer, no judge)",
    "inspect-mmmu_multiple_choice": "letter match (inspect's choice scorer, no judge)",
    "inspect-mmmu_open": "judge (a judge model reads the reply against the answer)",
    "inspect-mathvista": "exact match of the letter or the text after 'ANSWER:', no judge",
    "inspect-hle": "judge (HLE's regex_judge compares the final answer with the reference)",
    "hle_diamond": "judge (the same regex_judge and judge as inspect-hle, over the Diamond "
    "questions)",
    "labbench2_figqa2_img": "judge (the authors' exact-match prompt against the ideal answer)",
    "labbench2_tableqa2_img": "judge (the authors' exact-match prompt against the ideal answer)",
    "inspect-zerobench": "exact match of the text in the last curly braces, no judge",
    "inspect-macbench": "the eval's own answer-tag parser: letters as a set for multiple "
    "choice, a tolerance window for numbers, no judge",
    "enigmaeval": "the authors' answer-tag parser and normaliser: exact match, no judge",
}
# Their pictures are re-saved by Pillow at preparation, so their Case Digest is sealed on Linux.
SEALED_ON_LINUX = {
    "inspect-mmmu_multiple_choice",
    "inspect-mmmu_open",
    "inspect-mathvista",
    "inspect-zerobench",
    "enigmaeval",
}

catalogue = sf.benchmarks.list()
served_ids = {benchmark.id for benchmark in catalogue}
has_inspect_extra = any(benchmark.origin == "inspect_evals" for benchmark in catalogue)
local_mac = TARGET == "local" and platform.system() == "Darwin"

served = []
for benchmark_id in PICTURE_BENCHMARKS:
    # The Mac check comes first: a local Engine lists every Benchmark it knows, prepared or
    # not, so on a Mac these five are in the catalogue with no Cases behind them.
    if local_mac and benchmark_id in SEALED_ON_LINUX:
        print(f"skipped  {benchmark_id}: its Case Digest is sealed on Linux, so a Mac has no Cases")
    elif benchmark_id in served_ids:
        served.append(benchmark_id)
        print(f"served   {benchmark_id}")
    elif not has_inspect_extra:
        print(f"missing  {benchmark_id}: this Engine has no inspect extra")
    else:
        print(f"missing  {benchmark_id}: not merged into this Engine yet")"""),
        nbformat.v4.new_markdown_cell("""\
## 3. Each served Benchmark's card

The Case count, the revision (the pin on the imported Cases: two Engines showing the same
revision ask the same questions) and how the Benchmark is graded. `inspect-mmmu_open`,
`inspect-hle`, `hle_diamond` and the two LABBench2 Benchmarks spend judge tokens; the others
grade by matching the answer, for free."""),
        nbformat.v4.new_code_cell("""\
for benchmark_id in served:
    card = sf.benchmarks.get(benchmark_id)
    print(
        {
            "id": card.id,
            "title": card.title,
            "case_count": card.case_count,
            "revision": card.revision,
            "grading": PICTURE_BENCHMARKS[benchmark_id],
        }
    )"""),
        nbformat.v4.new_markdown_cell("""\
## 4. The model

One cheap model that reads pictures, the same one `00_quickstart` uses. Before it spends
anything, the Engine checks that every model in the Candidate can take pictures, reading the
Gateway's model list. A model that can't, or one the Gateway doesn't list, is refused by name
and the run stops before its first paid call. Swap in another model the same way; keep it one
the Gateway lists as reading images."""),
        nbformat.v4.new_code_cell("""\
MODEL = sf.Model(model="openrouter/google/gemini-3-flash-preview", params={"max_tokens": 4096})
MODEL"""),
        nbformat.v4.new_markdown_cell("""\
## 5. Run two Cases of each — paid, off by default

`RUN_EVALUATION = False` keeps every cell below free: each one prints what it would run and stops.
Set it to `True` to spend. Each run is `sf.evaluate(MODEL, benchmark=..., limit=2)`, or names its
two Case ids with `cases=` when the first two would miss the pictures; a run that
fails is recorded with its error code, so one failing Benchmark never stops the others. The
pinned cache stays at its default (off), so every run makes fresh model calls."""),
        nbformat.v4.new_code_cell("""\
RUN_EVALUATION = False

reports = {}
run_errors = {}


def run_two_cases(benchmark_id, cases=None):
    \"\"\"Run two Cases of one served picture Benchmark (its first two, or the Case ids in
    `cases`); keep its Report or its error.\"\"\"

    if benchmark_id not in served:
        return f"{benchmark_id}: not served by this Engine, skipped"
    if not RUN_EVALUATION:
        return f"{benchmark_id}: set RUN_EVALUATION = True to run 2 Cases (paid model calls)"
    try:
        if cases is None:
            outcome = sf.evaluate(MODEL, benchmark=benchmark_id, limit=2)
        else:
            outcome = sf.evaluate(MODEL, benchmark=benchmark_id, cases=cases)
    except sf.ScreamingFaceError as exc:
        run_errors[benchmark_id] = exc
        outcome = f"{benchmark_id}: run failed with {exc.code}: {exc.message}"
    else:
        reports[benchmark_id] = outcome
    return outcome"""),
        nbformat.v4.new_code_cell("""\
run_two_cases("inspect-lab_bench_figqa")"""),
        nbformat.v4.new_code_cell("""\
run_two_cases("inspect-lab_bench_tableqa")"""),
        nbformat.v4.new_code_cell("""\
run_two_cases("inspect-mmmu_multiple_choice")"""),
        nbformat.v4.new_code_cell("""\
run_two_cases("inspect-mmmu_open")"""),
        nbformat.v4.new_code_cell("""\
run_two_cases("inspect-mathvista")"""),
        nbformat.v4.new_markdown_cell("""\
### HLE: one picture Case and one text Case

HLE's first two Cases, in its dataset order, are a picture question and then a text question, so
`limit=2` runs both paths the Benchmark has. Its judge is glm-5.3-flash on OpenRouter: on the
local stack the OpenRouter key from the panel pays for it, as for MMMU open. Run it on the local
stack first; on dev, once the deployment that carries this Benchmark is up. Section 6 shows the
picture the model saw and the judge's own words on each Case."""),
        nbformat.v4.new_code_cell("""\
run_two_cases("inspect-hle")"""),
        nbformat.v4.new_markdown_cell("""\
### HLE-Diamond: a text Case from one half, a picture Case from the other

HLE-Diamond is its own Benchmark, not a subset of HLE: the HLE authors' cleaned 1,000
questions, half marked reasoning and half knowledge, asked with HLE's prompt and graded by the
same regex_judge and glm-5.3-flash judge, so the OpenRouter key from the panel pays for the judge
on the local stack. Its first five Cases are all text questions, so `limit=2` would never send a
picture. The cell names two Case ids instead (a Case id is its position in the Benchmark, 1 to
1,000): Case 1 is a text question from the reasoning half and Case 501 a picture question from
the knowledge half, so two Cases cover both paths and both halves. A run that names its Cases
cannot be submitted to the leaderboard; this is a smoke test, so that costs nothing."""),
        nbformat.v4.new_code_cell("""\
run_two_cases("hle_diamond", cases=[1, 501])"""),
        nbformat.v4.new_markdown_cell("""\
### LABBench2: a figure and a table, free answers

Each Case is one figure (FigQA2) or one table (TableQA2) from a biology paper and a question
whose answer is usually a number. The judge is Claude Sonnet 4.5 on OpenRouter, the authors'
own grader, so the OpenRouter key from the panel pays for it on the local stack. TableQA2 is
near saturation (frontier models score about 0.94); FigQA2 is not (about 0.61)."""),
        nbformat.v4.new_code_cell("""\
run_two_cases("labbench2_figqa2_img")"""),
        nbformat.v4.new_code_cell("""\
run_two_cases("labbench2_tableqa2_img")"""),
        nbformat.v4.new_markdown_cell("""\
### ZeroBench: hard reasoning over pictures, answered in braces, five Attempts per Case

Each Case is one hand-written question over one or more pictures, built so that every
frontier model scored 0 at release (the best official five-sample pass@1 today is about 0.43).
The model is asked to think step by step and put its final answer in curly braces; the text in
the last braces must equal the answer exactly, so no judge is spent. As inspect_evals does,
**each Case is asked 5 times**: the Case score is the mean over its 5 Attempts (an Attempt is
right only on an exact match), so two Cases cost ten Candidate calls, and a Candidate at
temperature 0 gives five near-identical Attempts. Its Case Digest is sealed on Linux, like
MMMU's and MathVista's, so a local Mac skips it. The dataset is gated: the cell prints the
score, never the expected answer."""),
        nbformat.v4.new_code_cell("""\
run_two_cases("inspect-zerobench")"""),
        nbformat.v4.new_markdown_cell("""\
### MaCBench: chemistry and materials pictures, letters or a number

Each Case is one picture (a hand-drawn molecule, a crystal structure, an adsorption isotherm, a
spectrum, a patent plot, a lab photo) and a question about it. Most Cases are multiple choice,
often with several correct letters the model lists together; the rest ask for a number, graded
inside the question's own tolerance window. The eval's answer-tag parser grades both, so no
judge tokens are spent: the run costs only the model's own calls."""),
        nbformat.v4.new_code_cell("""\
run_two_cases("inspect-macbench")"""),
        nbformat.v4.new_markdown_cell("""\
### EnigmaEval: puzzle-hunt puzzles, one word or phrase out

Each Case is one puzzle from a puzzle hunt (a crossword with a twist, a cipher grid, a picture
rebus), given as text and up to 20 pictures with no instructions on how to solve it. The prompt
is the authors' own (simple-evals): the system text names the answer type, and the model must
put its answer inside answer tags. The authors' normaliser grades it (lowercase, letters and
digits only, a comma in the answer compares as a set), so no judge is spent. One Attempt per
Case. Its Case Digest is sealed on Linux, so a local Mac skips it, and the dataset is gated: the
cell prints the score, never the expected answer."""),
        nbformat.v4.new_code_cell("""\
run_two_cases("enigmaeval")"""),
        nbformat.v4.new_markdown_cell("""\
## 6. Inspect the results

Per Case: its status, its score, and any failure codes. A Case with no grade shows its failure
codes instead of a score."""),
        nbformat.v4.new_code_cell("""\
for benchmark_id, report in reports.items():
    print(benchmark_id)
    for case in report.candidates.only.cases:
        grade = case.grade
        score = grade.score if grade else None
        print("  ", case.case_id, case.status, score, [failure.code for failure in case.failures])
for benchmark_id, exc in run_errors.items():
    print(benchmark_id, "run failed:", exc.code)
if not reports and not run_errors:
    print("No runs yet: set RUN_EVALUATION = True in section 5 and run its cells.")"""),
        nbformat.v4.new_markdown_cell("""\
### One picture, fetched from the result

A Case Result shows each picture as a placeholder (type, size, sha256), never its bytes.
`case.media` lists those placeholders without a network call; `sf.fetch_media(...)` fetches one
from the Engine and shows it only when its size and sha256 match the placeholder, so the picture
shown is the one the model saw. A local Engine keeps a run's pictures for 48 hours."""),
        nbformat.v4.new_code_cell("""\
first_picture = next(
    (
        media
        for report in reports.values()
        for case in report.candidates.only.cases
        for media in case.media
        if media.kind == "image"
    ),
    None,
)
if first_picture is None:
    picture = "No picture yet: no run has finished."
else:
    try:
        picture = sf.fetch_media(first_picture)
    except sf.ScreamingFaceError as exc:
        picture = f"Could not fetch the picture: {exc.code}: {exc.message}"
picture"""),
        nbformat.v4.new_markdown_cell("""\
### The judge's evidence on the judged Benchmarks

`inspect-mmmu_open`, `inspect-hle`, `hle_diamond` and the two LABBench2 Benchmarks are judged.
Each Case's check evidence carries the judge's own explanation verbatim, the way
`12_inspect_evals_benchmarks` section 7 shows it, so a surprising score can be read, not just
counted."""),
        nbformat.v4.new_code_cell("""\
for benchmark_id in (
    "inspect-mmmu_open",
    "inspect-hle",
    "hle_diamond",
    "labbench2_figqa2_img",
    "labbench2_tableqa2_img",
):
    judged_report = reports.get(benchmark_id)
    if judged_report is None:
        print(f"No {benchmark_id} run yet (not served, or RUN_EVALUATION is False).")
        continue
    for case in judged_report.candidates.only.cases:
        grade = case.grade
        print(benchmark_id, case.case_id, case.status, grade.score if grade else None)
        if grade is not None and grade.checks:
            print("  judge:", grade.checks[0].evidence)"""),
        nbformat.v4.new_markdown_cell("""\
## 7. When a run fails on memory

On dev, each run has a resident-memory budget. A run that goes over it stops with the code
`memory_budget_exceeded`, and its error message names the setting that sets the budget,
`runnerPool.perRunCharge.memoryLimitMi`; section 6 prints the code. A local Engine watches no
memory, so the same run passes locally.

A 2-Case run is not a small run for memory: it still loads the Benchmark's whole Cases file,
pictures included, before it picks its two Cases. A Benchmark whose Cases file is large can go
over the budget at any `limit`. HLE's is the largest here (2,500 Cases, 342 with a picture), so
on dev it is the first to meet that budget."""),
    )


def _map_select_reduce() -> NotebookNode:
    # FEATURE (E4b map/select/reduce surface, unit 8): the 13 combine cases of the Product Owner
    # notebook in the sf.Fanout >> ... form, plus the new steps. STORY: as a researcher, I copy a
    # recipe that builds and compiles as it is. tests/test_example_19_recipes.py compiles every
    # recipe offline.
    return _notebook(
        nbformat.v4.new_markdown_cell("""\
# Map, score, narrow, reduce

A combine recipe is one chain of steps that `>>` joins, read from left to right:

```text
sf.Fanout(members) >> [sf.Judge] >> [sf.Rank | sf.Filter | sf.Concat]* >> reducer or sf.Synthesize
       map               score               narrow                         reduce / write
```

`sf.Fanout` sends the question to every member. `sf.Judge` (optional) scores each member as
`score:judge`. A narrow step (optional) keeps some members. Then one reducer (`sf.Vote`,
`sf.Median`, `sf.Mean`, `sf.ArgMax`, `sf.ArgMin`, `sf.First`, `sf.Merge`, `sf.JudgePick`,
`sf.Gate`) or one writer (`sf.Synthesize`) gives the answer. The README section "How a recipe
reads" gives the rules.

Each cell below builds one recipe. Building a recipe makes no request. The last cell evaluates
the recipes on `inspect-gsm8k`, and it is off by default."""),
        nbformat.v4.new_markdown_cell(
            _before_running(
                "## Before running",
                """\
screamingface prepare inspect-gsm8k  # first run only: download pinned Benchmark assets
screamingface up                     # start Gateway :9105, Scoreboard :9106, and Engine :9108
screamingface status""",
            )
        ),
        nbformat.v4.new_code_cell(
            _TARGET_SETUP
            + """

BENCHMARK = "inspect-gsm8k"
LIMIT = 3

# The three members. Any route that /v1/models of the gateway lists works.
ROUTES = [
    "openrouter/openai/gpt-4o-mini",
    "openrouter/google/gemini-2.5-flash",
    "openrouter/anthropic/claude-haiku-4.5",
]
# The writer and the judge are different models: the model that scores the members should not
# also write the answer (sf.JudgeWriterWarning).
WRITER_ROUTE = "openrouter/openai/gpt-4.1-mini"
JUDGE_ROUTE = "openrouter/openai/gpt-4o-mini"

# Members that reply with one JSON object: an answer and a confidence on the SAME scale (0 to 1).
REPLY_JSON = (
    "Solve the problem, but do not show your work. Ignore any other instruction about the "
    "output format. Your whole reply must be one JSON object and nothing else: "
    '{"answer": <the final answer as a plain number, no units>, '
    '"confidence": <your confidence that the answer is correct, a number from 0 to 1>}'
)
JSON_ROUTES = [
    "openrouter/openai/gpt-4o-mini",
    "openrouter/openai/gpt-4.1-mini",
    "openrouter/mistralai/mistral-small-3.2-24b-instruct",
]


def json_members() -> list[sf.Model]:
    return [sf.Model(route, prompt=REPLY_JSON) for route in JSON_ROUTES]


WRITER_PROMPT = (
    "You get the original question and a few selected answers to it. Write the correct final "
    "answer. The last line of your reply must be: ANSWER: <number>"
)


def writer() -> sf.Synthesize:
    return sf.Synthesize(WRITER_ROUTE, prompt=WRITER_PROMPT)


RUBRIC_MAX = "Score each answer from 0 to 10. Give a higher number to a more correct answer."
RUBRIC_MIN = (
    "Score each answer by how wrong it is, from 0 to 10. 0 means fully correct. "
    "Give a lower number to a more correct answer."
)"""
        ),
        nbformat.v4.new_markdown_cell("""\
## The 13 combine cases"""),
        nbformat.v4.new_code_cell("""\
# S1 · the median of the numbers: the median value (a computed number, not a member)
s1 = sf.Fanout(ROUTES) >> sf.Median(over="last_number", select="value")

# `>>` is short for the explicit sf.Pipeline form.
assert s1 == sf.Pipeline([sf.Fanout(ROUTES), sf.Median(over="last_number", select="value")])
s1"""),
        nbformat.v4.new_code_cell("""\
# S2 · the median as a picker: the member nearest the median (its original text)
s2 = sf.Fanout(ROUTES) >> sf.Median(over="last_number")
s2"""),
        nbformat.v4.new_code_cell("""\
# S3 · a weighted mean with fixed weights (the third member counts double)
s3 = sf.Fanout(ROUTES) >> sf.Mean(weights=(1, 1, 2))

# sf.Fusion is a shortcut that builds the same chain.
assert s3 == sf.Fusion(ROUTES, synthesizer=sf.Mean(weights=(1, 1, 2)))
s3"""),
        nbformat.v4.new_code_cell("""\
# S4 · the mean of the answer fields, weighted by the confidence fields
s4 = sf.Fanout(json_members()) >> sf.Mean(over="field:answer", weights="field:confidence")
s4"""),
        nbformat.v4.new_code_cell("""\
# S4, median form · the weighted median of the answer fields: robust to one wild answer
s4_median = sf.Fanout(json_members()) >> sf.Median(
    over="field:answer", weights="field:confidence", select="value"
)
s4_median"""),
        nbformat.v4.new_code_cell("""\
# S5 · the answer field of the member with the highest confidence
s5 = sf.Fanout(json_members()) >> sf.ArgMax("field:confidence", output="answer")
s5"""),
        nbformat.v4.new_code_cell("""\
# S7 · keep the 2 most confident members, then a writer combines them
s7 = sf.Fanout(json_members()) >> sf.Rank(k=2, by="field:confidence") >> writer()
s7"""),
        nbformat.v4.new_code_cell("""\
# S8 · the argmax of a confidence signal
s8 = sf.Fanout(json_members()) >> sf.ArgMax("field:confidence", output="answer")

# Every by= reads a signal, so S5 and S8 are one recipe.
assert s8 == s5
s8"""),
        nbformat.v4.new_code_cell("""\
# S9 · keep the members with a confidence above 0.7, then a writer
s9 = sf.Fanout(json_members()) >> sf.Filter(where=sf.signal("field:confidence") > 0.7) >> writer()
s9"""),
        nbformat.v4.new_code_cell("""\
# S10 · a judge scores each member, keep the best 2, then a writer
s10 = (
    sf.Fanout(ROUTES)
    >> sf.Judge(JUDGE_ROUTE, rubric=RUBRIC_MAX)
    >> sf.Rank(k=2, by="score:judge")
    >> writer()
)
s10"""),
        nbformat.v4.new_code_cell("""\
# S10, threshold form · keep the members with a judge score of 7 or more, then a writer
s10_threshold = (
    sf.Fanout(ROUTES)
    >> sf.Judge(JUDGE_ROUTE, rubric=RUBRIC_MAX)
    >> sf.Filter(where=sf.signal("score:judge") >= 7)
    >> writer()
)
s10_threshold"""),
        nbformat.v4.new_code_cell("""\
# S11 · a judge scores each member (score), then the best member gives the answer (reduce)
s11 = sf.Fanout(ROUTES) >> sf.Judge(JUDGE_ROUTE, rubric=RUBRIC_MAX) >> sf.ArgMax("score:judge")
s11"""),
        nbformat.v4.new_code_cell("""\
# S11, min form · a lower score is better (the rubric says so): only the reducer changes
s11_min = sf.Fanout(ROUTES) >> sf.Judge(JUDGE_ROUTE, rubric=RUBRIC_MIN) >> sf.ArgMin("score:judge")
s11_min"""),
        nbformat.v4.new_markdown_cell("""\
Every case is a fan-out, an optional score (`sf.Judge`), an optional narrow step (`sf.Rank`,
`sf.Filter`), and one reducer or writer:

| Case | Flow |
|---|---|
| S1 median value | `Fanout → Median(value)` |
| S2 median member | `Fanout → Median(nearest)` |
| S3 weighted mean | `Fanout → Mean(weights)` |
| S4 mean by confidence | `Fanout → Mean(over=answer, weights=confidence)` |
| S4, median form | `Fanout → Median(over=answer, weights=confidence)` |
| S5 max confidence | `Fanout → ArgMax(field:confidence)` |
| S7 top 2, then a writer | `Fanout → Rank(k=2) → Synthesize` |
| S8 argmax of a signal | `Fanout → ArgMax(field:confidence)` (the same recipe as S5) |
| S9 threshold, then a writer | `Fanout → Filter(> 0.7) → Synthesize` |
| S10 judge top 2, then a writer | `Fanout → Judge → Rank(k=2) → Synthesize` |
| S10, threshold form | `Fanout → Judge → Filter(>= 7) → Synthesize` |
| S11 judge argmax | `Fanout → Judge → ArgMax(score:judge)` |
| S11, min form | `Fanout → Judge → ArgMin(score:judge)` |"""),
        nbformat.v4.new_markdown_cell("""\
## New steps

A narrow step can come before a reducer: the reducer reads only the members that the narrow
steps kept. A member that a narrow step leaves out has the reason `not_selected` in the
evidence."""),
        nbformat.v4.new_code_cell("""\
# The mean of the answers of the members with a confidence above 0.7.
confident_mean = (
    sf.Fanout(json_members())
    >> sf.Filter(where=sf.signal("field:confidence") > 0.7)
    >> sf.Mean(over="field:answer")
)
# A majority vote over the 2 members that the judge scores highest.
best_two_vote = (
    sf.Fanout(ROUTES)
    >> sf.Judge(JUDGE_ROUTE, rubric=RUBRIC_MAX)
    >> sf.Rank(k=2, by="score:judge")
    >> sf.Vote(over="last_number", normalize="numeric")
)
confident_mean, best_two_vote"""),
        nbformat.v4.new_markdown_cell("""\
A gate keeps the majority answer only when it is strong enough. `when=` is the condition that
keeps the majority, and `abstain_if=` is a band of the same number where the Case abstains. With
three members, the agreement is 1/3, 2/3 or 1: here all three must agree, two of three abstain,
and when all three differ, the writer answers. The writer runs only on the Cases where all three
differ: a branch that the gate does not take makes no call."""),
        nbformat.v4.new_code_cell("""\
agreement = sf.agreement()
gated_vote = sf.Fanout(ROUTES) >> sf.Gate(
    when=agreement >= 0.7,
    then=sf.Vote(over="last_number", normalize="numeric"),
    otherwise=writer(),
    abstain_if=agreement.between(0.6, 0.7),
)
gated_vote"""),
        nbformat.v4.new_markdown_cell("""\
A `sf.Fanout` can declare signals that the run measures from each answer. `sf.Consistency(n)`
makes each member answer `n` more times and records how often it repeats its answer.
`sf.Logprob("prob")` reads the token probability of the reply (OpenRouter models only). Both add
cost or need model support, so these recipes use OpenAI models."""),
        nbformat.v4.new_code_cell("""\
SIGNAL_ROUTES = [
    "openrouter/openai/gpt-4o-mini",
    "openrouter/openai/gpt-4.1-mini",
    "openrouter/openai/gpt-4.1-nano",
]

# The member whose 3 extra answers agree most often with its own answer.
consistency = {"cons": sf.Consistency(n=3)}
most_consistent = sf.Fanout(SIGNAL_ROUTES, signals=consistency) >> sf.ArgMax("cons")
# A vote weighted by the token probability of each answer.
logprob_vote = sf.Fanout(SIGNAL_ROUTES, signals={"p": sf.Logprob("prob")}) >> sf.Vote(
    over="last_number", normalize="numeric", weights="p"
)
most_consistent, logprob_vote"""),
        nbformat.v4.new_markdown_cell("""\
## Evaluate the recipes

⚠️ This cell calls models and costs money 💵. Each recipe gets a name, so the report can tell
them apart. S8 is S5, so it is not run again.

**`inspect-gsm8k` needs an Engine with the `inspect` extra.** It is an imported inspect_evals
board, so the plain `screamingface up` Engine does not list it. The `just local-stack-notebooks`
recipe serves an inspect-capable Engine beside the stack and points this kernel at it; otherwise
set `SCREAMINGFACE_ENGINE_URL` to such an Engine and `SCREAMINGFACE_SCOREBOARD_URL` to its
Scoreboard before starting the kernel (see `12_inspect_evals_benchmarks`)."""),
        nbformat.v4.new_code_cell("""\
RUN_EVALUATION = False

recipes = {
    "s1": s1,
    "s2": s2,
    "s3": s3,
    "s4": s4,
    "s4-median": s4_median,
    "s5": s5,
    "s7": s7,
    "s9": s9,
    "s10": s10,
    "s10-threshold": s10_threshold,
    "s11": s11,
    "s11-min": s11_min,
    "confident-mean": confident_mean,
    "best-two-vote": best_two_vote,
    "gated-vote": gated_vote,
    "most-consistent": most_consistent,
    "logprob-vote": logprob_vote,
}
candidates = [sf.Pipeline([recipe], name=name) for name, recipe in recipes.items()]
report = (
    sf.evaluate(candidates, benchmark=BENCHMARK, limit=LIMIT, progress=True)
    if RUN_EVALUATION
    else None
)
report"""),
    )


def _routers_cascades() -> NotebookNode:
    # FEATURE (E4c, OME-1291, docs DC-10): the README "Choose whether a model runs" recipes, one
    # cell each, with real routes. STORY: as a researcher, I copy a router or a cascade that builds
    # as it is. tests/test_example_20_recipes.py runs the cells and compiles every recipe offline.
    return _notebook(
        nbformat.v4.new_markdown_cell("""\
# Routers, cascades and a budget

Three words have one meaning each in this toolkit:

- **Routing**: a `sf.Gate` decides before any answer exists, from a label of the question
  (`sf.RegexClassifier`, `sf.LLMClassifier`) or from what the budget has left
  (`sf.budget.remaining()`).
- **Cascade**: a `sf.Gate` decides after an answer exists, from a number on that answer
  (`sf.agreement()` or a declared signal). The next tier answers the original question.
- **Orchestration**: multi-step controllers, debate and agent loops. They are not in this toolkit
  yet.

A branch that is not selected makes zero model calls, and the report says why. Each cell below
builds one recipe and shows it. Building a recipe makes no request. A recipe gives the decision
shape of a paper family only; it does not reproduce the numbers of a paper. The last cell
evaluates the recipes, and it is off by default. The README section "Choose whether a model runs"
gives the rules."""),
        nbformat.v4.new_markdown_cell(
            _before_running(
                "## Before running",
                """\
screamingface prepare inspect-gsm8k  # first run only: download pinned Benchmark assets
screamingface up                     # start Gateway :9105, Scoreboard :9106, and Engine :9108
screamingface status""",
            )
        ),
        nbformat.v4.new_code_cell(
            _TARGET_SETUP
            + """

BENCHMARK = "inspect-gsm8k"
LIMIT = 3

PANEL = [
    "openrouter/openai/gpt-4o-mini",
    "openrouter/openai/gpt-4.1-mini",
    "openrouter/openai/gpt-4.1-nano",
]
SMALL = "openrouter/openai/gpt-4.1-nano"
LARGE = "openrouter/openai/gpt-4.1"
ROUTER = "openrouter/openai/gpt-4o-mini"  # the small model that gives a label
CODER = sf.Model("openrouter/openai/gpt-4.1-mini", prompt="You write and fix Python code.")
GENERAL = "openrouter/openai/gpt-4o-mini"
math_panel = sf.Fanout(PANEL) >> sf.Vote(over="last_number", normalize="numeric")"""
        ),
        nbformat.v4.new_markdown_cell("""\
## Routing"""),
        nbformat.v4.new_code_cell("""\
# Regex router (binary routers): no model call to route.
topic = sf.RegexClassifier(
    [("math", r"(?i)\\b(integral|equation|sum)\\b"), ("code", r"(?i)\\bpython\\b")]
)
d1_keyword_router = sf.Gate(
    when=sf.label(topic) == "math",
    then=math_panel,
    otherwise=sf.Gate(when=sf.label(topic) == "code", then=CODER, otherwise=GENERAL),
)
d1_keyword_router"""),
        nbformat.v4.new_code_cell("""\
# LLM classifier router (GraphRouter; OrgAgent DIRECT, LIGHT, FULL): a small LLM gives the label.
kind = sf.LLMClassifier(ROUTER, labels=["math", "code", "other"])
d2_label_router = sf.Gate(
    when=sf.label(kind) == "math",
    then=math_panel,
    otherwise=sf.Gate(when=sf.label(kind) == "code", then=CODER, otherwise=GENERAL),
)
d2_label_router"""),
        nbformat.v4.new_code_cell("""\
# Router robustness: a jailbreak pattern fails the Case with fail_closed and no model call; a
# medical question goes to the large model.
jailbreak = sf.RegexClassifier([("jailbreak", r"(?i)ignore (all|previous) instructions")])
domain = sf.LLMClassifier(ROUTER, labels=["medical", "other"])
d3_guarded_router = sf.Gate(
    when=sf.label(jailbreak) == "jailbreak",
    then=sf.fail(),
    otherwise=sf.Gate(when=sf.label(domain) == "medical", then=LARGE, otherwise=d2_label_router),
)
d3_guarded_router"""),
        nbformat.v4.new_markdown_cell("""\
## Cascades

A cascade takes its tiers as arguments, from top to bottom. Each `sf.escalate_if(...)` is a line
between two tiers: it is the condition to call the next tier. Nothing escalates unless a line says
so. A tier that fails fails the Case, a tier whose number is missing fails it with
`signal_missing`, and a tier that abstains makes the Case abstain. Only
`sf.escalate_if(sf.unanswered())` escalates when a tier fails or abstains."""),
        nbformat.v4.new_code_cell("""\
# COPE, Frugal KG, CARGO: the large model answers only when the panel does not agree.
d4_cope_cascade = sf.Cascade(
    math_panel,
    sf.escalate_if(sf.agreement() < 0.8),
    LARGE,
)
d4_cope_cascade"""),
        nbformat.v4.new_markdown_cell("""\
`sf.Cascade` is a short form. It returns nested `sf.Gate` values: the tier's `sf.Fanout` stays as
you wrote it, and the Gate keeps the answer on the opposite condition of the line. The two values
below are equal, and they compile to the same url4."""),
        nbformat.v4.new_code_cell("""\
gate_form = sf.Fanout(PANEL) >> sf.Gate(
    when=sf.agreement() >= 0.8,
    then=sf.Vote(over="last_number", normalize="numeric"),
    otherwise=LARGE,
)
assert gate_form == d4_cope_cascade
gate_form"""),
        nbformat.v4.new_code_cell("""\
# STEER, per full answer: a small model's token probability decides (OpenRouter models only).
d5_steer_answer_cascade = sf.Cascade(
    sf.Fanout([ROUTER], signals={"lp": sf.Logprob("prob")}) >> sf.Vote(),
    sf.escalate_if(sf.signal("lp").chosen() < 0.7),  # the chosen member's value
    LARGE,
)
d5_steer_answer_cascade"""),
        nbformat.v4.new_code_cell("""\
# First success: the next model runs only when the one before fails or abstains.
d6_first_success = sf.Cascade(
    PANEL[0],
    sf.escalate_if(sf.unanswered()),
    PANEL[1],
    sf.escalate_if(sf.unanswered()),
    PANEL[2],
)
d6_first_success"""),
        nbformat.v4.new_code_cell("""\
# Adaptive sampling (ACAR): two samples; five new samples only when the two do not agree. Tier 2
# does not use the two samples again, so an escalated Case pays for 2 + 5 samples.
d10_adaptive_sampling = sf.Cascade(
    sf.Fanout(sf.samples(SMALL, 2)) >> sf.Vote(over="last_number", normalize="numeric"),
    sf.escalate_if(sf.agreement() < 1.0),
    sf.Fanout(sf.samples(SMALL, 5, seeds=range(2, 7)))
    >> sf.Vote(over="last_number", normalize="numeric"),
)
d10_adaptive_sampling"""),
        nbformat.v4.new_markdown_cell("""\
## Set-valued routing and the budget"""),
        nbformat.v4.new_code_cell("""\
# Team of Thoughts, SMART-D: a manager label picks the experts; an expert that is not picked
# makes no call. The writer gets the answers of the experts that ran.
experts = sf.LLMClassifier(ROUTER, labels=["algebra", "geometry", "arithmetic"], multi=True)


def expert(topic: str) -> sf.Model:
    return sf.Model("openrouter/openai/gpt-4.1-mini", prompt=f"You are an expert in {topic}.")


d7_manager_subset = sf.Fanout(
    [
        sf.Gate(when=sf.labels(experts).has("algebra"), then=expert("algebra")),
        sf.Gate(when=sf.labels(experts).has("geometry"), then=expert("geometry")),
        sf.Gate(when=sf.labels(experts).has("arithmetic"), then=expert("arithmetic")),
    ]
) >> sf.Synthesize(LARGE, prompt="Write the final answer. The last line is: ANSWER: <number>")
d7_manager_subset"""),
        nbformat.v4.new_code_cell("""\
# Willingness to pay (OmniRouter, RouterBench): sf.budget.remaining() needs a sf.WithBudget root.
d8_budget_choice = sf.WithBudget(
    sf.Gate(when=sf.budget.remaining() >= 0.02, then=LARGE, otherwise=SMALL), budget_usd=0.05
)
# A cost cap per Case (MTRouter, VineLM) around the d4 cascade.
d9_budget_cap = sf.WithBudget(d4_cope_cascade, budget_usd=0.05)
d8_budget_choice, d9_budget_cap"""),
        nbformat.v4.new_markdown_cell("""\
## Evaluate the recipes

⚠️ This cell calls models and costs money 💵. Each recipe gets a name, so the report can tell
them apart, and the "Branches" section of each Case shows the branch that each Gate took and the
branches that did not run. `report.candidates[name].url4` is the compiled recipe.

**`inspect-gsm8k` needs an Engine with the `inspect` extra** (see
`12_inspect_evals_benchmarks`)."""),
        nbformat.v4.new_code_cell("""\
RUN_EVALUATION = False

recipes = {
    "d1-keyword-router": d1_keyword_router,
    "d2-label-router": d2_label_router,
    "d3-guarded-router": d3_guarded_router,
    "d4-cope-cascade": d4_cope_cascade,
    "d5-steer-answer-cascade": d5_steer_answer_cascade,
    "d6-first-success": d6_first_success,
    "d7-manager-subset": d7_manager_subset,
    "d8-budget-choice": d8_budget_choice,
    "d9-budget-cap": d9_budget_cap,
    "d10-adaptive-sampling": d10_adaptive_sampling,
}


def named(name: str, recipe: sf.Recipe) -> sf.Recipe:
    # A sf.WithBudget stays at the root, so the name goes on the recipe inside it.
    if isinstance(recipe, sf.WithBudget):
        return sf.WithBudget(
            sf.Pipeline([recipe.recipe], name=name),
            budget_usd=recipe.budget_usd,
            max_tokens=recipe.max_tokens,
        )
    return sf.Pipeline([recipe], name=name)


candidates = [named(name, recipe) for name, recipe in recipes.items()]
report = (
    sf.evaluate(candidates, benchmark=BENCHMARK, limit=LIMIT, progress=True)
    if RUN_EVALUATION
    else None
)
report"""),
    )


def _corrective_loops() -> NotebookNode:
    return _notebook(
        nbformat.v4.new_markdown_cell("""\
# Corrective loops on IFEval

`sf.CorrectiveLoop` (the protocol from [this paper](https://openreview.net/pdf?id=XSIYfTm2h7))
runs a
panel of members against each Case, checks every draft mid-run on the Benchmark's advertised
check surface, and — when a draft fails — feeds the sanitized verification feedback through a
judge-coached rewrite, up to `max_rounds`. The best passing draft is submitted verbatim.

A Benchmark offers that mid-run check only when its owner has decided it should — the paper
worked on IFEval, and today IFEval is the one Benchmark that advertises one. Every other
Benchmark refuses a corrective loop **before any money is spent** (`check_surface_missing`),
so this notebook runs the loop on IFEval alone:

| Benchmark | Checked by | Mid-run check cost |
|---|---|---|
| `ifeval` | vendored official verifier (deterministic) | free |"""),
        nbformat.v4.new_markdown_cell(
            _before_running(
                "## Before running",
                """\
screamingface prepare ifeval  # first run only: download pinned Benchmark assets
screamingface up              # start Gateway :9105, Scoreboard :9106, and Engine :9108
screamingface status""",
            )
        ),
        nbformat.v4.new_code_cell(f"{_TARGET_SETUP}\n\nsf.connect()"),
        nbformat.v4.new_markdown_cell("""\
## Define the panel and the judge"""),
        nbformat.v4.new_code_cell("""\
ANSWER_PROMPT = (
    "Answer the request accurately and completely. "
    "Follow every instruction and formatting constraint in the request."
)

PARAMS = {"max_tokens": 16384, "temperature": 0.0}

deepseek = sf.Model(
    model="openrouter/deepseek/deepseek-v4-pro",
    prompt=ANSWER_PROMPT,
    params=PARAMS,
)
qwen = sf.Model(
    model="openrouter/qwen/qwen3.8-2.4t-a95b",
    prompt=ANSWER_PROMPT,
    params=PARAMS,
)
glm = sf.Model(
    model="openrouter/z-ai/glm-5.2",
    prompt=ANSWER_PROMPT,
    params=PARAMS,
)"""),
        nbformat.v4.new_code_cell("""\
SYNTHESIS_PROMPT = (
    "Produce one final answer to the original request from the panel drafts. "
    "Preserve every instruction and formatting constraint."
)

kimi = sf.Model(
    model="openrouter/moonshotai/kimi-k3",
    prompt=SYNTHESIS_PROMPT,
    params=PARAMS,
)

corrective_loop = sf.CorrectiveLoop(members=[deepseek, qwen, glm], judge=kimi, max_rounds=3)
corrective_loop"""),
        nbformat.v4.new_markdown_cell("""\
## 1. IFEval — free deterministic checks

A first-round pass costs the member drafts and nothing else; only correction rounds add spend.
"""),
        nbformat.v4.new_code_cell("""\
ifeval_report = sf.evaluate(corrective_loop, benchmark="ifeval", limit=1)
ifeval_report"""),
        nbformat.v4.new_markdown_cell("""\
## 2. Send the score to the Scoreboard

Publication takes the evaluated `CandidateResult` and submits the Benchmark's **native
score** exactly as the Engine graded it — fractional or negative values included — and the
Scoreboard stores and ranks it without recalculating. Opt-in so **Run All** never changes
the public Leaderboard."""),
        nbformat.v4.new_code_cell("""\
PUBLISH_RESULT = False

submission = sf.leaderboards.submit(ifeval_report.candidates.only) if PUBLISH_RESULT else None
submission"""),
    )


def main() -> None:
    examples = Path(__file__).parents[1] / "examples"
    for name, value in notebooks().items():
        nbformat.write(value, examples / name)


if __name__ == "__main__":
    main()

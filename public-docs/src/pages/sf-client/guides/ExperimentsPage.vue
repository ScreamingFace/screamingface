<script setup lang="ts">
import { RouterLink } from 'vue-router'
import DocLayout from '@/components/layout/DocLayout.vue'
import NbCell from '@/components/nb/NbCell.vue'
import NbTextOut from '@/components/nb/NbTextOut.vue'
import Note from '@/components/ui/Note.vue'
import {
  sfClientNavigation as navigation,
  sfClientVersion as version,
} from '@/navigation/sf-client'

const start = `MODEL = sf.Model("openrouter/google/gemini-3-flash-preview")

report = sf.evaluate(MODEL, benchmark="ifeval", limit=1)
report.run_id`
const startOut = `'run_a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6'`

const detach = `run = sf.evaluate(MODEL, benchmark="ifeval", limit=1, detach=True)
run.id, run.detached, run.state`
const detachOut = `('run_a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6', True, 'running')`

const deadline = `from datetime import timedelta

run = sf.evaluate(MODEL, benchmark="ifeval", limit=1, detach=True, deadline=timedelta(days=3))`

const reattach = `report = sf.runs.get("run_a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6").wait()
report`
const reattachOut = `Report(benchmark='ifeval', candidates=['gemini-3-flash-preview'], ok=True)`

const list = `runs = sf.runs.list(limit=10)
[(r.id, r.benchmark, r.state) for r in runs]`
const listOut = `[('run_a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6', 'ifeval', 'complete'),
 ('run_0f1e2d3c4b5a69788796a5b4c3d2e1f0', 'medxpert', 'running')]`

const filter = `from datetime import UTC, datetime, timedelta

{
    "running": [r.id for r in sf.runs.list(state="running", limit=10)],
    "last_24h": [r.id for r in sf.runs.list(since=datetime.now(UTC) - timedelta(days=1))],
}`
const filterOut = `{'running': ['run_0f1e2d3c4b5a69788796a5b4c3d2e1f0'],
 'last_24h': ['run_a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6', 'run_0f1e2d3c4b5a69788796a5b4c3d2e1f0']}`

const reopen = `run = sf.runs.get(report.run_id).refresh()
progress = run.progress()
{
    "state": run.state,
    "progress": f"{progress.done}/{progress.total} candidates, \${progress.cost_usd}",
    "candidates": [(c.name, c.state, c.error_code) for c in run.candidates],
}`
const reopenOut = `{'state': 'complete',
 'progress': '1/1 candidates, $0.0123',
 'candidates': [('gemini-3-flash-preview', 'succeeded', None)]}`

const wait = `report = run.wait()
report`
const waitOut = `Report(benchmark='ifeval', candidates=['gemini-3-flash-preview'], ok=True)`

const report = `reopened = sf.runs.get(run.id)
try:
    recovered = reopened.report()
except sf.ExecutionError as exc:
    recovered = f"{exc.code}: {exc.hint}"
recovered`
const reportOut = `Report(benchmark='ifeval', candidates=['gemini-3-flash-preview'], ok=True)`

const cancel = `run_to_cancel = sf.runs.get("run_0f1e2d3c4b5a69788796a5b4c3d2e1f0")
run_to_cancel.cancel()

sf.runs.get("run_0f1e2d3c4b5a69788796a5b4c3d2e1f0").state`
const cancelOut = `'canceled'`

const unknown = `try:
    sf.runs.get("run_does_not_exist")
except KeyError:
    print("no such run for this owner")`
const asyncTwins = `run = await sf.runs.get_async(report.run_id)
runs = await sf.runs.list_async(state="running")`
</script>

<template>
  <DocLayout
    title="Managing experiments"
    description="Launch a run, detach it, and find, follow, reopen or cancel it from any notebook."
    :navigation="navigation"
    :version="version"
  >
    <p>
      Every <code>sf.evaluate(...)</code> creates a
      <RouterLink to="/sf-client/api/runs">run</RouterLink> on the engine. A run is the record of one
      experiment: it has an id, a state, and an outcome and cost for each candidate. It outlives the
      cell that launched it, so you can come back to it later, and with <code>detach=True</code> the
      engine keeps running it after your notebook closes. From any notebook or machine you are signed
      in on, for up to 30 days, you can find a run by its id, watch its progress, reopen its
      <RouterLink to="/sf-client/api/reports">Report</RouterLink>, or cancel it, whether it ran on the
      hosted engine or your own stack.
    </p>

    <p>
      Listing and inspecting runs make no model calls. Starting an evaluation is the only step that
      costs money, and cancelling needs an explicit <code>run_id</code>.
    </p>

    <figure class="not-prose" style="margin: var(--space-8) 0">
      <svg
        viewBox="0 0 760 120"
        role="img"
        aria-label="The experiment lifecycle: evaluate creates a run, which you find with sf.runs.list, reopen with sf.runs.get, follow with progress and wait, and finish by opening its report or cancelling it."
        style="width: 100%; height: auto; font-family: var(--f-mono); font-size: 12px"
      >
        <defs>
          <marker
            id="rn-arrow"
            viewBox="0 0 8 8"
            refX="7"
            refY="4"
            markerWidth="6"
            markerHeight="6"
            orient="auto"
          >
            <path d="M0 0 L8 4 L0 8 z" style="fill: var(--text-2)" />
          </marker>
        </defs>
        <g style="stroke: var(--text-2); stroke-width: 1.25; fill: none" marker-end="url(#rn-arrow)">
          <path d="M150 50 H196" />
          <path d="M330 50 H376" />
          <path d="M510 50 H556" />
        </g>
        <g style="fill: var(--surface); stroke: var(--border-strong); stroke-width: 1">
          <rect x="6" y="26" width="144" height="48" />
          <rect x="196" y="26" width="134" height="48" />
          <rect x="376" y="26" width="134" height="48" />
          <rect x="556" y="26" width="198" height="48" />
        </g>
        <g text-anchor="middle" style="fill: var(--text)">
          <text x="78" y="46">sf.evaluate()</text>
          <text x="263" y="46">sf.runs.list()</text>
          <text x="443" y="46">sf.runs.get()</text>
          <text x="655" y="46">report() / cancel()</text>
        </g>
        <g text-anchor="middle" style="fill: var(--text-2); font-size: 10px">
          <text x="78" y="62">creates a run</text>
          <text x="263" y="62">find it</text>
          <text x="443" y="62">reopen + follow</text>
          <text x="655" y="62">finish or stop</text>
        </g>
      </svg>
      <figcaption
        style="
          font-family: var(--f-mono);
          font-size: var(--text-label);
          text-transform: uppercase;
          letter-spacing: 0.08em;
          color: var(--text-2);
          margin-top: var(--space-3);
        "
      >
        An evaluation creates a run; you find it, reopen it, follow it, and finish by opening its
        report or cancelling it.
      </figcaption>
    </figure>

    <Note
      >the ids, timestamps and costs in the examples below are made up. Your own runs will show
      different values.</Note
    >

    <h2>1 · Start an evaluation</h2>

    <p>
      <code>sf.evaluate(...)</code> is the one call that costs money. It returns a
      <RouterLink to="/sf-client/api/reports">Report</RouterLink>, and
      <code>report.run_id</code> is the id of the run it created.
    </p>

    <div class="not-prose">
      <NbCell :count="1" :code="start"><NbTextOut :text="startOut" /></NbCell>
    </div>

    <p>
      By default a run is attached: the call blocks, shows live per-candidate scores, and
      <code>Ctrl-C</code> cancels it on the spot. If nothing is following it any more, say the notebook
      or kernel closed or the laptop went to sleep, the engine stops it about two minutes later. Its
      state then reads <code>"interrupted"</code> with <code>stopped_by="orphaned"</code>. To start a
      run that should outlive the notebook, detach it instead (next).
    </p>

    <Note
      >if the engine does not serve runs, the evaluation still works, but <code>report.run_id</code>
      comes back <code>None</code>. Each candidate also has its own <code>attempt_id</code>, which is
      one attempt of one candidate rather than the whole run. <code>CandidateResult.run_id</code> is
      the old name for that field and is now deprecated.</Note
    >

    <h2>2 · Start it and walk away</h2>

    <p>
      Normally <code>sf.evaluate(...)</code> blocks until the run finishes, then hands you the report.
      With <code>detach=True</code> it returns right away and gives you the run instead, while the
      engine keeps the work going on its own. You can close the notebook, shut the laptop, or reopen
      the run on another machine, and it carries on. Nothing is following a detached run while it
      starts, so it takes no <code>on_event</code> or <code>progress</code> callback, and you cannot
      detach a replay.
    </p>

    <div class="not-prose">
      <NbCell :count="2" :code="detach"><NbTextOut :text="detachOut" /></NbCell>
    </div>

    <p>
      Every detached run has a deadline, so one you forget about will not run forever. It defaults to
      48 hours and can go up to 7 days; set your own with <code>deadline</code>, a
      <code>timedelta</code>. (<code>deadline</code> only works with <code>detach=True</code>; on its
      own it raises <code>ValueError</code>.) When a run reaches its deadline the engine stops it, and
      it ends as <code>"interrupted"</code> with <code>stopped_by="deadline"</code>. Each candidate
      runs for at most 16 hours.
    </p>

    <div class="not-prose">
      <NbCell :count="3" :code="deadline" />
    </div>

    <p>
      To come back to it, look the run up by its id from anywhere you are signed in, on a different
      notebook or a different machine. <code>wait()</code> follows it to the finish and returns the
      report.
    </p>

    <div class="not-prose">
      <NbCell :count="4" :code="reattach"><NbTextOut :text="reattachOut" /></NbCell>
    </div>

    <Note
      >there is no spend cap yet, so a detached run you forget about keeps spending until it finishes
      or hits its deadline. <code>run.cancel()</code> stops it.</Note
    >

    <Note
      >you only sign in once. A run that has started never needs your login again. If your sign-in runs
      out while a notebook is following along, the notebook stops following and tells you how to pick
      the run back up. The run keeps going the whole time.</Note
    >

    <Note
      >to start a detached run's candidates after you have gone, the engine stores your email and each
      candidate's prompts. The <RouterLink to="/learn/ai-gateway">aigateway</RouterLink> already holds
      both, so this is not a new kind of data. The engine encrypts its copy of your email, and both are
      deleted with the run after 30 days.</Note
    >

    <h2>3 · Find your runs</h2>

    <p>
      <code>sf.runs.list()</code> returns your runs, newest first. Pass <code>state</code> to find the
      ones still running, or <code>since</code> (a timezone-aware datetime) to look at recent runs.
      None of this starts any work.
    </p>

    <div class="not-prose">
      <NbCell :count="5" :code="list"><NbTextOut :text="listOut" /></NbCell>
    </div>

    <div class="not-prose">
      <NbCell :count="6" :code="filter"><NbTextOut :text="filterOut" /></NbCell>
    </div>

    <h2>4 · Reopen a run and follow its progress</h2>

    <p>
      <code>sf.runs.get(run_id)</code> returns a snapshot that does not update on its own. Call
      <code>run.refresh()</code> to fetch the latest state from the engine. <code>run.progress()</code>
      reports how many candidates have finished and what has been spent so far, without waiting. A
      candidate that did not succeed carries an <code>error_code</code>. One still waiting for a free
      slot stays <code>"pending"</code> and shows up as "waiting for Engine capacity"; the engine runs
      at most 24 of your candidates at once across all your runs.
    </p>

    <div class="not-prose">
      <NbCell :count="7" :code="reopen"><NbTextOut :text="reopenOut" /></NbCell>
    </div>

    <p>
      <code>run.wait()</code> follows the run until it finishes and hands back its
      <RouterLink to="/sf-client/api/reports">Report</RouterLink>. It works from any machine, not just
      the one that started the run. It blocks the cell while it follows, so reach for it when you
      actually want to wait for the result. If your sign-in runs out partway through,
      <code>wait()</code> stops with <code>login_expired</code>; the run keeps going, and calling
      <code>wait()</code> again after you sign back in picks it up.
    </p>

    <div class="not-prose">
      <NbCell :count="8" :code="wait"><NbTextOut :text="waitOut" /></NbCell>
    </div>

    <h2>5 · Open the run's report</h2>

    <p>
      <code>run.report()</code> builds the run's
      <RouterLink to="/sf-client/api/reports">Report</RouterLink> from the context and per-candidate
      records the engine stored, reusing any results already on this machine and fetching the rest, so
      it opens on any machine you are signed in on. For a run from before detached runs, or one past
      its 30 days, it falls back to the results saved on this machine. It raises
      <RouterLink to="/sf-client/api/errors">ExecutionError</RouterLink> with
      <code>code="run_not_finished"</code> while the run is still going, and
      <code>code="results_not_local"</code> when the engine can no longer rebuild the run (one from
      before detached runs, or past its 30 days) and this machine did not save the results. Catch it
      and read <code>exc.hint</code>, which says what to do next.
    </p>

    <div class="not-prose">
      <NbCell :count="9" :code="report"><NbTextOut :text="reportOut" /></NbCell>
    </div>

    <Note
      >a raw <RouterLink to="/learn/url4">url4</RouterLink> or replay run reopened on another machine
      rebuilds its scores but not its reproduction details. Open it on the machine that ran it for
      those.</Note
    >

    <h2>6 · Cancel a run</h2>

    <p>
      Cancelling applies to the whole run: it stops every candidate still going and refuses the run's
      later starts (<code>run_canceled</code>). A finished run is left alone, and calling
      <code>cancel()</code> more than once does nothing. It takes an explicit id on purpose, so pass
      one only when you mean to stop that run. Once its candidates have stopped, the run's state reads
      <code>"canceled"</code>. It is also how you stop a detached run you no longer need before its
      deadline.
    </p>

    <div class="not-prose">
      <NbCell :count="10" :code="cancel"><NbTextOut :text="cancelOut" /></NbCell>
    </div>

    <h2>7 · When a run cannot be read</h2>

    <p>
      <code>sf.runs.get</code> raises <code>KeyError</code> for an unknown id, or one that belongs to
      someone else. Against an engine that does not serve runs, <code>sf.runs.list</code> and
      <code>sf.runs.get</code> raise <code>ExecutionError</code> with
      <code>code="runs_unavailable"</code>.
    </p>

    <div class="not-prose">
      <NbCell :count="11" :code="unknown" />
    </div>

    <p>In async code, use the non-blocking twins:</p>

    <div class="not-prose">
      <NbCell :count="12" :code="asyncTwins" />
    </div>

    <h2>See also</h2>

    <ul>
      <li>
        <RouterLink to="/sf-client/api/runs">the <code>sf.runs</code> reference</RouterLink> for the
        full API.
      </li>
      <li>
        <RouterLink to="/sf-client/guides/running-an-evaluation">Running an evaluation</RouterLink> for
        the call that creates a run in the first place.
      </li>
      <li>
        <RouterLink to="/sf-client/api/reports">Report</RouterLink> for what
        <code>run.report()</code> gives you back.
      </li>
    </ul>
  </DocLayout>
</template>

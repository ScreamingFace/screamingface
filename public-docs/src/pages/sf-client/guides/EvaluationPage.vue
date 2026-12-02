<script setup lang="ts">
import { RouterLink } from 'vue-router'
import DocLayout from '@/components/layout/DocLayout.vue'
import CodeBlock from '@/components/ui/CodeBlock.vue'
import NbCell from '@/components/nb/NbCell.vue'
import NbTextOut from '@/components/nb/NbTextOut.vue'
import { SF_ENGINE_URL, SF_SCOREBOARD_URL } from '@/lib/engine'
import {
  sfClientNavigation as navigation,
  sfClientVersion as version,
} from '@/navigation/sf-client'

const casesCode = `report = sf.evaluate(haiku, benchmark="medxpert", cases=[3, 17, 42])
report.selected_cases, report.selection_fingerprint`
const casesOut = `((3, 17, 42), 'sha256:31771f390aca49f97d87821e360188b2ff776fa5ff02c5fc63c4a6b943775352')`
const casesRefused = `sf.evaluate(haiku, benchmark="medxpert", cases=[1], limit=1)`
const casesRefusedOut = `TypeError: pass cases= or limit=, not both`
const run = `import screamingface as sf

haiku = sf.Model("openrouter/anthropic/claude-haiku-4.5")
report = sf.evaluate(haiku, benchmark="medxpert", limit=3)
report`
const runOut = `Report(benchmark='medxpert', candidates=['claude-haiku-4.5'], ok=True)`

const score = `c = report.candidates.only
c.name, c.score, report.case_count, report.benchmark`
const scoreOut = `('claude-haiku-4.5', 0.0, 3, BenchmarkInfo(id='medxpert', revision='1e5a3b8a461a52f7', case_count=2450, inverted_grade=False))`

const metrics = `dict(c.metrics)`
const metricsOut = `{'correct': 0, 'scored_cases': 3, 'answered': 3, 'answered_rate': 1.0}`

const many = `opus = sf.Model("openrouter/anthropic/claude-opus-4.8")
gpt = sf.Model("openrouter/openai/gpt-5.5")

sf.evaluate(
    [opus, gpt, sf.Fanout([opus, gpt]) >> sf.Synthesize("openrouter/openai/gpt-5.5")],
    benchmark="medxpert",
    limit=1,
)`

const usage = `report.usage`
const usageOut = `Usage(input_tokens=6218, output_tokens=2813, cache_read_tokens=0,
      cache_creation_tokens=0, reasoning_tokens=0, cost_usd=Decimal('0.020283'))`

const watch = `def observe(event: sf.Event) -> None:
    print(event.kind)

sf.evaluate(haiku, benchmark="medxpert", limit=1, on_event=observe, progress=False)`

const detached = `run = sf.evaluate(haiku, benchmark="medxpert", limit=50, detach=True)
run.id`
const detachedOut = `'run_a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6'`

const saved = `ids = sf.reports.list()          # one SavedReportInfo per saved report
saved = sf.reports.get(ids[0].id)   # the full Report, reopened from disk
sf.reports.delete(ids[0].id)        # remove it from disk`

const noSave = `client = sf.Client(engine_url="${SF_ENGINE_URL}", save_results=False)`

const clients = `# once, at the top: every later sf.evaluate() call uses it
sf.configure(
    engine_url="${SF_ENGINE_URL}",
    scoreboard_url="${SF_SCOREBOARD_URL}",
)

# or hold a client yourself
client = sf.Client(engine_url="${SF_ENGINE_URL}")
report = client.evaluate(haiku, benchmark="medxpert", limit=3)
client.close()`
</script>

<template>
  <DocLayout
    title="Running an evaluation"
    description="Evaluate one or many candidates against a benchmark and get one Report."
    :navigation="navigation"
    :version="version"
  >
    <p>
      <code>sf.evaluate()</code> is the one call that costs money. You give it candidates and a
      benchmark id. It compiles each candidate against that benchmark's protocol, runs them
      concurrently on <RouterLink to="/learn/engine">the engine</RouterLink>, and returns a single
      <code>Report</code>.
    </p>

    <p>
      Everything expensive happens inside this call, and validation runs first and in full. An
      unknown benchmark, an unreachable route, or a malformed candidate all fail before the first
      paid request.
    </p>

    <figure class="not-prose" style="margin: var(--space-8) 0">
      <svg
        viewBox="0 0 680 200"
        role="img"
        aria-label="Candidates and a benchmark go into the engine, which runs every candidate on every case and grades them behind the trust boundary, returning one report."
        style="width: 100%; height: auto; font-family: var(--f-mono); font-size: 12px"
      >
        <defs>
          <marker
            id="ev-arrow"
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
        <g
          style="stroke: var(--text-2); stroke-width: 1.25; fill: none"
          marker-end="url(#ev-arrow)"
        >
          <path d="M164 66 C 206 66, 206 100, 246 100" />
          <path d="M164 140 C 206 140, 206 100, 246 100" />
          <path d="M450 100 H534" />
        </g>
        <g style="fill: var(--surface); stroke: var(--border-strong); stroke-width: 1">
          <rect x="20" y="42" width="144" height="48" />
          <rect x="20" y="116" width="144" height="48" />
          <rect x="538" y="76" width="124" height="48" />
        </g>
        <rect
          x="250"
          y="62"
          width="200"
          height="76"
          style="fill: none; stroke: var(--accent); stroke-width: 1.5"
        />
        <g text-anchor="middle" style="fill: var(--text)">
          <text x="92" y="62">candidates</text>
          <text x="92" y="136">benchmark</text>
          <text x="350" y="96">engine</text>
          <text x="600" y="96">report</text>
        </g>
        <g text-anchor="middle" style="fill: var(--text-2); font-size: 10px">
          <text x="92" y="78">models &amp; fusions</text>
          <text x="92" y="152">cases + rubric</text>
          <text x="350" y="114">run + grade</text>
          <text x="350" y="158">grading stays here</text>
          <text x="600" y="112">score per candidate</text>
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
        One call runs every candidate on the same cases, grades them behind the trust boundary, and
        returns one report.
      </figcaption>
    </figure>

    <h2>What you can do</h2>

    <ul>
      <li>Evaluate one candidate, or run several at once.</li>
      <li>
        Cap the number of cases with <code>limit</code>, or run a fixed list with
        <code>cases</code>.
      </li>
      <li>Skip the request cache for one run with <code>use_cache=False</code>.</li>
      <li>Reopen a saved report from disk.</li>
      <li>Watch the run live, or turn off the progress display.</li>
      <li>Use an explicit Client, sync or with <code>await</code>.</li>
    </ul>

    <p>
      To replay captured answers, call <code>sf.evaluate(pinned_cache="…")</code> or
      <code>sf.evaluate(score_id="…")</code> with no positional candidate and no
      <code>benchmark</code>. The board supplies the recipe and seed. The returned report's single
      result carries a <code>reproduction</code> object with an <code>outcome</code> of
      <code>exact</code> or <code>failed</code>. A partial replay with <code>limit=n</code>
      has no verdict. See the
      <RouterLink to="/sf-client/guides/leaderboards">Leaderboards guide</RouterLink>
      for replay checks, private scores and <code>record_reproduction=False</code>.
    </p>

    <h2>Main APIs</h2>

    <table>
      <thead>
        <tr>
          <th>API</th>
          <th>What it does</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td>
            <code
              >sf.evaluate(candidates, *, benchmark, limit=None, cases=None, on_event=None,
              progress=None, answer_seed=None, capture=None, pinned_cache=None, score_id=None,
              url4=None, record_reproduction=True, use_cache=True, detach=False, deadline=None)</code
            >
          </td>
          <td>
            Runs one or more candidates against a benchmark's protocol concurrently, returning a
            single <code>sf.Report</code>. Validates everything before the first paid request.
            Capture is off by default: with <code>capture=True</code> the run stores a pinned cache,
            so a score can be <RouterLink to="/learn/caching">replayed</RouterLink> later. A replay
            never captures. With <code>use_cache=False</code> every model call is made fresh instead
            of being answered from the request cache. With <code>detach=True</code> it returns a
            <RouterLink to="/sf-client/api/runs">Run</RouterLink> instead, and the engine keeps running
            it after your notebook closes, up to <code>deadline</code> (step 9).
          </td>
        </tr>
        <tr>
          <td>
            <code>sf.Client.evaluate(...)</code> · <code>await sf.AsyncClient.evaluate(...)</code>
          </td>
          <td>
            Same call on an explicit Client you manage yourself, sync or with <code>await</code>.
            Only way to talk to two engines from one process.
          </td>
        </tr>
        <tr>
          <td><code>sf.configure(engine_url=…, scoreboard_url=…)</code></td>
          <td>
            Repoints the shared Client so every later <code>sf.evaluate()</code> call uses that
            engine and its leaderboard. A non-default engine without its
            <code>scoreboard_url</code> raises <code>ValueError</code>.
          </td>
        </tr>
        <tr>
          <td><code>sf.close()</code></td>
          <td>
            Releases the shared Client and forgets the <code>sf.configure(...)</code> settings, so
            call <code>sf.configure(...)</code> again before the next call.
          </td>
        </tr>
      </tbody>
    </table>

    <h2>How to</h2>

    <h3>1 · Evaluate one candidate</h3>

    <p>
      The benchmark id is required. There is no default and no implicit choice.
      <code>limit</code> caps the case count and is your main cost control.
    </p>

    <div class="not-prose">
      <NbCell :count="1" :code="run"><NbTextOut :text="runOut" /></NbCell>
    </div>

    <p>
      The repr is a summary: which benchmark, which candidates, and whether anything failed.
      <code>ok</code> is <code>True</code> only when no candidate and no member had a failure.
    </p>

    <h3>2 · Read the score</h3>

    <p>
      Scores live on candidates rather than on the report, because a report can hold several. With
      one candidate, <code>.only</code> gets you right to it.
    </p>

    <div class="not-prose">
      <NbCell :count="2" :code="score"><NbTextOut :text="scoreOut" /></NbCell>
    </div>

    <p>
      Notice the two case counts: <code>report.case_count</code> is how many cases <em>ran</em>, and
      <code>report.benchmark.case_count</code> is how many the benchmark has. Running 3 of 2,450 is a
      smoke test, and the report keeps both numbers visible so that stays obvious later.
    </p>

    <p>
      <code>score</code> is always higher-is-better, and can be <code>None</code> if a candidate
      failed. Benchmark-specific diagnostics live under <code>metrics</code>:
    </p>

    <div class="not-prose">
      <NbCell :count="3" :code="metrics"><NbTextOut :text="metricsOut" /></NbCell>
    </div>

    <p>
      Read <code>coverage</code> beside the score. It is the fraction of the selected cases the score
      was computed from. Anything below <code>1.0</code> means the engine graded only part of the
      run, so the score describes that part. A candidate can also finish with both a score and
      entries in <code>failures</code>. That is a completed run carrying warnings worth reading, not a
      broken one.
    </p>

    <h3>3 · Evaluate several at once</h3>

    <p>
      Pass a list. Every candidate runs against the same pinned exam in the same call, which is what
      makes the comparison fair. It is also the only way to compare, because a report has no
      "baseline" or "gain" field. Put the solo model and the fusion in one run and read both scores.
    </p>

    <div class="not-prose">
      <NbCell :count="4" :code="many" />
    </div>

    <p>
      Results come back in declared order. MedXpert grading is an exact match, so it is free and this
      run costs only the answers. On DRACO every criterion is graded by five judge passes, so even
      <code>limit=1</code> is a real spend.
    </p>

    <h3>4 · Read what it cost</h3>

    <div class="not-prose">
      <NbCell :count="4" :code="usage"><NbTextOut :text="usageOut" /></NbCell>
    </div>

    <p>
      <code>cost_usd</code> is the cost the provider reported, for example
      <code>Decimal('0.020283')</code>. Any field is <code>None</code> if even one candidate run
      failed to report it, so a partial total is never summed silently.
    </p>

    <p>
      The local gateway starts with the request cache on, so a repeated call can be answered from the
      cache and report <code>cost_usd=Decimal('0')</code>. <code>use_cache=False</code> opts one
      evaluation out: its calls are made fresh, and the report shows them as cache
      <code>bypass</code> with the reason <code>opted_out</code>.
    </p>

    <h3>5 · Watch a run</h3>

    <p>
      <code>on_event</code> receives typed events in sequence as the run executes, and
      <code>progress=False</code> silences the default display. If your callback raises, the Client
      cancels every active run and re-raises your exception.
    </p>

    <div class="not-prose">
      <NbCell :count="7" :code="watch" />
    </div>

    <h3>6 · Point at the engine</h3>

    <p>
      <code>sf.evaluate()</code> never asks where the engine is. Left unconfigured and with no local
      stack running, it falls back to <code>DEFAULT_ENGINE_URL</code>, a hosted engine. That is not
      what you want when the engine you mean is your own, so name it once with
      <code>sf.configure()</code>, together with its scoreboard, and every later call uses it. When
      <code>screamingface up</code> is running and nothing is configured, the shared Client connects
      to that stack instead. <code>sf.close()</code> forgets that setting, so name the engine again
      before the next call.
    </p>

    <p>
      The alternative is to hold your own <code>sf.Client</code>, which is also the only way to
      address two engines from one process. <code>sf.AsyncClient</code> has the same interface with
      <code>await</code>.
    </p>

    <div class="not-prose">
      <NbCell :count="8" :code="clients" />
    </div>

    <h3>7 · Reopen a saved report</h3>

    <p>
      Every completed evaluation is saved to <code>~/.screamingface/results</code> on your machine,
      outside the engine's data directory and shared by every environment you use. A run that ends
      with failures is saved too, so you can still fetch its report. The files hold the prompts and
      outputs from the run.
    </p>

    <div class="not-prose">
      <NbCell :count="9" :code="saved" />
    </div>

    <p>
      <code>sf.reports.get_async(report_id)</code> is the awaitable form. To stop a Client saving
      reports, build it with <code>save_results=False</code>; <code>sf.configure()</code> does not
      take that option.
    </p>

    <p>
      <code>sf.reports</code> reopens results on <em>this</em> machine, while
      <code>sf.runs.get(run_id).report()</code> rebuilds the Report from the engine on any machine. To
      find, follow or cancel the run itself (from any notebook signed in as you, for 30 days), use its
      <code>report.run_id</code> and the
      <RouterLink to="/sf-client/guides/managing-experiments">Managing experiments</RouterLink> guide.
    </p>

    <div class="not-prose">
      <NbCell :count="10" :code="noSave" />
    </div>

    <h3>8 · Run chosen cases</h3>

    <p>
      <code>cases=[3, 17, 42]</code> runs those Cases instead of the first <code>limit</code>, for
      example a development set and a held-out set. A Case id is the position of the Case in the
      benchmark, from 1 to the case count. The list is sorted before it runs, so
      <code>[42, 3, 17]</code> is the same run as <code>[3, 17, 42]</code>.
      <code>report.selected_cases</code> names the Cases scored, in ascending order, and
      <code>report.selection_fingerprint</code> is the <code>sha256:</code> of the sorted ids joined
      by commas, which a paper can cite. Both are <code>None</code> for a full run and for a
      <code>limit</code> run. A list equal to Cases 1 to N is the same run as
      <code>limit=N</code>.
    </p>

    <CodeBlock :code="casesCode" language="python" />
    <CodeBlock :code="casesOut" language="text" />

    <p>The SDK refuses these before it sends anything:</p>

    <table>
      <thead>
        <tr>
          <th>Call</th>
          <th>Raises</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td><code>cases</code> with <code>limit</code></td>
          <td><code>TypeError</code>: <code>pass cases= or limit=, not both</code></td>
        </tr>
        <tr>
          <td>an empty list</td>
          <td><code>ValueError</code>: <code>cases must name at least one Case id</code></td>
        </tr>
        <tr>
          <td>an id below 1, or an id twice</td>
          <td><code>ValueError</code>: <code>Case ids must be distinct and at least 1</code></td>
        </tr>
        <tr>
          <td>an id that is not a whole number (a float, a string or a bool)</td>
          <td>
            <code>TypeError</code>:
            <code>Case ids must be whole numbers, e.g. cases=[3, 17, 42]</code>
          </td>
        </tr>
        <tr>
          <td>more than 1,000 ids</td>
          <td>
            <code>ValueError</code>:
            <code>a run takes at most 1,000 Case ids; this list has 1,001</code>
          </td>
        </tr>
        <tr>
          <td>
            <code>cases</code> on a replay (<code>pinned_cache=</code> or <code>score_id=</code>)
          </td>
          <td>
            <code>TypeError</code>:
            <code>cases= is not supported when replaying; replay the run, or use limit=</code>
          </td>
        </tr>
        <tr>
          <td>an id above the benchmark's case count</td>
          <td>
            <code>PlanningError</code> with the code <code>invalid_benchmark_selection</code>:
            <code>the Benchmark has 2450 Cases; 999999 out of range</code>. It is not retryable.
          </td>
        </tr>
      </tbody>
    </table>

    <CodeBlock :code="casesRefused" language="python" />
    <CodeBlock :code="casesRefusedOut" language="text" />

    <p>
      A run on chosen Cases cannot be submitted to a leaderboard.
      <code>sf.leaderboards.submit</code> raises <code>ValueError</code> with
      <code>a run on selected Cases can't be submitted to the leaderboard; submit a full run</code>.
      The hosted engine serves the selection route, and it refuses an id above the case count with
      the same <code>PlanningError</code> before any model call. The SDK posts the list to the
      Engine's selection route, then refuses before any model call when the Engine does not echo the
      list back. This keeps an older Engine from running and billing every Case. The report JSON
      written by <code>to_json()</code> carries no <code>selected_cases</code> key.
    </p>

    <h3>9 · Run in the background</h3>

    <p>
      <code>detach=True</code> sends the evaluation to the engine and returns a
      <RouterLink to="/sf-client/api/runs">Run</RouterLink> at once, instead of blocking for the
      Report. The engine runs it after your notebook closes, up to a <code>deadline</code> (48 h by
      default, 7 days at most), and <code>sf.runs.get(run_id).wait()</code> gives you the Report from
      this machine or any other. A detached run takes no <code>on_event</code> or
      <code>progress</code>, and a replay cannot be detached. The
      <RouterLink to="/sf-client/guides/managing-experiments">Managing experiments</RouterLink> guide
      covers the whole workflow.
    </p>

    <div class="not-prose">
      <NbCell :count="11" :code="detached"><NbTextOut :text="detachedOut" /></NbCell>
    </div>

    <h2>When it fails</h2>

    <p>
      <code>PlanningError</code> means the run never started: change the candidate, benchmark or
      configuration. <code>ExecutionError</code> means it reached the engine and ended without a valid
      report. <code>EngineUnavailableError</code> means the engine was not reachable at all.
      <code>ReproductionError</code> means a replay could not start. A benchmark the engine does not
      publish also raises <code>PlanningError</code>. A local engine started with
      <code>screamingface up</code> comes with <code>medxpert</code> ready to run, so a run against a
      benchmark it has not prepared raises that error. Each error carries a stable
      <code>code</code> and a <code>hint</code>.
    </p>

    <h2>Links</h2>

    <ul>
      <li>
        <a
          href="https://github.com/ScreamingFace/screamingface/blob/main/packages/screamingface/examples/06_draco.ipynb"
          target="_blank"
          rel="noopener"
          >Companion notebook: <code>06_draco.ipynb</code></a
        >
      </li>
    </ul>
  </DocLayout>
</template>

<script setup lang="ts">
import { RouterLink } from 'vue-router'
import DocLayout from '@/components/layout/DocLayout.vue'
import CodeBlock from '@/components/ui/CodeBlock.vue'
import NbCell from '@/components/nb/NbCell.vue'
import NbTextOut from '@/components/nb/NbTextOut.vue'
import Note from '@/components/ui/Note.vue'
import { SF_ENGINE_URL } from '@/lib/engine'
import {
  sfClientReferenceNavigation as navigation,
  sfClientVersion as version,
} from '@/navigation/sf-client'

const clientSig = `sf.Client(
    *,
    engine_url: str = DEFAULT_ENGINE_URL,
    scoreboard_url: str = DEFAULT_SCOREBOARD_URL,
    http_transport: httpx.BaseTransport | None = None,
    scoreboard_transport: httpx.BaseTransport | None = None,
    run_transport: SyncRunTransport | None = None,
    save_results: bool = True,
)`

const basic = `import screamingface as sf

client = sf.Client(engine_url="${SF_ENGINE_URL}")
client.engine_url, client.closed, client.authenticated`
const basicOut = `('${SF_ENGINE_URL}', False, False)`

const evaluateSig = `Client.evaluate(
    candidates: Recipe | Sequence[Recipe] | str,
    *,
    benchmark: str | None = None,
    limit: int | None = None,
    cases: Sequence[int] | None = None,
    on_event: Callable[[Event], None] | None = None,
    progress: bool | None = None,
    answer_seed: int | None = None,
    capture: bool | None = None,
    use_cache: bool = True,
) -> Report`

const sourceEvaluate = `import screamingface as sf

sf.connect("syfthub", api_key="<your SyftHub token>")

rewrite = sf.Model(
    "anthropic/claude-haiku-4-5",
    prompt="Write one short search query for this request. Reply with the query only.",
)
news = sf.DataSource("syfthub/nasa/news", query=rewrite, limit=5)
esa = sf.DataSource("syfthub/esa/news", query=sf.REQUEST)
answer = sf.Model("openrouter/c", context=[news, esa])

report = sf.evaluate(answer, benchmark="draco", limit=1)`

const replaySig = `Client.evaluate(
    *,
    pinned_cache: str | None = None,
    score_id: UUID | str | None = None,
    url4: str | None = None,
    answer_seed: int | None = None,
    limit: int | None = None,
    record_reproduction: bool = True,
    on_event: Callable[[Event], None] | None = None,
    progress: bool | None = None,
    capture: Literal[False] | None = None,
) -> Report
# Supply pinned_cache or score_id (or both, if they agree).`

const withBlock = `with sf.Client() as client:
    report = client.evaluate(
        sf.Model("openrouter/anthropic/claude-haiku-4.5"),
        benchmark="ifeval",
        limit=1,
    )`

const closed = `client.close()
client.connections.list()`
const closedOut = `RuntimeError: ScreamingFace Client is closed`

const asyncCode = `import asyncio
import screamingface as sf

async def main():
    async with sf.AsyncClient(engine_url="http://127.0.0.1:9108") as client:
        models = await client.models.list()
        return len(models), client.engine_url

asyncio.run(main())   # in a notebook: await main()`
const asyncOut = `(110, 'http://127.0.0.1:9108')`
</script>

<template>
  <DocLayout
    title="Clients"
    description="Client and AsyncClient: how you reach an engine."
    :navigation="navigation"
    :version="version"
  >
    <p>
      A <code>Client</code> is the connection to one engine, and the object that every other page in
      this reference depends on: recipes are passed to it, and benchmarks and reports come back from
      it. This page covers <code>Client</code> itself and <code>AsyncClient</code> for the same
      interface over <code>await</code>. The connection values it returns (<code>Connection</code>,
      the OAuth flows, and <code>ConnectionPanel</code>) are documented under
      <RouterLink to="/sf-client/api/connections">Connections</RouterLink>.
    </p>

    <h2>Client</h2>

    <CodeBlock :code="clientSig" language="python" />

    <p>
      Creating a <code>Client</code> opens no connection and makes no request. The first call that
      needs the engine is the first one that talks to it.
    </p>

    <div class="not-prose">
      <NbCell :count="1" :code="basic"><NbTextOut :text="basicOut" /></NbCell>
    </div>

    <Note>
      <code>DEFAULT_ENGINE_URL</code> is the hosted engine,
      <code>https://fusion.screamingface.ai</code>, so a <code>Client()</code> with no arguments
      talks to one we operate. To use a local engine, pass its address and its scoreboard
      explicitly, or set <code>SCREAMINGFACE_ENGINE_URL</code> together with
      <code>SCREAMINGFACE_SCOREBOARD_URL</code> and use the module-level functions.
      <code>DEFAULT_SCOREBOARD_URL</code> is the public ScreamingFace Leaderboard,
      <code>https://leaderboard.screamingface.ai</code>. Both constants live in
      <code>screamingface.client</code>.
    </Note>

    <h3>Constructor arguments</h3>

    <table>
      <thead>
        <tr>
          <th>Name</th>
          <th>Meaning</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td><code>engine_url</code> · <code>scoreboard_url</code></td>
          <td>The engine and the leaderboard this Client talks to.</td>
        </tr>
        <tr>
          <td>
            <code>http_transport</code> · <code>scoreboard_transport</code> ·
            <code>run_transport</code>
          </td>
          <td>
            Transports for the engine, the leaderboard and the run stream. They are the seam for
            tests and proxies, and constructor-only.
          </td>
        </tr>
        <tr>
          <td><code>save_results</code></td>
          <td>
            <code>True</code> by default: every completed report is saved to
            <code>~/.screamingface/results</code>, and
            <RouterLink to="/sf-client/api/reports">sf.reports</RouterLink> reopens it. Pass
            <code>False</code> to keep reports in memory only.
          </td>
        </tr>
      </tbody>
    </table>

    <h3>Properties</h3>

    <table>
      <thead>
        <tr>
          <th>Name</th>
          <th>Type</th>
          <th>Meaning</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td><code>engine_url</code></td>
          <td><code>str</code></td>
          <td>The engine origin this Client was built for. Fixed for the Client's life.</td>
        </tr>
        <tr>
          <td><code>closed</code></td>
          <td><code>bool</code></td>
          <td>Whether <code>close()</code> has run.</td>
        </tr>
        <tr>
          <td><code>authenticated</code></td>
          <td><code>bool</code></td>
          <td>Whether this process currently holds hosted caller credentials.</td>
        </tr>
        <tr>
          <td><code>authenticating</code></td>
          <td><code>bool</code></td>
          <td>Whether a login is in flight.</td>
        </tr>
        <tr>
          <td><code>scoreboard_url</code></td>
          <td><code>str</code></td>
          <td>
            Where <RouterLink to="/sf-client/guides/leaderboards">leaderboard</RouterLink>
            submissions go. Separate from the engine, and separately configurable.
          </td>
        </tr>
        <tr>
          <td><code>models</code></td>
          <td>catalogue</td>
          <td>
            <code>models.list()</code> returns the
            <RouterLink to="/sf-client/api/models">ModelInfo</RouterLink> routes this engine can
            reach.
          </td>
        </tr>
        <tr>
          <td><code>benchmarks</code></td>
          <td>catalogue</td>
          <td>
            <code>benchmarks.list()</code> and <code>benchmarks.get(id)</code> return
            <RouterLink to="/sf-client/api/benchmarks">Benchmark</RouterLink> identity cards.
          </td>
        </tr>
        <tr>
          <td><code>connections</code></td>
          <td>catalogue</td>
          <td><code>connections.list()</code> and <code>connections.get(provider)</code>.</td>
        </tr>
      </tbody>
    </table>

    <h3>evaluate()</h3>

    <CodeBlock :code="evaluateSig" language="python" />

    <p>
      <code>evaluate()</code> runs one or more candidates against a benchmark and returns a
      <RouterLink to="/sf-client/api/reports">Report</RouterLink>. This is the call that costs
      money.
    </p>

    <table>
      <thead>
        <tr>
          <th>Name</th>
          <th>Type</th>
          <th>Meaning</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td><code>candidates</code></td>
          <td><code>Recipe</code> or sequence</td>
          <td>
            One <RouterLink to="/sf-client/api/recipes">recipe</RouterLink> or several. Several
            candidates run independently and share one report.
          </td>
        </tr>
        <tr>
          <td><code>benchmark</code></td>
          <td><code>str</code></td>
          <td>
            The benchmark id: <code>medxpert</code> on a local engine, or any id from
            <code>sf.benchmarks.list()</code> on the hosted engine, such as <code>ifeval</code>. A
            protocol variant is its own id and pins a different revision, so it changes what the
            result is comparable to. Required for recipe candidates; omit it when evaluating a
            complete url4 string or replaying a pinned cache.
          </td>
        </tr>
        <tr>
          <td><code>limit</code></td>
          <td><code>int&nbsp;|&nbsp;None</code></td>
          <td>
            Run only this many cases. <code>None</code> runs the whole benchmark. Use a small limit
            while you are still iterating.
          </td>
        </tr>
        <tr>
          <td><code>cases</code></td>
          <td><code>Sequence[int]&nbsp;|&nbsp;None</code></td>
          <td>
            Run a fixed list of Case ids instead of the first <code>limit</code>. A Case id is the
            position of the Case in the benchmark, from 1 to the case count. Pass
            <code>cases</code> or <code>limit</code>, not both. The list must hold 1 to 1,000
            distinct whole numbers, and a replay takes no <code>cases</code>. See
            <RouterLink to="/sf-client/guides/running-an-evaluation"
              >Running an evaluation</RouterLink
            >.
          </td>
        </tr>
        <tr>
          <td><code>on_event</code></td>
          <td>callable</td>
          <td>Called with each lifecycle event as the run proceeds.</td>
        </tr>
        <tr>
          <td><code>progress</code></td>
          <td><code>bool&nbsp;|&nbsp;None</code></td>
          <td>Force the progress display on or off instead of letting it decide.</td>
        </tr>
        <tr>
          <td><code>answer_seed</code></td>
          <td><code>int&nbsp;|&nbsp;None</code></td>
          <td>
            An integer that the engine sends to each model call as its <code>seed</code>, unless the
            call sets one. <code>None</code> (the default) runs unseeded. Not a <code>bool</code>.
            The result keeps it.
          </td>
        </tr>
        <tr>
          <td><code>use_cache</code></td>
          <td><code>bool</code></td>
          <td>
            <code>True</code> by default: a model call may be answered from the request cache.
            <code>False</code> makes every call of this evaluation fresh; the report marks them
            cache <code>bypass</code> with the reason <code>opted_out</code>. Anything other than a
            <code>bool</code> raises <code>TypeError</code>. A replay ignores it. See
            <RouterLink to="/learn/caching">Caching</RouterLink>.
          </td>
        </tr>
        <tr>
          <td><code>capture</code></td>
          <td><code>bool&nbsp;|&nbsp;None</code></td>
          <td>
            Defaults to <code>None</code>, which means off. <code>True</code> turns capture on for a
            fresh evaluation. A replay never captures, and <code>capture=True</code> with a replay
            raises <code>TypeError</code>. When capture is on, the engine makes a pinned cache of
            each run, so the score can be replayed later. Best effort. Read
            <code>capture_status</code> on each
            <RouterLink to="/sf-client/api/candidate-result">CandidateResult</RouterLink>. See
            <RouterLink to="/learn/caching">Reproducing a submission</RouterLink>.
          </td>
        </tr>
      </tbody>
    </table>

    <p>
      A recipe that reads a <code>sf.DataSource</code> needs your SyftHub token. Give it to the client
      with <code>client.connect("syfthub", api_key=...)</code> before the call, or with
      <code>sf.connect</code> for the default client, as in the example below.
      The token lasts for the session. The client keeps it in memory. A new client has no token.
      No call takes the token as a keyword. With no connection, the call raises
      <code>ValueError</code> before the run starts. The SDK
      sends the token only in the request header <code>URL4-Auth-Token</code> of <code>POST /runs</code> of a
      run in which a recipe has a source. See
      <RouterLink to="/sf-client/api/recipes">SyftHub sources</RouterLink>.
    </p>

    <p>A run of a recipe that reads a SyftHub source:</p>

    <CodeBlock :code="sourceEvaluate" language="python" />

    <h3>Replay a captured run with evaluate()</h3>

    <CodeBlock :code="replaySig" language="python" />

    <p>
      Call <code>client.evaluate(pinned_cache="…")</code> for a public capture or
      <code>client.evaluate(score_id="…")</code> for a public score or a private score you
      submitted. Pass the score's id, not the <code>LeaderboardScore</code> object. A pinned cache
      id must be a canonical lowercase UUID string. A replay takes no positional candidate or
      <code>benchmark</code>. It returns a <code>Report</code>; the single
      <code>CandidateResult.reproduction</code> holds a <code>Reproduction</code> object or
      <code>None</code>, and the verdict string is <code>.outcome</code>. The
      <RouterLink to="/sf-client/api/leaderboards">Leaderboards reference</RouterLink> lists the
      outcomes and reasons.
    </p>

    <p>
      The board supplies the original recipe and seed. A passed <code>url4</code> must match the
      published parsed recipe, and a passed <code>answer_seed</code> must equal the stored one.
      <code>None</code> uses the stored seed; <code>0</code> is a seed. A seedless capture replays
      without one. A capture with no public score needs the original <code>url4</code>
      and seed if it had one, and is not judged or recorded.
    </p>
    <p>
      <code>limit=n</code> replays the first n cases of a published run, with no verdict or record.
      It must be a positive integer smaller than the published case count. The Client refuses it
      with <code>PlanningError</code> (<code>partial_replay_unavailable</code>) if the Engine cannot
      rebuild the published recipe and a compatible subset. Omit <code>limit</code>
      for a full replay.
    </p>
    <p>
      Only an exact full replay records a reproduction, unless
      <code>record_reproduction=False</code>. A public score needs leaderboard authentication only
      for recording; a private score may need it before replay. Engine authentication is separate.
      Replay never captures, and explicit <code>capture=True</code> is an error.
    </p>
    <p>
      A partial or unknown published capture raises
      <RouterLink to="/sf-client/api/errors"><code>ReproductionError</code></RouterLink>
      with code <code>not_reproducible</code>; an Engine that does not acknowledge replay raises it
      with <code>replay_unsupported</code>. Its <code>.reproduction</code> carries the verdict. Bad
      argument types or conflicting values raise <code>TypeError</code> or <code>ValueError</code>;
      a failed score read raises <code>LeaderboardError</code>.
    </p>

    <h3>connect() and disconnect()</h3>

    <p>
      <code>connect(provider, api_key=...)</code> stores a provider credential on the engine and
      returns the resulting <code>Connection</code>. <code>connect()</code> with no arguments
      returns a <code>ConnectionPanel</code> instead. <code>disconnect(provider)</code> removes the
      credential and is safe to call repeatedly on a local engine. A hosted engine raises
      <code>ProviderConnectionError</code>. <code>connect(provider, method="oauth")</code> returns
      an <code>OAuthFlow</code> for providers that offer OAuth.
    </p>

    <p>
      Passing a key requires a secure origin: an <code>https</code> engine, or a local one over
      <code>http</code>. Supplying <code>api_key</code> without a provider raises
      <code>TypeError</code>; a provider without <code>api_key</code> raises
      <code>ValueError</code>. A provider the engine does not advertise raises
      <code>ProviderConnectionError</code>.
    </p>

    <h3>Lifecycle</h3>

    <p>
      <code>close()</code> releases the Client's transports and is idempotent. Using a closed Client
      raises:
    </p>

    <div class="not-prose">
      <NbCell :count="2" :code="closed"><NbTextOut :text="closedOut" /></NbCell>
    </div>

    <p>
      A <code>with</code> block closes it automatically, which is the form to prefer in a script:
    </p>

    <CodeBlock :code="withBlock" language="python" />

    <p>
      <code>login(timeout=300.0)</code> and <code>logout()</code> apply to hosted engines that sit
      behind browser-based access. A local engine needs neither.
    </p>

    <h2>AsyncClient</h2>

    <p>
      An <code>AsyncClient</code> offers the same interface over <code>await</code> and returns the
      same value types. It suits evaluations that run alongside other asynchronous work.
    </p>

    <div class="not-prose">
      <NbCell :count="3" :code="asyncCode"><NbTextOut :text="asyncOut" /></NbCell>
    </div>

    <p>Three differences are worth knowing:</p>

    <table>
      <thead>
        <tr>
          <th>Client</th>
          <th>AsyncClient</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td><code>close()</code></td>
          <td><code>await aclose()</code></td>
        </tr>
        <tr>
          <td><code>with</code></td>
          <td><code>async with</code></td>
        </tr>
        <tr>
          <td><code>connect()</code> may open a panel</td>
          <td><code>connect(provider, ...)</code> always requires a provider</td>
        </tr>
      </tbody>
    </table>

    <p>
      <code>evaluate()</code>, <code>connect()</code>, <code>disconnect()</code>,
      <code>login()</code> and <code>logout()</code> are all awaited. The properties
      (<code>engine_url</code>, <code>closed</code>, <code>authenticated</code>) are not.
    </p>
  </DocLayout>
</template>

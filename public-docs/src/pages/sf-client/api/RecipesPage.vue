<script setup lang="ts">
import { RouterLink } from 'vue-router'
import DocLayout from '@/components/layout/DocLayout.vue'
import CodeBlock from '@/components/ui/CodeBlock.vue'
import NbCell from '@/components/nb/NbCell.vue'
import NbTextOut from '@/components/nb/NbTextOut.vue'
import Note from '@/components/ui/Note.vue'
import {
  sfClientReferenceNavigation as navigation,
  sfClientVersion as version,
} from '@/navigation/sf-client'

const equality = `a = sf.Model("openrouter/deepseek/deepseek-v4-pro")
b = sf.Model("openrouter/deepseek/deepseek-v4-pro")

a == b`
const equalityOut = `True`

const correctiveSig = `sf.CorrectiveLoop(
    members: Sequence[str | Recipe],
    *,
    judge: str | Recipe,
    max_rounds: int = 3,
    name: str | None = None,
)`

const selfCorrectiveSig = `sf.SelfCorrective(
    model: str | Recipe,
    *,
    max_rounds: int = 3,
    name: str | None = None,
)`

const correctiveExample = `loop = sf.CorrectiveLoop(
    ["openrouter/deepseek/deepseek-v4-pro", "openrouter/qwen/qwen3.8-2.4t-a95b", "openrouter/z-ai/glm-5.2"],
    judge="openrouter/moonshotai/kimi-k3",
    max_rounds=3,
)
report = sf.evaluate(loop, benchmark="ifeval", limit=1)`
const syftHubSig = `sf.DataSource(
    source: str,
    *,
    query: str | sf.REQUEST | sf.Model,
    limit: int = 5,
    name: str | None = None,
    optional: bool = False,
)`

const sourceContext = `import screamingface as sf

sf.connect("syfthub", api_key="<your SyftHub token>")

rewrite = sf.Model(
    "anthropic/claude-haiku-4-5",
    prompt="Write one short search query for this request. Reply with the query only.",
)
news = sf.DataSource("syfthub/nasa/news", query=rewrite, limit=5)
esa = sf.DataSource("syfthub/esa/news", query=sf.REQUEST)
answer = sf.Model("openrouter/c", context=[news, esa])

report = sf.evaluate(answer, benchmark="draco", limit=1)`

const sourceForms = `import screamingface as sf

strong = "openrouter/anthropic/claude-opus-4.8"
fast = "openrouter/openai/gpt-5.5"
nasa = sf.DataSource("syfthub/nasa/news", query=sf.REQUEST)

# A block member: the writer gets the documents and the answer of the model member.
answer_with_sources = sf.Fanout([nasa, fast]) >> sf.Synthesize(
    strong, prompt="Answer the request. Use the documents and the answer of the model."
)
# sf.Concat joins the documents of two sources. The writer gets only the joined text.
two_sources = (
    sf.Fanout([nasa, sf.DataSource("syfthub/esa/news", query=sf.REQUEST)], name="two-sources")
    >> sf.Concat()
    >> sf.Synthesize(strong, prompt="List the facts in these documents.")
)
# A pipeline stage: the next model gets only the documents. It does not get the request.
search_then_answer = sf.DataSource("syfthub/nasa/news", query=sf.REQUEST, limit=10) >> sf.Model(
    strong, prompt="List the facts in these documents."
)
# Two members read one source value: the Engine makes one Hub call for the two.
two_readers = sf.Fanout(
    [sf.Model(fast, context=[nasa]), sf.Model(strong, context=[nasa])]
) >> sf.Synthesize(strong)`

const sourceFetch = `documents = sf.DataSource("syfthub/nasa/news", query="Mars rover").fetch()
print(documents)`
</script>

<template>
  <DocLayout
    title="Recipes"
    description="The abstract Recipe base every candidate shares, where each concrete type is documented, and the corrective loops that draft under a benchmark's check."
    :navigation="navigation"
    :version="version"
  >
    <p>
      A recipe tells ScreamingFace how to produce one answer. That answer is what a benchmark
      grades. This page documents <code>Recipe</code>, the abstract base every candidate shares.
      The three concrete types are each documented elsewhere: a single model route in
      <RouterLink to="/sf-client/api/models">Models</RouterLink>, several members combined by a
      synthesizer (<code>sf.Fanout(...) &gt;&gt; sf.Synthesize(...)</code>) in the
      <RouterLink to="/sf-client/guides/fusions">Fusions guide</RouterLink>, and stages chained in
      series in the <RouterLink to="/sf-client/guides/pipelines">Pipelines guide</RouterLink>.
    </p>

    <p>
      Every constructible recipe is frozen and holds no client. Building one makes no network
      requests, so you can compose recipes before you connect to anything. Recipes nest: a fusion
      or a <code>Pipeline</code> can contain a <code>Model</code>, another fusion, or another
      <code>Pipeline</code>, in any combination.
    </p>

    <Note>
      Recipes compare by value. Two recipes built with identical arguments are equal, and
      <RouterLink to="/learn/engine">the engine</RouterLink> treats them as one candidate. To get an
      independent sample, give a <code>Model</code> an explicit <code>name</code>. Recipes are
      unhashable, so you can't use them as dict keys or put them in sets.
    </Note>

    <div class="not-prose">
      <NbCell :count="1" :code="equality"><NbTextOut :text="equalityOut" /></NbCell>
    </div>

    <h2>Recipe</h2>

    <p>
      <code>Recipe</code> is the abstract base the concrete types inherit from. You can't
      instantiate it directly. It exists for type annotations, and so that a <code>Fanout</code> or
      a <code>Pipeline</code> can hold a mixed list of members.
    </p>

    <p>
      Every recipe has one public attribute: <code>name</code> (a <code>str</code>).
      <code>a &gt;&gt; b</code> joins two recipes and returns a
      <RouterLink to="/sf-client/guides/pipelines">Pipeline</RouterLink>. A corrective loop is a
      whole candidate, so it cannot be used as a stage.
    </p>

    <p>Calling <code>sf.Recipe()</code> directly raises:</p>

    <CodeBlock
      code="TypeError: Can't instantiate abstract class Recipe without an implementation for abstract method '_recipe_marker'"
      language="text"
    />

    <h2>Where each type is documented</h2>

    <ul>
      <li>
        <strong><RouterLink to="/sf-client/api/models">Model</RouterLink></strong
        >: a single model route. Its constructor, parameters, attributes, and errors live on the
        Models page.
      </li>
      <li>
        <strong><RouterLink to="/sf-client/guides/fusions">Fusion</RouterLink></strong
        >: members combined by a synthesizer, built with <code>sf.Fanout</code> and
        <code>sf.Synthesize</code>. The Fusions guide holds its full reference.
      </li>
      <li>
        <strong><RouterLink to="/sf-client/guides/pipelines">Pipeline</RouterLink></strong
        >: stages chained in series. The Pipelines guide holds its full reference.
      </li>
      <li>
        <strong>SyftHub source</strong>: a step that gets documents from one SyftHub source. See
        SyftHub sources below.
      </li>
    </ul>

    <h2>SyftHub sources</h2>

    <p>
      A data source gives documents to a recipe. This version has one provider of data sources,
      SyftHub. <code>sf.DataSource(source, *, query, limit=5, name=None, optional=False)</code> is a
      recipe step that gets documents from one source. The step makes no model call. A model reads
      the documents and writes the answer. The value holds no token and no Hub address.
    </p>

    <CodeBlock :code="syftHubSig" language="python" />

    <table>
      <thead>
        <tr>
          <th>Attribute</th>
          <th>Type</th>
          <th>Meaning</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td><code>source</code></td>
          <td><code>str</code></td>
          <td>
            The source id: the provider, then the id of the provider. The id of a SyftHub source is
            <code>syfthub/owner/slug</code>. Each part of <code>owner/slug</code> has only letters,
            digits, <code>.</code>, <code>_</code> and <code>-</code>. A part cannot be
            <code>.</code> or <code>..</code>. An id with an unknown provider raises
            <code>ValueError</code>.
          </td>
        </tr>
        <tr>
          <td><code>query</code></td>
          <td><code>str&nbsp;|&nbsp;sf.REQUEST&nbsp;|&nbsp;sf.Model</code></td>
          <td>
            The query. It has no default. It is text, <code>sf.REQUEST</code> or a query model (a
            <code>sf.Model</code>). See below.
          </td>
        </tr>
        <tr>
          <td><code>limit</code></td>
          <td><code>int</code></td>
          <td>The maximum number of documents, from 1 to 20. Defaults to <code>5</code>.</td>
        </tr>
        <tr>
          <td><code>name</code></td>
          <td><code>str</code></td>
          <td>The name of the step in the results. The default is the last part of the id.</td>
        </tr>
        <tr>
          <td><code>optional</code></td>
          <td><code>bool</code></td>
          <td>
            <code>True</code> is for a <code>sf.Fanout</code> member, as for a model. Defaults to
            <code>False</code>.
          </td>
        </tr>
      </tbody>
    </table>

    <p>
      The main way to give documents to a model is <code>context=</code> of <code>sf.Model</code>.
      The model gets its input and the documents together, and it keeps its own prompt:
    </p>

    <CodeBlock :code="sourceContext" language="python" />

    <p>In this example:</p>

    <ul>
      <li>
        <code>sf.connect("syfthub", api_key=...)</code> gives your SyftHub token to the client. The
        calls that read a source use this connection. No call takes the token as a keyword.
      </li>
      <li><code>rewrite</code> is a query model. It reads the request and writes the query of <code>news</code>.</li>
      <li><code>esa</code> uses the request of the run as its query.</li>
      <li><code>answer</code> gets the request, the documents of <code>news</code> and the documents of <code>esa</code>.</li>
    </ul>

    <h3>The query</h3>

    <p>The query is one of three values:</p>

    <ul>
      <li>
        Text: the text to search for. A text query must not be blank. A text query stays text: a
        <code>$</code> in it is not a URL4 reference. A text value is always the query text, never a
        model route.
      </li>
      <li>
        <code>sf.REQUEST</code>: the request of the run, in each place of a recipe. In a benchmark,
        it is the Case input. In a chat call, it is the conversation. After a
        <code>sf.Pipeline</code> stage, it is also the request. It is not the output of that stage.
        In a chat recipe, it is the conversation, so the query is the last user message. See
        <RouterLink to="/sf-client/api/chat">Chat</RouterLink>.
      </li>
      <li>
        A <code>sf.Model</code>: a query model. The query model writes the query. It gets the input
        of the step of the source: at the start of a recipe, the request; after a
        <code>sf.Pipeline</code> stage, the output of that stage; as a <code>sf.Fanout</code>
        member, the input of the block; in <code>context=</code>, the input of that model. A query
        model with no prompt gets this prompt: "Write one short search query for the request. Reply
        with the query only." A query model cannot have <code>context=</code> or
        <code>optional=True</code>. A query model is one more model call each time that the recipe
        runs, with its cost.
      </li>
    </ul>

    <h3>Where a source can be</h3>

    <p>
      A source can also be a <code>sf.Fanout</code> member or a <code>sf.Pipeline</code> stage. Run
      these recipes as <code>answer</code> above: call <code>sf.connect</code> first, then
      <code>sf.evaluate</code>.
    </p>

    <CodeBlock :code="sourceForms" language="python" />

    <p>A source can be in these places:</p>

    <ul>
      <li>
        <code>context=[...]</code> of <code>sf.Model</code>: a list of one or more sources. A model
        with <code>context=</code> can be the full recipe, a <code>sf.Pipeline</code> stage or a
        <code>sf.Fanout</code> member. A block with such a member can close with each step. A source
        in <code>context=</code> cannot have <code>optional=True</code>.
      </li>
      <li>
        A member of <code>sf.Fanout</code>. The block closes with <code>sf.Synthesize</code>, or with
        <code>sf.Concat</code> and then <code>sf.Synthesize</code>. The writer gets the documents in
        the place of that member. <code>sf.Fusion([nasa, fast], synthesizer=strong)</code> is the
        short form of the same block.
      </li>
      <li>
        A stage of a <code>sf.Pipeline</code> that has more than one stage. A model stage after a
        source stage gets only the documents. It does not get the request. To give a model the
        request and the documents, use <code>context=</code>. A source after another stage must have
        a query model: the query model reads the output of the stage before the source.
      </li>
      <li><code>sf.WithBudget</code> can wrap a recipe with a source.</li>
    </ul>

    <p>The SDK refuses these recipes with an error before the run starts:</p>

    <ul>
      <li>
        A source alone as a Candidate, and a recipe that ends with a source. A source gives
        documents, not an answer.
      </li>
      <li>
        A source after another stage of a <code>sf.Pipeline</code> when its query is text or
        <code>sf.REQUEST</code>. Nothing reads the output of the stage before the source. Put the
        source in <code>context=</code> of the next model, or give the source a query model.
      </li>
      <li>
        A source, or a model with <code>context=</code>, as a writer, a judge or a selector, and
        inside a <code>sf.Gate</code>, a <code>sf.Cascade</code>, a <code>sf.Router</code> or a
        corrective loop.
      </li>
      <li>
        A block with a source member that closes with a step that is not <code>sf.Concat</code> or
        <code>sf.Synthesize</code>, for example <code>sf.Vote</code>, <code>sf.Rank</code> or
        <code>sf.Judge</code>. These steps compare or score model answers.
      </li>
      <li>
        <code>signals=</code> on a <code>sf.Fanout</code> with a source member. A source has no log
        probabilities and no cost.
      </li>
      <li>
        The same source value two times as a direct member of one <code>sf.Fanout</code>.
      </li>
      <li>
        A source member in <code>sf.Fanout(prompt=...)</code>. That block takes model members only.
      </li>
    </ul>

    <p>
      Equal source values make one Hub call each time that the recipe runs (for each Case of a
      benchmark), in each place of the recipe. In <code>two_readers</code> above, the two members
      read the documents of one call. Two values are not equal when
      the source id, the query, the limit, the name or <code>optional</code> is different, or when
      only one of them gives <code>name</code>. Two equal values with a query model make one Hub call
      when they get the same input. Two sources with equal query models that get the same input
      share one call of the query model.
    </p>

    <p>
      This rule has one exception. In a <code>sf.Fanout</code> with a number as <code>quorum</code>,
      with an optional member or with a <code>sf.Gate</code> member, each member makes its own Hub
      calls. Thus the same source value in two members of such a block makes two Hub calls.
    </p>

    <h3>The token</h3>

    <ul>
      <li>
        <code>sf.connect("syfthub", api_key=...)</code> gives your SyftHub token to the default
        client. On a client, call <code>client.connect("syfthub", api_key=...)</code> (of
        <code>sf.Client</code>) or <code>await client.connect("syfthub", api_key=...)</code> (of
        <code>sf.AsyncClient</code>). A blank token raises <code>ValueError</code>.
        <code>sf.disconnect("syfthub")</code> removes the token.
      </li>
      <li>
        The client sends no request at connect time, and it does not check the token then. A wrong
        token shows at the first run (<code>syfthub_credential_refused</code>) or at
        <code>fetch()</code>.
      </li>
      <li>
        The token lasts for the session. The client keeps it in memory. A new session, a new client
        object and the client of <code>sf.configure</code> have no token: connect again.
        <code>sf.close()</code> also removes the token of the default client. A model key is
        different: the AI gateway keeps a model key.
      </li>
      <li>
        The Hub host is <code>syfthub.openmined.org</code>. The environment variable
        <code>SCREAMINGFACE_SYFTHUB_HOST</code> sets a different Hub host. The client reads it at
        connect time. When the Engine uses a different Hub, set this variable before
        <code>sf.connect</code>. Else the run fails with <code>syfthub_credential_missing</code>.
      </li>
      <li>
        No call takes the token as a keyword. <code>sf.evaluate</code>, <code>client.evaluate</code>,
        <code>recipe.chat</code>, <code>client.chat</code>, <code>sf.chat</code> and
        <code>fetch()</code> use the connection.
      </li>
      <li>
        For a run, the SDK sends the token only in the request header
        <code>URL4-Auth-Token</code> of <code>POST /runs</code>, with each try of that request. It
        sends the header only on a run in which a recipe has a source. The later reads of the run
        send no token. The token is not in the recipe text, in a request body, in a log line or in a
        file that the SDK saves.
      </li>
      <li>
        A detached run (<code>detach=True</code>) also works: the Engine keeps the token for the run.
        Thus the token must stay valid until the run ends.
      </li>
    </ul>

    <p>These calls raise an error before the run starts:</p>

    <ul>
      <li>
        A recipe with a source and no SyftHub connection raises <code>ValueError</code>. The text
        names <code>sf.connect("syfthub", api_key=...)</code>. <code>sf.evaluate</code> reads the benchmark
        document first, and then refuses. It starts no run and calls no model.
        <code>recipe.chat</code> refuses before a request.
      </li>
      <li>
        <code>capture=True</code> with a source raises <code>ValueError</code>. The Engine keeps no
        frozen copy of a source call.
      </li>
      <li>
        A replay (<code>pinned_cache=</code> or <code>score_id=</code>) sends no token. A replay of a
        run whose recipe has a source raises <code>ValueError</code>.
      </li>
    </ul>

    <p>
      A recipe with a source needs an Engine that advertises the capability
      <code>syfthub-source-v1</code>. When the Engine does not advertise it, these calls raise
      <code>EngineCapabilityError</code> before the run:
    </p>

    <ul>
      <li><code>sf.evaluate</code> and <code>client.evaluate</code>.</li>
      <li><code>recipe.chat</code>.</li>
      <li><code>fetch()</code>.</li>
      <li><code>client.chat</code> or <code>sf.chat</code> with a recipe object.</li>
    </ul>

    <p>
      The operator of the Engine advertises the id with the Engine setting
      <code>URL4_CLOUD_ADVERTISED_CAPABILITIES</code>, a JSON array such as
      <code>["syfthub-source-v1"]</code>, together with the SyftHub Space setting
      <code>URL4_CLOUD_SYFTHUB_SPACE_URL</code>. A chat call with URL4 text does not ask for the
      capability.
    </p>

    <p>
      When the run has no token for the Hub host of the Engine (for example, the token is for a
      different host), or the Hub refuses the token, the Engine stops the run at the first Case that
      fails this way. The error has the code of the route: <code>syfthub_credential_missing</code> or
      <code>syfthub_credential_refused</code>. A model call that reads the documents, directly or
      through an earlier step, does not use the request cache. The judge call that grades such an
      answer also does not use the request cache. In a benchmark run, a query model that reads only
      the request keeps the request cache. In a chat call, each model call has the request cache
      off.
    </p>

    <p>The results:</p>

    <ul>
      <li>
        In <code>CandidateResult.operations</code>, a source has the kind <code>source</code>, no
        models and no usage. The route records no cost. The model list of the Candidate has only the
        model routes.
      </li>
      <li>
        The Case view does not show the text of the documents. The answers that the models made from
        the documents are in the results of the run.
      </li>
      <li>
        You can submit the run to the leaderboard. The entry has the Candidate URL4 text, which shows
        the source id and the query. The entry has no token, no documents and no frozen copy.
      </li>
      <li>
        The compiled text of <code>answer</code> has the source call
        <code>source_1:0.0:/syfthub?limit=5&amp;q=(nasa/news)!'$model_1'</code>. <code>$model_1</code>
        is the answer of the query model <code>rewrite</code>. This is the canonical URL4 spelling of
        <code>/syfthub(nasa/news)!'$model_1';limit=5</code>. The two texts are the same call.
      </li>
    </ul>

    <h3>Check a source: fetch()</h3>

    <Note>
      <code>fetch()</code> is for tests only. Use it to check a source id, a query and a token before
      a paid run. It is not a way to use a source alone.
    </Note>

    <CodeBlock :code="sourceFetch" language="python" />

    <p>
      <code>fetch()</code> uses the default client and its SyftHub connection. It reads the capabilities of the Engine, gets a run token, and then
      sends one search request. It calls no model. It does not send the search request again. It gives
      the documents as text. <code>fetch()</code> takes a text query only. A source with
      <code>query=sf.REQUEST</code> or with a query model raises <code>ValueError</code>, because this
      call has no request. When the route refuses the call, <code>fetch()</code> raises
      <code>ExecutionError</code> with the code of the route.
    </p>

    <h2>Corrective loops</h2>

    <p>
      Two more recipes, documented here, draft under the benchmark's own check and retry until a
      draft passes. Members draft in parallel, the benchmark marks each draft, and the first passing
      draft is submitted word for word. When a round produces no passing draft, the loop makes one
      judge coaching call and retries, up to <code>max_rounds</code> (a cost cap, not a target). The
      whole loop compiles into one candidate expression on the client, so it runs on any benchmark
      that advertises a check.
    </p>

    <p>
      The two corrective recipes form the bottom row of a small grid. The same models run with or
      without a correction loop.
    </p>

    <table>
      <thead>
        <tr>
          <th></th>
          <th>Solo</th>
          <th>Panel</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td><strong>No loop</strong></td>
          <td><code>Model</code></td>
          <td><code>Fanout &gt;&gt; Synthesize</code></td>
        </tr>
        <tr>
          <td><strong>Corrective</strong></td>
          <td><code>SelfCorrective</code></td>
          <td><code>CorrectiveLoop</code></td>
        </tr>
      </tbody>
    </table>

    <Note>
      <code>medxpert</code>, the benchmark served by a local engine started with
      <code>screamingface up</code>, does not support mid-run checking. A corrective candidate on it
      raises <code>PlanningError</code>. Run corrective candidates on a hosted benchmark that
      advertises a check, such as <code>ifeval</code>.
    </Note>

    <Note>
      What a correction round costs depends on how the benchmark checks drafts. A deterministic
      verifier such as <code>ifeval</code> checks every draft without a model call, so only the
      correction rounds add model calls. A rubric-graded benchmark such as
      <code>healthbench-worst30</code> or <code>draco</code> makes a judge call per draft on every
      round, including a first-round pass, and <code>max_rounds</code> caps that.
    </Note>

    <figure class="not-prose" style="margin: var(--space-8) 0">
      <svg
        viewBox="0 0 720 170"
        role="img"
        aria-label="Members draft in parallel; the benchmark check marks each draft; the first passing draft is submitted verbatim. A round where nothing passes returns to the members through a judge coaching call, retried up to max_rounds."
        style="width: 100%; height: auto; font-family: var(--f-mono)"
      >
        <defs>
          <marker
            id="cl-arrow"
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

        <rect
          x="24"
          y="34"
          width="150"
          height="54"
          style="fill: var(--surface); stroke: var(--border-strong); stroke-width: 1"
        />
        <text x="99" y="58" text-anchor="middle" style="fill: var(--text); font-size: 13px">
          members
        </text>
        <text x="99" y="76" text-anchor="middle" style="fill: var(--text-2); font-size: 10px">
          draft in parallel
        </text>

        <rect
          x="270"
          y="34"
          width="170"
          height="54"
          style="fill: var(--surface); stroke: var(--border-strong); stroke-width: 1"
        />
        <text x="355" y="58" text-anchor="middle" style="fill: var(--text); font-size: 13px">
          benchmark check
        </text>
        <text x="355" y="76" text-anchor="middle" style="fill: var(--text-2); font-size: 10px">
          marks each draft
        </text>

        <rect
          x="548"
          y="34"
          width="150"
          height="54"
          style="fill: var(--surface); stroke: var(--border-strong); stroke-width: 1"
        />
        <text x="623" y="58" text-anchor="middle" style="fill: var(--text); font-size: 13px">
          passing draft
        </text>
        <text x="623" y="76" text-anchor="middle" style="fill: var(--text-2); font-size: 10px">
          submitted verbatim
        </text>

        <g style="stroke: var(--text-2); stroke-width: 1; fill: none">
          <path d="M174 61 H270" marker-end="url(#cl-arrow)" />
          <path d="M440 61 H548" marker-end="url(#cl-arrow)" />
          <path d="M355 88 V132 H99 V88" marker-end="url(#cl-arrow)" />
        </g>
        <text x="222" y="53" text-anchor="middle" style="fill: var(--text-2); font-size: 10px">
          drafts
        </text>
        <text x="494" y="53" text-anchor="middle" style="fill: var(--text-2); font-size: 10px">
          first pass
        </text>
        <text x="227" y="150" text-anchor="middle" style="fill: var(--text-2); font-size: 10px">
          no pass: judge coaches, retry up to max_rounds
        </text>
      </svg>
    </figure>

    <h3>CorrectiveLoop</h3>

    <p>
      A panel of members that draft under the check. The single <code>judge</code> plays two roles
      the loop keeps apart: it selects among passing drafts, and it coaches after a round with no
      pass. The judge never writes the answer itself. A panel needs at least two members.
    </p>

    <CodeBlock :code="correctiveSig" language="python" />

    <table>
      <thead>
        <tr>
          <th>Attribute</th>
          <th>Type</th>
          <th>Meaning</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td><code>name</code></td>
          <td><code>str</code></td>
          <td>
            The loop's name. Unless you pass one, it is inferred by joining member names with
            <code>+</code>.
          </td>
        </tr>
        <tr>
          <td><code>members</code></td>
          <td><code>tuple[Recipe, ...]</code></td>
          <td>The panel that drafts. At least two.</td>
        </tr>
        <tr>
          <td><code>judge</code></td>
          <td><code>Recipe</code></td>
          <td>
            Selects among passing drafts and coaches after a round with no pass. Never writes the
            answer.
          </td>
        </tr>
        <tr>
          <td><code>max_rounds</code></td>
          <td><code>int</code></td>
          <td>
            The most rounds the loop will run. A cost cap, not a target. Defaults to <code>3</code>.
          </td>
        </tr>
      </tbody>
    </table>

    <div class="not-prose">
      <NbCell :count="2" :code="correctiveExample" />
    </div>

    <h3>SelfCorrective</h3>

    <p>
      The solo shape: one model drafts under the same check and writes its own retry feedback from
      the check's sanitized violations. The coaching role that a panel gives to a separate judge is
      here played by the only model present.
    </p>

    <CodeBlock :code="selfCorrectiveSig" language="python" />

    <table>
      <thead>
        <tr>
          <th>Attribute</th>
          <th>Type</th>
          <th>Meaning</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td><code>name</code></td>
          <td><code>str</code></td>
          <td>The recipe's name. Taken from the member unless you pass one.</td>
        </tr>
        <tr>
          <td><code>member</code></td>
          <td><code>Recipe</code></td>
          <td>The single model that drafts and coaches itself between rounds.</td>
        </tr>
        <tr>
          <td><code>max_rounds</code></td>
          <td><code>int</code></td>
          <td>
            The most rounds it will run. A cost cap, not a target. Defaults to <code>3</code>.
          </td>
        </tr>
      </tbody>
    </table>
  </DocLayout>
</template>

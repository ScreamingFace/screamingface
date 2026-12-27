<script setup lang="ts">
import { RouterLink } from 'vue-router'
import DocLayout from '@/components/layout/DocLayout.vue'
import CodeBlock from '@/components/ui/CodeBlock.vue'
import {
  sfClientReferenceNavigation as navigation,
  sfClientVersion as version,
} from '@/navigation/sf-client'

const build = `import screamingface as sf

router = sf.Router(
    classifier=sf.LLMClassifier("openrouter/openai/gpt-4o-mini", labels=["math", "code"]),
    policy=sf.RoutingPolicy(match="exact"),
    select="one",
    candidates={
        "math": {"model": "openrouter/openai/gpt-4.1-nano"},
        "code": {"model": "openrouter/openai/gpt-4o-mini"},
    },
)`

const several = `team = sf.Router(
    classifier=sf.LLMClassifier(
        "openrouter/openai/gpt-4o-mini", labels=["math", "code"], multi=True
    ),
    policy=sf.RoutingPolicy(match="exact"),
    select="all",
    candidates={
        "math": {"model": "openrouter/openai/gpt-4.1-nano"},
        "code": {"model": "openrouter/openai/gpt-4o-mini"},
    },
    synthesizer="openrouter/openai/gpt-4.1-mini",
    quorum="all",
)`

const run = `client = sf.configure(
    engine_url="http://127.0.0.1:9108",
    scoreboard_url="http://127.0.0.1:9106",
)

client.route_answer(router, "Solve x + 7 = 12.")             # RouterAnswer, with the decision
router.chat.completions.create("Solve x + 7 = 12.").text     # just the reply
sf.evaluate(router, benchmark="ifeval", limit=20)            # a Report`

const replay = `first = client.route_answer(router, "Solve x + 7 = 12.", capture=True)
again = client.route_answer(router, "Solve x + 7 = 12.", pinned_cache=first.pinned_cache)`
</script>

<template>
  <DocLayout
    title="Routers"
    description="sf.Router, sf.RoutingPolicy and the RouterAnswer they produce."
    :navigation="navigation"
    :version="version"
  >
    <p>
      A <code>sf.Router</code> labels a question with a
      <RouterLink to="/sf-client/api/classifiers">classifier</RouterLink>, then calls the models
      assigned to that label. The engine needs the <code>router-v1</code>
      <RouterLink to="/sf-client/api/capabilities">capability</RouterLink>.
    </p>

    <p>
      Use it to pick from a list of single models, or to route with a trained classifier. To route to a
      fusion, or to choose the members of one, use <code>sf.Gate</code> as shown in the
      <RouterLink to="/sf-client/guides/routing">routing guide</RouterLink>.
    </p>

    <h2>sf.Router</h2>

    <CodeBlock :code="build" language="python" />

    <table>
      <thead>
        <tr>
          <th>Argument</th>
          <th>Meaning</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td><code>classifier</code></td>
          <td>
            A <code>RegexClassifier</code>, <code>LLMClassifier</code> or
            <code>ScoringClassifier</code>.
          </td>
        </tr>
        <tr>
          <td><code>policy</code></td>
          <td>
            <code>sf.RoutingPolicy(match="exact")</code> for a regex or LLM classifier,
            <code>match="best"</code> for a scoring classifier.
          </td>
        </tr>
        <tr>
          <td><code>select</code></td>
          <td>
            <code>"one"</code> calls one model. <code>"all"</code> calls every model whose label was
            returned, and needs <code>match="exact"</code>.
          </td>
        </tr>
        <tr>
          <td><code>candidates</code></td>
          <td>
            1 to 32 entries of the form <code>label: {"model": ..., "description": ...}</code>. The
            model is a name or a <code>sf.Model</code>. With a regex or LLM classifier, the labels must
            be exactly the classifier's labels.
          </td>
        </tr>
        <tr>
          <td><code>default</code></td>
          <td>The model that answers when no candidate is selected. Without it, the router abstains.</td>
        </tr>
        <tr>
          <td><code>synthesizer</code></td>
          <td>
            Only with <code>select="all"</code>, and required there. A model that writes the final
            answer, with no <code>params</code>, or <code>sf.Vote()</code>.
          </td>
        </tr>
        <tr>
          <td><code>quorum</code></td>
          <td>
            Only with <code>select="all"</code>, and required there. How many selected models must
            reply: a number, or <code>"all"</code>. If fewer models are selected than the number, all
            of those must reply.
          </td>
        </tr>
        <tr>
          <td><code>name</code></td>
          <td>The name shown in reports. Defaults to <code>"router"</code>.</td>
        </tr>
      </tbody>
    </table>

    <p>Some combinations are refused when you build or first use the router:</p>

    <ul>
      <li><code>sf.Vote()</code> needs a number for <code>quorum</code> and no <code>default</code>.</li>
      <li>
        <code>default</code> with <code>select="all"</code> needs <code>quorum="all"</code>.
      </li>
      <li>A candidate is always a single model. It can't be a fusion.</li>
    </ul>

    <h3>Inside a larger recipe</h3>

    <p>
      A router can be the whole recipe, or one part of it: a member or the synthesizer of a fusion, a
      branch of a gate, a stage of a pipeline, or a tier of a cascade. As a part, it runs in
      <code>sf.evaluate</code> but not in chat, and the engine also needs the
      <code>router-placement-v1</code> capability.
    </p>

    <p>
      A router that is a fusion member needs <code>select="one"</code>. The fusion has to end in
      <code>sf.Synthesize</code>, and its other members can't be gated.
    </p>

    <h3>Call every matching model</h3>

    <p>
      With <code>select="all"</code>, a classifier with <code>multi=True</code> can select several
      models, and the synthesizer combines their replies:
    </p>

    <CodeBlock :code="several" language="python" />

    <h2>Run a router</h2>

    <CodeBlock :code="run" language="python" />

    <p>
      <code>route_answer</code> sends the router and the question in one request of at most 16 KiB, and
      raises <code>PlanningError</code> with the code <code>uri_too_long</code> above that. For long
      prompts, use chat. It also doesn't accept a router that votes.
    </p>

    <h3>Replay a call</h3>

    <p>
      Save a call with <code>capture=True</code> to get the same answer and decision later without
      calling any model. Pass the same router and question. This also needs the
      <code>classify-frozen-copy-v1</code> capability.
    </p>

    <CodeBlock :code="replay" language="python" />

    <h2>RouterAnswer</h2>

    <table>
      <thead>
        <tr>
          <th>Field</th>
          <th>Meaning</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td><code>status</code></td>
          <td><code>"answered"</code> or <code>"abstained"</code>.</td>
        </tr>
        <tr>
          <td><code>answer</code>, <code>abstain_reason</code></td>
          <td>The reply, or why there is none. The other one is <code>None</code>.</td>
        </tr>
        <tr>
          <td><code>route</code></td>
          <td>
            <code>"selected"</code>, <code>"default"</code>, or <code>"none"</code> if no model
            answered.
          </td>
        </tr>
        <tr>
          <td><code>reason</code></td>
          <td>Why it took that route. See <a href="#reasons">the list below</a>.</td>
        </tr>
        <tr>
          <td><code>selected</code></td>
          <td>The selected <code>(label, model)</code> pairs.</td>
        </tr>
        <tr>
          <td><code>selected_model</code></td>
          <td>The model that answered, with <code>select="one"</code>.</td>
        </tr>
        <tr>
          <td><code>evidence</code></td>
          <td>
            What the classifier returned. A scoring classifier gives <code>scores</code>. The others
            give <code>labels</code>, any <code>unknown</code> labels, and <code>parse</code>, which
            says how the reply was read.
          </td>
        </tr>
        <tr>
          <td><code>quorum</code></td>
          <td>
            With <code>select="all"</code>: how many replies were needed (<code>floor</code>), how many
            models were <code>selected</code>, and how many <code>answered</code>.
          </td>
        </tr>
        <tr>
          <td><code>synthesis</code></td>
          <td>With <code>select="all"</code>: whether a model or a vote combined the replies.</td>
        </tr>
        <tr>
          <td><code>revision</code></td>
          <td>A hash of the router's definition. Any change to the router changes it.</td>
        </tr>
        <tr>
          <td><code>pinned_cache</code>, <code>capture_status</code></td>
          <td>The saved copy, when you passed <code>capture=True</code>.</td>
        </tr>
      </tbody>
    </table>

    <h3 id="reasons">Reasons</h3>

    <table>
      <thead>
        <tr>
          <th><code>reason</code></th>
          <th>What happened</th>
          <th>Who answers</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td><code>exact</code></td>
          <td>The classifier returned a candidate's label.</td>
          <td rowspan="2">The selected model or models</td>
        </tr>
        <tr>
          <td><code>unique_max</code></td>
          <td>One candidate had the highest score.</td>
        </tr>
        <tr>
          <td><code>empty</code></td>
          <td>No pattern matched, or no label could be read from the reply.</td>
          <td rowspan="5">The <code>default</code>; without one, the router abstains</td>
        </tr>
        <tr>
          <td><code>tie</code></td>
          <td>Two or more labels shared the highest score.</td>
        </tr>
        <tr>
          <td><code>unknown_selected</code></td>
          <td>The classifier chose a label that isn't a candidate.</td>
        </tr>
        <tr>
          <td><code>unknown_only</code></td>
          <td>With <code>select="all"</code>, none of the returned labels is a candidate.</td>
        </tr>
        <tr>
          <td><code>multiple_selected</code></td>
          <td>A <code>multi=True</code> classifier returned several labels with <code>select="one"</code>.</td>
        </tr>
      </tbody>
    </table>

    <h2>Errors</h2>

    <p>
      If the classifier or a model it needs fails, <code>route_answer</code> raises
      <code>sf.RouterExecutionError</code>, and in an evaluation the case fails. The router doesn't
      fall back to <code>default</code> or try another candidate. The error has:
    </p>

    <ul>
      <li>
        <code>phase</code>, the step that failed, such as <code>"classify"</code>,
        <code>"generate"</code> or <code>"synthesize"</code>;
      </li>
      <li><code>code</code>, the cause;</li>
      <li>
        <code>may_have_billed</code>, which is <code>True</code> if a paid call may have run before the
        failure.
      </li>
    </ul>
  </DocLayout>
</template>

<script setup lang="ts">
import { RouterLink } from 'vue-router'
import DocLayout from '@/components/layout/DocLayout.vue'
import CodeBlock from '@/components/ui/CodeBlock.vue'
import {
  sfClientReferenceNavigation as navigation,
  sfClientVersion as version,
} from '@/navigation/sf-client'

const regex = `topic = sf.RegexClassifier([
    ("math", r"\\b(solve|equation)\\b", {"ignore_case": True}),
    ("code", r"\\bpython\\b", {"ignore_case": True}),
])`

const llm = `topic = sf.LLMClassifier(
    "openrouter/openai/gpt-4o-mini",
    labels=["math", "code"],
    prompt="Choose code only if the answer should contain a program.",
)`

const scoring = `# A classifier with fixed labels
sf.ScoringClassifier("byom_<id>/topic")

# Laya or Jev: describe each candidate
router = sf.Router(
    classifier=sf.ScoringClassifier(
        "byom_<id>/decider",
        instructions="Choose the expert best suited to answer the question.",
    ),
    policy=sf.RoutingPolicy(match="best"),
    select="one",
    candidates={
        "math": {"model": MATH, "description": "Arithmetic, algebra and word problems."},
        "code": {"model": CODE, "description": "Writing, explaining or fixing code."},
    },
)`

const gate = `topic = sf.LLMClassifier(SMALL, labels=["math", "code"])
sf.Gate(when=sf.label(topic) == "math", then=MATH, otherwise=CODE)

topics = sf.LLMClassifier(SMALL, labels=["math", "code"], multi=True)
sf.Gate(when=sf.labels(topics).has("code"), then=CODE, otherwise=MATH)`
</script>

<template>
  <DocLayout
    title="Classifiers"
    description="RegexClassifier, LLMClassifier and ScoringClassifier, and how a gate reads a label."
    :navigation="navigation"
    :version="version"
  >
    <p>
      A classifier labels a question so that a
      <RouterLink to="/sf-client/api/cascades-gates">gate</RouterLink> or a
      <RouterLink to="/sf-client/api/routers">router</RouterLink> can decide what to call.
      <RouterLink to="/learn/classifiers">How classifiers work</RouterLink> explains which to
      choose.
    </p>

    <h2>sf.RegexClassifier</h2>

    <p>Returns the label of the first pattern that matches. It calls no model.</p>

    <CodeBlock :code="regex" language="python" />

    <table>
      <thead>
        <tr>
          <th>Argument</th>
          <th>Meaning</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td><code>rules</code></td>
          <td>
            <code>(label, pattern)</code> pairs, checked in order. Add
            <code>{"ignore_case": True}</code> as a third item to ignore case. Patterns use RE2
            syntax and see the first 65,536 characters of the question.
          </td>
        </tr>
        <tr>
          <td><code>multi</code></td>
          <td>
            <code>True</code> returns every label that matches. Defaults to <code>False</code>.
          </td>
        </tr>
      </tbody>
    </table>

    <h2>sf.LLMClassifier</h2>

    <p>Asks a chat model to choose from your labels. One extra call per question.</p>

    <CodeBlock :code="llm" language="python" />

    <table>
      <thead>
        <tr>
          <th>Argument</th>
          <th>Meaning</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td><code>model</code></td>
          <td>Any chat model, as a name or a <code>sf.Model</code>.</td>
        </tr>
        <tr>
          <td><code>labels</code></td>
          <td>1 to 32 labels.</td>
        </tr>
        <tr>
          <td><code>prompt</code></td>
          <td>
            Replaces the default task, "Choose the one label that fits the input best." The label
            list and the reply format are always added for you.
          </td>
        </tr>
        <tr>
          <td><code>params</code></td>
          <td>
            Model parameters. <code>max_tokens</code> defaults to 16, or 64 with
            <code>multi=True</code>. Raise it for a model that reasons before it answers.
          </td>
        </tr>
        <tr>
          <td><code>multi</code></td>
          <td>
            <code>True</code> asks for every label that applies. Defaults to <code>False</code>.
          </td>
        </tr>
      </tbody>
    </table>

    <p>
      For both classifiers, a label is 1 to 32 characters: a lowercase letter, then lowercase
      letters, digits or <code>_</code>.
    </p>

    <h2 id="scoring">sf.ScoringClassifier</h2>

    <p>
      Uses a trained classifier on your own endpoint and picks the label with the highest score. Use
      it in a router with <code>match="best"</code> and <code>select="one"</code>.
    </p>

    <CodeBlock :code="scoring" language="python" />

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
          <td>The classifier's name, <code>byom_&lt;id&gt;/&lt;alias&gt;</code>.</td>
        </tr>
        <tr>
          <td><code>instructions</code></td>
          <td>
            For a classifier that scores described options, such as Laya or Jev. Every candidate
            then needs a <code>description</code>. Leave it out for a classifier with fixed labels,
            and give the candidates no descriptions.
          </td>
        </tr>
      </tbody>
    </table>

    <p>The router checks the classifier before it runs anything:</p>

    <table>
      <thead>
        <tr>
          <th><code>PlanningError</code> code</th>
          <th>Cause</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td><code>routing_profile_not_found</code></td>
          <td>
            The engine doesn't list this classifier for you. A chat model gives this error too.
          </td>
        </tr>
        <tr>
          <td><code>routing_profile_mismatch</code></td>
          <td>
            The question, labels or descriptions exceed the endpoint's
            <RouterLink to="/sf-client/api/byom-config#limits">limits</RouterLink>, no limits are
            declared, or <code>instructions</code> doesn't suit this kind of classifier.
          </td>
        </tr>
      </tbody>
    </table>

    <h2>sf.label and sf.labels</h2>

    <p>
      A <RouterLink to="/sf-client/api/cascades-gates">gate</RouterLink> can branch on a regex or
      LLM classifier too. <code>sf.label()</code> compares a single label with <code>==</code> or
      <code>!=</code>. <code>sf.labels()</code> is for <code>multi=True</code>, and has
      <code>.has("label")</code> and <code>.empty()</code>.
    </p>

    <CodeBlock :code="gate" language="python" />

    <p>
      Gates and routers treat a failed classifier call differently. A gate takes
      <code>otherwise</code>; a router fails the case.
    </p>
  </DocLayout>
</template>

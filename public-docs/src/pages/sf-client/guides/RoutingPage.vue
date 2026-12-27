<script setup lang="ts">
import { RouterLink } from 'vue-router'
import DocLayout from '@/components/layout/DocLayout.vue'
import CodeBlock from '@/components/ui/CodeBlock.vue'
import ThemedDiagram from '@/components/ui/ThemedDiagram.vue'
import {
  sfClientNavigation as navigation,
  sfClientVersion as version,
} from '@/navigation/sf-client'

const label = `import screamingface as sf

small = "openrouter/google/gemini-3.5-flash-lite"

difficulty = sf.LLMClassifier(small, labels=["easy", "hard"])`

const gate = `fusion = sf.Fanout([
    "openrouter/deepseek/deepseek-v4-flash",
    "openrouter/anthropic/claude-haiku-4.5",
    "openrouter/openai/gpt-5.5",
]) >> sf.Synthesize("openrouter/anthropic/claude-opus-4.8")

recipe = sf.Gate(
    when=sf.label(difficulty) == "easy",
    then=small,
    otherwise=fusion,
)

recipe.chat.completions.create("What is 2 + 2?").text`

const members = `topics = sf.LLMClassifier(small, labels=["math", "code"], multi=True)

experts = sf.Fanout([
    sf.Gate(when=sf.labels(topics).has("math"), then="openrouter/openai/gpt-5.5"),
    sf.Gate(when=sf.labels(topics).has("code"), then="openrouter/anthropic/claude-opus-4.8"),
    small,
]) >> sf.Synthesize("openrouter/anthropic/claude-opus-4.8")`

const measure = `report = sf.evaluate(
    [recipe, fusion, sf.Model(small)],
    benchmark="medxpert",
    limit=20,
)

for c in report.candidates:
    print(c.name, c.score, c.usage.cost_usd)`
</script>

<template>
  <DocLayout
    title="Routing"
    description="Call your fusion, or some of its members, only on the questions that need them."
    :navigation="navigation"
    :version="version"
  >
    <p>
      A <RouterLink to="/sf-client/guides/fusions">fusion</RouterLink> calls every member on every
      question. With routing, you label the question first and call only what that label needs. The
      models you skip cost nothing.
    </p>

    <ThemedDiagram
      name="sf-routing-flow"
      alt="The question What is 2 + 2? is labelled easy, so the gate sends it to one small model and skips the fusion."
      caption="An easy question goes to one small model. The fusion never runs."
    />

    <h2>1. Label the question</h2>

    <p>A classifier asks a small model to choose one of your labels.</p>

    <CodeBlock :code="label" language="python" />

    <h2>2. Save the fusion for hard questions</h2>

    <p>A gate reads the label and runs one branch.</p>

    <CodeBlock :code="gate" language="python" />

    <p>
      If the classifier fails or replies with something else, the question goes to
      <code>otherwise</code>. Put the option you trust most there.
    </p>

    <h2>3. Or choose which members join</h2>

    <p>
      Put gates inside the fusion. <code>multi=True</code> lets the classifier return more than one
      label, and each gated member joins only if its label is there.
    </p>

    <CodeBlock :code="members" language="python" />

    <p>The last member has no gate, so every question gets at least one answer.</p>

    <h2>4. Check that it helps</h2>

    <p>Compare your recipe with the full fusion and with the small model alone:</p>

    <CodeBlock :code="measure" language="python" />

    <p>
      You want a score close to the fusion's for less money. If the score is close to the small
      model's instead, too many questions are being labelled easy. The report shows the label and
      the branch for each case.
    </p>

    <p>
      Twenty cases tell you that the recipe runs. Remove <code>limit</code> before you draw
      conclusions.
    </p>

    <h2>Next</h2>

    <ul>
      <li>
        Route on keywords, with no extra model call:
        <RouterLink to="/sf-client/api/classifiers">sf.RegexClassifier</RouterLink>.
      </li>
      <li>
        Label questions with a model on your own machine:
        <RouterLink to="/sf-client/guides/byom-local">Use a model you run</RouterLink>.
      </li>
      <li>
        Route with a classifier you trained, or with Laya or Jev:
        <RouterLink to="/sf-client/guides/classify">Use your own classifier</RouterLink>.
      </li>
      <li>
        Pick one model from a long list:
        <RouterLink to="/sf-client/api/routers">sf.Router</RouterLink>.
      </li>
    </ul>
  </DocLayout>
</template>

<script setup lang="ts">
import { RouterLink } from 'vue-router'
import DocLayout from '@/components/layout/DocLayout.vue'
import CodeBlock from '@/components/ui/CodeBlock.vue'
import {
  sfClientNavigation as navigation,
  sfClientVersion as version,
} from '@/navigation/sf-client'

const probe = `curl http://localhost:8080/ \\
  -H "Content-Type: application/json" \\
  -d '{"inputs": "Solve x + 7 = 12."}'

# [{"label": "math", "score": 0.98}, {"label": "code", "score": 0.02}]`

const endpoints = `# endpoints.toml
schema_version = 1

[[endpoints]]
id = "byom_0000000000000000000000000000beef"   # your choice: byom_ and 32 hex digits
display_name = "Topic classifier"
enabled = true
origin = "http://localhost:8080"
allowed_account_ids = ["00000000-0000-0000-0000-000000000000"]   # you, on a local engine
validation_target = "topic"

[[endpoints.targets]]
alias = "topic"
task = "text-classification"
contract = "hf-text-classification-v1"
request_path = "/"
response_envelope = "flat"          # "single-batch" if the reply starts with [[
score_semantics = "bounded-score"

[endpoints.targets.limits]
max_labels = 8
max_label_bytes = 32
max_text_chars = 4000`

const up = `export AIGW_REMOTE_ENDPOINTS_CONFIG=$PWD/endpoints.toml
export URL4_CLOUD_ADVERTISED_CAPABILITIES='["router-v1"]'
screamingface up`

const classify = `import screamingface as sf

sf.connect("byom_0000000000000000000000000000beef", api_key="your-server-key")

TOPIC = "byom_0000000000000000000000000000beef/topic"
sf.classify(TOPIC, "Solve x + 7 = 12.").scores`

const route = `router = sf.Router(
    classifier=sf.ScoringClassifier(TOPIC),
    policy=sf.RoutingPolicy(match="best"),
    select="one",
    candidates={
        "math": {"model": "openrouter/openai/gpt-5.5"},
        "code": {"model": "openrouter/anthropic/claude-opus-4.8"},
    },
    default="openrouter/google/gemini-3.5-flash-lite",
)

router.chat.completions.create("Solve x + 7 = 12.").text`
</script>

<template>
  <DocLayout
    title="Use your own classifier"
    description="Route questions with a classifier you trained or downloaded."
    :navigation="navigation"
    :version="version"
  >
    <p>
      If you trained a router, or have a text classifier you like, connect it here. If you don't
      have one yet, <RouterLink to="/sf-client/guides/routing">Routing</RouterLink> shows how to
      label questions with any chat model.
    </p>

    <h2>1. Check the reply</h2>

    <p>
      Serve your classifier so that it takes <code>{"inputs": "..."}</code>, the Hugging Face
      format, and returns a score from 0 to 1 for every label:
    </p>

    <CodeBlock :code="probe" language="bash" />

    <h2>2. Describe it and start the engine</h2>

    <CodeBlock :code="endpoints" language="toml" />
    <CodeBlock :code="up" language="bash" />

    <h2>3. Connect and test</h2>

    <p>A key is required. If your server doesn't check one, pass any text.</p>

    <CodeBlock :code="classify" language="python" />

    <h2>4. Route with it</h2>

    <p>
      The label with the highest score picks the model. Candidate names must be labels your
      classifier returns.
    </p>

    <CodeBlock :code="route" language="python" />

    <p>
      <code>default</code> answers when two labels tie or the top label isn't a candidate. If the
      classifier itself fails, the case fails, so an outage doesn't look like a routing decision.
    </p>

    <h2>Laya and Jev</h2>

    <p>
      These models have no fixed labels. You describe each candidate in words and they score the
      descriptions, so you can change candidates without retraining. The setup is the same with a
      different <RouterLink to="/sf-client/api/byom-config#choice">target</RouterLink>, and
      <RouterLink to="/sf-client/api/classifiers#scoring">sf.ScoringClassifier</RouterLink> has an
      example.
    </p>

    <h2>Limits</h2>

    <ul>
      <li>
        A text can be about 16,000 English characters, but only about 1,800 Chinese ones, because
        the limit is 16,384 bytes after encoding.
      </li>
      <li>Scores aren't calibrated. Don't compare them between classifiers.</li>
      <li>The cost of your classifier is unknown to us, so the run's total cost is too.</li>
    </ul>
  </DocLayout>
</template>

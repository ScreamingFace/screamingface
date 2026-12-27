<script setup lang="ts">
import { RouterLink } from 'vue-router'
import DocLayout from '@/components/layout/DocLayout.vue'
import CodeBlock from '@/components/ui/CodeBlock.vue'
import {
  sfClientNavigation as navigation,
  sfClientVersion as version,
} from '@/navigation/sf-client'

const ollama = `import screamingface as sf

[m.id for m in sf.models.list() if m.id.startswith("ollama/")]   # see the names

mine = sf.Model("ollama/llama3.2~latest")`

const serverUp = `export AIGW_LOCAL_ENABLED=true
export AIGW_LOCAL_BASE_URL=http://127.0.0.1:8000/v1
screamingface up`

const server = `mine = sf.Model("local/Qwen/Qwen2.5-7B-Instruct")`

const use = `mine.chat.completions.create("What is 18% of 250?").text

# as a member of a fusion
sf.Fanout([mine, "openrouter/openai/gpt-5.5"]) >> sf.Synthesize("openrouter/openai/gpt-5.5")

# as the classifier that routes your questions
sf.LLMClassifier(mine, labels=["easy", "hard"])`
</script>

<template>
  <DocLayout
    title="Use a model you run"
    description="Add a model from your own machine to a fusion or a router."
    :navigation="navigation"
    :version="version"
  >
    <p>
      You need a <RouterLink to="/sf-client/installation">local engine</RouterLink>. Then pick the
      case that matches how you run your model.
    </p>

    <h2>Ollama</h2>

    <p>
      There is nothing to set up. List the names first, because the colon in a tag becomes a tilde:
      <code>llama3.2:latest</code> is <code>ollama/llama3.2~latest</code>.
    </p>

    <CodeBlock :code="ollama" language="python" />

    <h2>vLLM, SGLang, LM Studio or llama.cpp</h2>

    <p>
      Give the stack your server's address when you start it. Use <code>127.0.0.1</code>, not
      <code>localhost</code>, and end with <code>/v1</code>.
    </p>

    <CodeBlock :code="serverUp" language="bash" />

    <p>The name is <code>local/</code> followed by the name your server uses:</p>

    <CodeBlock :code="server" language="python" />

    <h2>Another machine, or a server with a key</h2>

    <p>
      This takes two short files.
      <RouterLink to="/sf-client/api/byom-config">Endpoint file</RouterLink>
      has both, ready to copy.
    </p>

    <h2>Use it</h2>

    <p>Your model now works anywhere a hosted one does:</p>

    <CodeBlock :code="use" language="python" />

    <h2>Before you run an experiment</h2>

    <ul>
      <li>
        <strong>Temperature and seed.</strong> Ollama models take them from Python, for example
        <code>params={"temperature": 0, "seed": 7}</code>. For any other server, set them on the
        server and note them with your results. From Python you can set only
        <code>max_tokens</code>.
      </li>
      <li>
        <strong>Speed.</strong> Your server gets at most 4 requests at a time. Set
        <code>AIGW_PROVIDER_MAX_CONCURRENCY</code> before you start the stack to raise that.
      </li>
      <li>
        <strong>Submissions.</strong> The public leaderboard needs a model others can call. See
        <RouterLink to="/sf-client/guides/byom-hosted">Use it on the hosted engine</RouterLink>.
      </li>
    </ul>
  </DocLayout>
</template>

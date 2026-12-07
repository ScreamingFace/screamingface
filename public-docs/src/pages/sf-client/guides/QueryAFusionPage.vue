<script setup lang="ts">
import { RouterLink } from 'vue-router'
import DocLayout from '@/components/layout/DocLayout.vue'
import CodeBlock from '@/components/ui/CodeBlock.vue'
import {
  sfClientNavigation as navigation,
  sfClientVersion as version,
} from '@/navigation/sf-client'
import plainCallExample from '@/snippets/chat/plain_call.py?raw'
import openaiFormExample from '@/snippets/chat/openai_form.py?raw'
import modelPerCallExample from '@/snippets/chat/model_per_call.py?raw'
import streamExample from '@/snippets/chat/stream.py?raw'
import asyncCallExample from '@/snippets/chat/async_call.py?raw'
</script>

<template>
  <DocLayout
    title="Query a fusion"
    description="Call a recipe like one chat model and read the reply."
    :navigation="navigation"
    :version="version"
  >
    <p>
      Once you compose a candidate — a single model, a
      <RouterLink to="/sf-client/guides/fusions">fusion</RouterLink>, a pipeline, a gate or a
      cascade — you can query it like one chat model. No benchmark, no evaluation: each recipe has
      <code>chat</code>, so <code>recipe.chat.completions.create(...)</code> runs the whole ensemble
      on your prompt and returns one reply with the field names of the OpenAI chat-completion
      object. This guide shows the common ways to call it. The
      <RouterLink to="/sf-client/api/chat">Chat</RouterLink> reference has every parameter, reply
      field and error.
    </p>

    <h2>Send a prompt</h2>

    <CodeBlock :code="plainCallExample" language="python" />

    <p>Pass a prompt string and read the reply:</p>

    <ul>
      <li>
        <code>reply.text</code> — the answer, the short form of
        <code>reply.choices[0].message.content</code>.
      </li>
      <li><code>reply.usage</code> — the token usage of the whole ensemble.</li>
      <li><code>reply.cost_usd</code> — the cost of the run.</li>
      <li>
        <code>reply.screamingface.status</code> — <code>answered</code>, <code>abstained</code> or
        <code>refused</code>.
      </li>
    </ul>

    <p>
      A prompt is the same as <code>messages=[{"role": "user", "content": prompt}]</code>.
    </p>

    <h2>Use the messages form</h2>

    <CodeBlock :code="openaiFormExample" language="python" />

    <p>
      A <RouterLink to="/sf-client/api/clients">Client</RouterLink> takes the OpenAI
      <code>messages</code> form and a <code>model</code> — a recipe or a gateway model id:
    </p>

    <ul>
      <li>A bare <code>sf.Client()</code> talks to the hosted engine.</li>
      <li>
        On <code>recipe.chat</code> there is no <code>model</code> argument: the recipe is the
        model.
      </li>
      <li>
        To continue a conversation, append <code>reply.choices[0].message</code> to
        <code>messages</code> and call again.
      </li>
    </ul>

    <h2>Pick the model per call</h2>

    <CodeBlock :code="modelPerCallExample" language="python" />

    <p>
      <code>sf.chat</code> is the default client as a module, so each call can name a different
      recipe or model.
    </p>

    <h2>Stream the reply</h2>

    <CodeBlock :code="streamExample" language="python" />

    <ul>
      <li>
        The stream is buffered: the run finishes first, then the whole answer arrives as chunks —
        it is not a token stream.
      </li>
      <li>
        <code>stream_options={"include_usage": True}</code> adds a final chunk that carries
        <code>usage</code>.
      </li>
      <li>The stream is a context manager; read it to the end or <code>close()</code> it.</li>
    </ul>

    <h2>Call it asynchronously</h2>

    <CodeBlock :code="asyncCallExample" language="python" />

    <p>
      <code>sf.AsyncClient</code> has the same <code>chat</code> over <code>await</code>.
      <code>recipe.chat</code> and <code>sf.chat</code> are sync only, so pass the recipe as
      <code>model</code> on an async client.
    </p>

    <h2>Cost and caching</h2>

    <ul>
      <li>
        Each call runs the full ensemble, so a reply's <code>cost_usd</code> is the cost of the
        whole recipe.
      </li>
      <li>
        Identical calls can be served from the shared community cache; a cached model answer counts
        zero tokens and <code>screamingface.final_step.cached</code> is true.
      </li>
      <li>Pass <code>use_cache=False</code> to force a fresh run.</li>
    </ul>

    <p>See <RouterLink to="/learn/caching">Caching</RouterLink>.</p>

    <h2>Bring your own OpenAI client</h2>

    <p>
      Already have code written against the OpenAI SDK? Point it at the engine instead of rewriting
      it against <code>recipe.chat</code>. See
      <RouterLink to="/sf-client/guides/openai-api">OpenAI-compatible Client</RouterLink>.
    </p>

    <h2>Links</h2>

    <ul>
      <li>
        <RouterLink to="/sf-client/guides/fusions">Fanout fusion</RouterLink>: compose the ensemble
        you query.
      </li>
      <li>
        <RouterLink to="/sf-client/api/chat">Chat</RouterLink>: every parameter, reply field and
        error of the call.
      </li>
      <li>
        <RouterLink to="/sf-client/guides/openai-api">OpenAI-compatible Client</RouterLink>: use the
        chat route from any OpenAI client.
      </li>
      <li>
        <RouterLink to="/learn/caching">Caching</RouterLink>: how the shared cache serves repeat
        calls.
      </li>
    </ul>
  </DocLayout>
</template>

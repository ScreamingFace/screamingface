<script setup lang="ts">
import { RouterLink } from 'vue-router'
import DocLayout from '@/components/layout/DocLayout.vue'
import CodeBlock from '@/components/ui/CodeBlock.vue'
import {
  sfClientReferenceNavigation as navigation,
  sfClientVersion as version,
} from '@/navigation/sf-client'

const enable = `URL4_CLOUD_ADVERTISED_CAPABILITIES='["classify-frozen-copy-v1", "router-v1"]' \\
  screamingface restart`

const check = `curl http://127.0.0.1:9108/v1/capabilities`

const reply = `{
  "object": "engine_capabilities",
  "contract": "engine-capabilities-v1",
  "capabilities": ["classify-frozen-copy-v1", "router-v1"]
}`
</script>

<template>
  <DocLayout
    title="Engine capabilities"
    description="Features an engine has to turn on before it will run a router."
    :navigation="navigation"
    :version="version"
  >
    <p>
      An engine lists the optional features it has turned on. If a recipe needs one that is missing,
      the Client raises <code>sf.EngineCapabilityError</code> before any model is called, so a
      refused run costs nothing.
    </p>

    <table>
      <thead>
        <tr>
          <th>Capability</th>
          <th>Needed for</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td><code>router-v1</code></td>
          <td>Any <RouterLink to="/sf-client/api/routers">sf.Router</RouterLink></td>
        </tr>
        <tr>
          <td><code>router-placement-v1</code></td>
          <td>
            A router inside a fusion, gate, pipeline or cascade, or under
            <code>sf.WithBudget</code>. Needs <code>router-v1</code> as well.
          </td>
        </tr>
        <tr>
          <td><code>classify-frozen-copy-v1</code></td>
          <td>
            A router with <code>capture=True</code>, or replaying one with
            <code>pinned_cache=</code>. Needs <code>router-v1</code> as well.
          </td>
        </tr>
      </tbody>
    </table>

    <h2>Turn them on locally</h2>

    <p>
      They are all off by default. The engine reads the setting when it starts, so restart the stack
      after changing it. An unknown name stops the engine from starting.
    </p>

    <CodeBlock :code="enable" language="bash" />

    <h2>Check what an engine supports</h2>

    <CodeBlock :code="check" language="bash" />
    <CodeBlock :code="reply" language="json" />

    <h2>Error</h2>

    <p>
      <code>EngineCapabilityError</code> has the code <code>engine_capability_missing</code>, and
      its message names the missing capability. On the hosted engine, the ScreamingFace team
      controls these settings.
    </p>
  </DocLayout>
</template>

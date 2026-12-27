<script setup lang="ts">
import { RouterLink } from 'vue-router'
import DocLayout from '@/components/layout/DocLayout.vue'
import {
  sfClientReferenceNavigation as navigation,
  sfClientVersion as version,
} from '@/navigation/sf-client'
</script>

<template>
  <DocLayout
    title="Submission eligibility"
    description="Which models a run can use and still go on the public leaderboard."
    :navigation="navigation"
    :version="version"
  >
    <p>
      A run can go on the public <RouterLink to="/learn/leaderboard">leaderboard</RouterLink> if the
      hosted engine can run the same recipe. Otherwise nobody else could check the score.
    </p>

    <h2>By model</h2>

    <table>
      <thead>
        <tr>
          <th>The recipe uses</th>
          <th>Can be submitted</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td>Provider models, such as <code>openrouter/...</code></td>
          <td>Yes</td>
        </tr>
        <tr>
          <td>
            Your own model at a public address,
            <RouterLink to="/sf-client/guides/byom-hosted"
              >registered on the hosted engine</RouterLink
            >
          </td>
          <td>Yes</td>
        </tr>
        <tr>
          <td>
            A model at a local or private address: <code>ollama/</code>, <code>local/</code>, or a
            <code>byom_</code> endpoint on your network
          </td>
          <td>No</td>
        </tr>
      </tbody>
    </table>

    <p>
      Every model in the recipe counts. One local member in a fusion, or a local classifier in a
      router, is enough to rule the run out.
    </p>

    <h2>Before you submit</h2>

    <ul>
      <li>Run every case. A run with <code>limit=</code> is accepted but not ranked.</li>
      <li>
        Pass <code>capture=True</code> so that others can replay the run. For a router, the engine
        also needs the <code>classify-frozen-copy-v1</code>
        <RouterLink to="/sf-client/api/capabilities">capability</RouterLink>.
      </li>
      <li>
        If you use your own endpoint, keep it running with the same weights while people may want to
        rerun your recipe.
      </li>
    </ul>

    <p>
      <RouterLink to="/sf-client/guides/leaderboards">Publish to the leaderboard</RouterLink> shows
      the submit call.
    </p>
  </DocLayout>
</template>

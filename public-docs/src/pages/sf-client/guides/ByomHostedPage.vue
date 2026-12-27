<script setup lang="ts">
import { RouterLink } from 'vue-router'
import DocLayout from '@/components/layout/DocLayout.vue'
import CodeBlock from '@/components/ui/CodeBlock.vue'
import ThemedDiagram from '@/components/ui/ThemedDiagram.vue'
import { SF_ENGINE_URL, SF_SCOREBOARD_URL } from '@/lib/engine'
import {
  sfClientNavigation as navigation,
  sfClientVersion as version,
} from '@/navigation/sf-client'

const submit = `import screamingface as sf

client = sf.configure(
    engine_url="${SF_ENGINE_URL}",
    scoreboard_url="${SF_SCOREBOARD_URL}",
)
client.login()

mine = sf.Model("byom_0000000000000000000000000000abcd/qwen-7b")
fusion = sf.Fanout([mine, "openrouter/openai/gpt-5.5"]) >> sf.Synthesize("openrouter/openai/gpt-5.5")

report = sf.evaluate(fusion, benchmark="ifeval", capture=True)
sf.leaderboards.submit(report.candidates.only, authors=["you@university.edu"])`
</script>

<template>
  <DocLayout
    title="Use it on the hosted engine"
    description="Submit a run that uses your own model to the public leaderboard."
    :navigation="navigation"
    :version="version"
  >
    <p>
      Others need to be able to rerun what you submit, so the hosted engine has to reach your model.
      A model on your laptop or inside your lab's network can't be used in a submission.
    </p>

    <ThemedDiagram
      name="sf-byom-topology"
      alt="On your machine, a local engine and gateway call a model at 127.0.0.1. For the public leaderboard, the hosted engine and gateway call your model at a public https address that the ScreamingFace team registers."
      caption="Same recipe, different engine. For a submission, the hosted gateway calls your model over the internet."
    />

    <h2>1. Give the model a public address</h2>

    <p>
      Use any host, such as a Hugging Face Inference Endpoint or a cloud machine running vLLM. It
      needs
      <code>https</code>, a key, and the OpenAI chat API. Set the temperature and seed on the
      server.
    </p>

    <h2>2. Test it from your local engine</h2>

    <p>
      Write an <RouterLink to="/sf-client/api/byom-config">endpoint file</RouterLink> with the
      public address and run a few cases. A wrong path is much quicker to fix here.
    </p>

    <h2>3. Send us the file</h2>

    <p>
      Send the OpenMined team your endpoint file and the email you log in with. We register the
      endpoint and attach your key; we'll agree on a private way to send it. We do this by hand, so
      write early if you have a deadline.
    </p>

    <h2>4. Run and submit</h2>

    <p>Your model keeps its name. Only the engine changes.</p>

    <CodeBlock :code="submit" language="python" />

    <p>
      <code>capture=True</code> saves the replies, so others can replay your result even after you
      shut the endpoint down.
    </p>

    <h2>Before you connect a model</h2>

    <ul>
      <li>
        <strong>Outputs aren't private.</strong> The hosted engine caches answers for all accounts.
        Someone who sends the same messages to your model's name can get a stored answer.
      </li>
      <li>
        <strong>New weights need a new alias.</strong> Cached answers don't expire, so under the old
        name you would be scored on the old model.
      </li>
      <li>
        <strong>The cost shows as unknown.</strong> We can't see what your server costs to run.
      </li>
    </ul>

    <p>
      <RouterLink to="/sf-client/api/submission-eligibility">Submission eligibility</RouterLink> has
      the full rules.
    </p>
  </DocLayout>
</template>

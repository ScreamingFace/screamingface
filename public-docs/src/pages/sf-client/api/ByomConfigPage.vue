<script setup lang="ts">
import { RouterLink } from 'vue-router'
import DocLayout from '@/components/layout/DocLayout.vue'
import CodeBlock from '@/components/ui/CodeBlock.vue'
import {
  sfClientReferenceNavigation as navigation,
  sfClientVersion as version,
} from '@/navigation/sf-client'

const endpoint = `schema_version = 1

[[endpoints]]
id = "byom_0000000000000000000000000000abcd"
display_name = "Lab GPU box"
enabled = true
origin = "http://gpu-box.lab:8000"
allowed_account_ids = ["00000000-0000-0000-0000-000000000000"]
validation_target = "qwen-7b"

[[endpoints.targets]]
alias = "qwen-7b"
task = "chat"
contract = "openai-chat-basic-v1"
request_path = "/v1/chat/completions"
upstream_model = "Qwen/Qwen2.5-7B-Instruct"`

const text = `[[endpoints.targets]]
alias = "topic"
task = "text-classification"
contract = "hf-text-classification-v1"
request_path = "/"
response_envelope = "flat"
score_semantics = "bounded-score"

[endpoints.targets.limits]
max_labels = 8
max_label_bytes = 32
max_text_chars = 4000`

const choice = `[[endpoints.targets]]
alias = "decider"
task = "text-classification"
contract = "systemone-choice-v1"
request_path = "/v1/decide"       # the route your server uses

[endpoints.targets.limits]
max_labels = 8
max_label_bytes = 32
max_text_chars = 4000
max_options = 8
max_description_chars = 256
max_instructions_chars = 512`

const choiceWire = `// request
{
  "state": {"body": "Solve x + 7 = 12."},
  "questions": {
    "choice": {
      "type": "choice",
      "instructions": "Choose the expert best suited to answer the question.",
      "criteria": {"math": "Arithmetic and algebra.", "code": "Writing code."}
    }
  }
}

// response
{"answers": {"choice": {"type": "choice", "probabilities": {"math": 0.97, "code": 0.03}}}}`

const engine = `[aigateway]
default_route = "/anthropic/claude-haiku-4-5"
timeout_s = 1800.0

[[aigateway.models]]
id = "byom_0000000000000000000000000000abcd/qwen-7b"
web_search = false`

const start = `export AIGW_REMOTE_ENDPOINTS_CONFIG=$PWD/endpoints.toml
export URL4_RUNNER_CONFIG=$PWD/engine.toml
screamingface up`

const use = `import screamingface as sf

sf.connect("byom_0000000000000000000000000000abcd", api_key="your-server-key")

mine = sf.Model("byom_0000000000000000000000000000abcd/qwen-7b")
mine.chat.completions.create("What is 18% of 250?").text`
</script>

<template>
  <DocLayout
    title="Endpoint file"
    description="Every field of the file that connects your own chat models and classifiers."
    :navigation="navigation"
    :version="version"
  >
    <p>
      Use an endpoint file for a chat model on another machine or behind a key, and for any
      classifier. For a chat model on your own machine there is
      <RouterLink to="/sf-client/guides/byom-local">an easier way</RouterLink>.
    </p>

    <h2 id="connect">Connect a chat model</h2>

    <p>
      Save this as <code>endpoints.toml</code>. It tells the
      <RouterLink to="/learn/ai-gateway">gateway</RouterLink> where your server is:
    </p>

    <CodeBlock :code="endpoint" language="toml" />

    <p>
      Save this as <code>engine.toml</code>. It tells the
      <RouterLink to="/learn/engine">engine</RouterLink> that the model exists. Add one
      <code>[[aigateway.models]]</code> block per chat model:
    </p>

    <CodeBlock :code="engine" language="toml" />

    <p>Start the stack with both files, then connect the key and use the model:</p>

    <CodeBlock :code="start" language="bash" />
    <CodeBlock :code="use" language="python" />

    <p>
      The model's name is the endpoint <code>id</code>, a slash, and the <code>alias</code>.
      Connecting sends one short test message, so your server has to be running. If it doesn't check
      keys, pass any text. Restart the stack whenever you change a file. If a field is wrong, the
      gateway won't start, and the log names the field.
    </p>

    <h2>Endpoint fields</h2>

    <table>
      <thead>
        <tr>
          <th>Field</th>
          <th>Value</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td><code>id</code></td>
          <td>
            <code>byom_</code> followed by 32 lowercase hex digits. You choose it, and it must be
            unique in the file.
          </td>
        </tr>
        <tr>
          <td><code>display_name</code></td>
          <td>Shown in the connections panel. Up to 128 characters.</td>
        </tr>
        <tr>
          <td><code>enabled</code></td>
          <td><code>false</code> turns the endpoint off for everyone.</td>
        </tr>
        <tr>
          <td><code>origin</code></td>
          <td>
            <code>http</code> or <code>https</code>, a host, and an optional port, with no path.
            Private addresses work on a local stack.
          </td>
        </tr>
        <tr>
          <td><code>allowed_account_ids</code></td>
          <td>
            Who can use it. On a local stack that's always
            <code>00000000-0000-0000-0000-000000000000</code>.
          </td>
        </tr>
        <tr>
          <td><code>validation_target</code></td>
          <td>
            The alias that gets a test request when you connect a key. The key is saved only if the
            reply is valid.
          </td>
        </tr>
      </tbody>
    </table>

    <p>
      A key belongs to the <code>origin</code> it was connected to. If you change the address,
      connect the key again.
    </p>

    <h2>Targets</h2>

    <p>Every target has these fields:</p>

    <table>
      <thead>
        <tr>
          <th>Field</th>
          <th>Value</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td><code>alias</code></td>
          <td>
            Your name for the model: up to 64 lowercase letters, digits, <code>.</code>,
            <code>_</code> or <code>-</code>, starting and ending with a letter or digit.
          </td>
        </tr>
        <tr>
          <td><code>task</code>, <code>contract</code></td>
          <td>The kind of model. See the three kinds below.</td>
        </tr>
        <tr>
          <td><code>request_path</code></td>
          <td>The path to call, starting with <code>/</code>.</td>
        </tr>
      </tbody>
    </table>

    <h3 id="chat">Chat model</h3>

    <p>
      <code>openai-chat-basic-v1</code> sends text messages and <code>max_tokens</code>, and nothing
      else: no temperature, seed, tools, images or streaming. <code>upstream_model</code> is the
      name your server knows the model by.
    </p>

    <p>
      Answers are cached under the model's name and don't expire. When you change the weights or the
      server's sampling settings, change the <code>alias</code> too, or you will keep getting the
      old answers.
    </p>

    <h3 id="text">Text classifier</h3>

    <p>
      <code>hf-text-classification-v1</code> sends <code>{"inputs": "..."}</code> and expects labels
      with scores from 0 to 1. Classifiers don't need an entry in <code>engine.toml</code>.
    </p>

    <CodeBlock :code="text" language="toml" />

    <p>
      <code>response_envelope</code> is <code>"flat"</code> for a reply like
      <code>[{"label": ..., "score": ...}]</code> and <code>"single-batch"</code> when that list is
      wrapped in another one. <code>score_semantics</code> is always <code>"bounded-score"</code>.
    </p>

    <h3 id="choice">Choice classifier</h3>

    <p>
      <code>systemone-choice-v1</code> is for models that score options you describe in words, such
      as Laya and Jev. Add <code>upstream_model</code> if your server hosts more than one.
    </p>

    <CodeBlock :code="choice" language="toml" />

    <p>The request and response look like this:</p>

    <CodeBlock :code="choiceWire" language="javascript" />

    <h2 id="limits">Limits</h2>

    <p>
      Limits tell the router what your classifier can take, so that it refuses a question that is
      too long instead of letting your server cut it short. They are required for a choice
      classifier. For a text classifier they are optional, but a router won't use one that has none.
    </p>

    <table>
      <thead>
        <tr>
          <th>Field</th>
          <th>Text</th>
          <th>Choice</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td><code>max_labels</code></td>
          <td>1 or more</td>
          <td>1 to 32, at least <code>max_options</code></td>
        </tr>
        <tr>
          <td><code>max_label_bytes</code></td>
          <td>1 or more</td>
          <td>1 to 64</td>
        </tr>
        <tr>
          <td><code>max_text_chars</code></td>
          <td>1 or more</td>
          <td>1 or more</td>
        </tr>
        <tr>
          <td><code>max_options</code></td>
          <td>not used</td>
          <td>1 to 32</td>
        </tr>
        <tr>
          <td><code>max_description_chars</code></td>
          <td>not used</td>
          <td>1 to 1,024</td>
        </tr>
        <tr>
          <td><code>max_instructions_chars</code></td>
          <td>not used</td>
          <td>1 to 4,096</td>
        </tr>
      </tbody>
    </table>
  </DocLayout>
</template>

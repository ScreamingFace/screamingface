<script setup lang="ts">
import { RouterLink } from 'vue-router'
import DocLayout from '@/components/layout/DocLayout.vue'
import ThemedDiagram from '@/components/ui/ThemedDiagram.vue'
import { learnNavigation as navigation } from '@/navigation/learn'
</script>

<template>
  <DocLayout
    title="How classifiers work"
    description="What each kind of classifier returns, what it runs on, and how to choose one."
    :navigation="navigation"
  >
    <p>
      A classifier reads a text and says which label fits it. In ScreamingFace you mostly use one to
      <RouterLink to="/sf-client/guides/routing">route questions</RouterLink>: label the question,
      then send it to the model you chose for that label.
    </p>

    <p>
      Some classifiers pick a label and some score every label. They run on different kinds of
      model, so decide which one you need first.
    </p>

    <ThemedDiagram
      name="sf-classifier-kinds"
      alt="RegexClassifier needs no model. LLMClassifier runs on any chat model. ScoringClassifier and sf.classify run on a trained classifier on your own endpoint."
      caption="Each classifier, what it returns, and what it runs on."
    />

    <h2>Picking a label</h2>

    <p>
      <code>sf.RegexClassifier</code> checks your patterns in order and returns the label of the
      first match. <code>sf.LLMClassifier</code> gives a chat model your list of labels and asks for
      one of them. Any chat model can do this, including
      <RouterLink to="/sf-client/guides/byom-local">one on your own machine</RouterLink>.
    </p>

    <p>
      Both return a label and no confidence, so you can't threshold on how sure the classifier was.
    </p>

    <h2>Scoring every label</h2>

    <p>
      <code>sf.classify</code> and <code>sf.ScoringClassifier</code> call a model that was trained
      to classify, and return a score from 0 to 1 for each label. Chat providers such as OpenRouter
      don't serve these models, so you
      <RouterLink to="/sf-client/guides/classify">connect your own</RouterLink>. That can be a text
      classifier from Hugging Face, or a decision model such as Laya or Jev.
    </p>

    <p>
      A chat model won't work here. <code>sf.classify</code> refuses it with
      <code>classifier_not_found</code>, and a router refuses it with
      <code>routing_profile_not_found</code>.
    </p>

    <h2>Reading the scores</h2>

    <p>
      ScreamingFace passes scores through exactly as your endpoint returned them. They are not
      calibrated, so 0.8 from one classifier and 0.8 from another don't mean the same thing.
    </p>

    <p>
      A router uses only the highest score and ignores the margin: 0.51 against 0.49 routes the same
      way as 0.99 against 0.01. An exact tie selects nothing. If the margin matters in your
      experiment, read the full scores from <code>answer.evidence.scores</code>.
    </p>

    <h2>Which one to use</h2>

    <table>
      <thead>
        <tr>
          <th>You want to</th>
          <th>Use</th>
          <th>Together with</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td>Route on words that appear in the question</td>
          <td><code>sf.RegexClassifier</code></td>
          <td><code>sf.Gate</code> or <code>sf.Router</code></td>
        </tr>
        <tr>
          <td>Route on what the question means, with no training</td>
          <td><code>sf.LLMClassifier</code></td>
          <td><code>sf.Gate</code> or <code>sf.Router</code></td>
        </tr>
        <tr>
          <td>Route with a classifier you trained or host</td>
          <td><code>sf.ScoringClassifier</code></td>
          <td><code>sf.Router</code></td>
        </tr>
        <tr>
          <td>Get label scores for a text, with no routing</td>
          <td><code>sf.classify</code></td>
          <td>nothing else</td>
        </tr>
      </tbody>
    </table>

    <p>
      Start with the <RouterLink to="/sf-client/guides/routing">routing guide</RouterLink>, which
      uses an <code>LLMClassifier</code> and a gate.
    </p>
  </DocLayout>
</template>

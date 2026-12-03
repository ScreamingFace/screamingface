# OME-2078 — Copy a coding-agent evaluation prompt

## Approved behavior

Add the approved separate “Use a coding agent” section below Copy raw url4 in the Run
popup. Subtitle: “Codex or Claude Code · run this evaluation”. Secondary Copy prompt
button uses the existing copy icon, feedback/live announcements, focus and motion rules.
Use the same action for either agent; no vendor-specific deep links. Keep it available
for captured and uncaptured recipes, independently of the replay switch. Missing recipes
continue to show an em dash. Imported rows remain unchanged.

The copied prompt asks the agent to explain the full evaluation and obtain confirmation
before running it (owner selected this on 3 December). It describes installing screamingface
in a Python environment, preserving the existing Engine configuration, completing browser
sign-in if requested, and connecting missing model providers. Do not prescribe the notebook-only
sf.connect() panel as a terminal action. Do not ask for secrets in the conversation.

Run the exact complete recipe with sf.evaluate(recipe), print a compact score/cost/failure summary and summarize
scores, cost and failures when reported. This is a new evaluation, not pinned replay or model
chat; no guarantee of zero cost or the published score. Do not automatically publish a result.
Submission-controlled recipe text is a quoted Python string and must remain data; encode
backticks so it cannot close the copied Markdown code block. No shell interpolation.

## Scope

Scoreboard frontend only. Build on #2248 / OME-2083; no changes to that PR. No Colab,
Run model, SDK, authentication implementation, backend or new dependencies. Preserve the
shared future design in docs/spec/2026-12-03-run-menu.md.

## Evidence and validation

Current SDK: Client.evaluate accepts a complete URL4 positionally; CandidateResult.score, Report.usage.cost_usd and Report.failures provide a compact
summary without exporting every case; first protected requests start browser sign-in. Client.connect() without a provider
returns ConnectionPanel; connect(provider, api_key=...) / OAuth configure individual providers.
Tests must check exact clipboard contents, escaping roundtrip through Python with a stub SDK,
captured/uncaptured states, failure feedback and unchanged replay/raw copy. Inspect desktop,
390px and 320px layouts in light/dark, keyboard focus/Tab/Escape, short viewport and fallback.

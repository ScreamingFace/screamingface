# OME-2078 — Copy a coding-agent evaluation prompt

## Approved behavior

Implement the owner's approved compact mock (`.docs/prompt-options/responsive-copy-popup.html`):
336px popup with 12px padding, gold Copy Python and prominent neutral Copy prompt beside
its “Use a coding agent” label. The generic subtitle is “Fresh run · may incur costs”.
Keep Preview prompt collapsed initially, next to Client docs on one line. Raw URL4 copy
remains a quieter footer action. Stack the two action rows only at narrow phone widths.

The preview and copied text are identical. Use a short prompt linking to
https://docs.screamingface.ai/sf-client/guides/leaderboards and the client installation
command. Preserve the selected row's exact complete recipe as a quoted Python literal,
including escaping Markdown fence characters. Ask the agent to explain setup, models and
potential costs and obtain confirmation before evaluation. Keep existing Engine configuration,
use supported sign-in/provider setup, do not request secrets in chat, report scores/cost/failures,
and do not publish automatically. Do not fetch a latest-spec substitute or promise the published
score. Show no vendor-specific coding-agent names.

Keep this action available independently of capture/replay capability. Missing recipes remain
an em dash; imported rows remain unchanged. Successful copy changes only the button to “Copied”
plus a screen-reader announcement. Failure exposes a labeled, read-only manual-copy field with
the exact attempted text and a visible explanation. Preserve replay guard and raw clipboard bytes.

Exact model IDs belong only in the preview/copied prompt if reliably available. The current
leaderboard row has providers and an opaque recipe but no model IDs or public source identity.
Do not infer model IDs from providers or parse arbitrary URL4 with a heuristic. A model-list API
is outside this frontend change; preserve the full recipe so the agent can inspect its models.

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

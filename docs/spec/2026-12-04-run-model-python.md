# Run model → Copy Python

Owner approved implementation under OME-2083 on 4 December 2026. Extend the existing
3b Run-menu layout: Replay eval first, Run model second, coding-agent section below.
The later owner-requested preview refinement below governs the final section layout.

Run model explains that Python can ask your own question and may incur costs. Its
Copy model code button shares the
existing button styling, copied feedback and manual clipboard fallback. It is available
for captured and uncaptured recipes and does not depend on the replay feature switch.
It copies code only; no model call or submission occurs in the browser.

The snippet uses `sf.chat.completions.create(model=sf.Url4(recipe), messages=...)` and
prints `reply.choices[0].message.content`. A comment points to installation and existing
client setup docs. The question is an editable example. No endpoint, credentials, provider
or model overrides are added. Model calls may incur costs.

The SDK already extracts the top-level Candidate binding from an evaluation URL4. Use
that public behavior instead of parsing recipes in JavaScript or adding an API field.
The SDK rejects evaluation recipes without a Candidate before sending a chat request;
unsupported recipe capabilities retain their SDK errors. Captured runs use the model,
not the recorded benchmark answers.

Serialize the entire recipe as one Python string literal; submission-controlled text must
never become executable code. Keep the builder shared for OME-2030's future model page.

Out of scope: Colab notebooks/account setup, new SDK or Engine behavior, model-card UI,
new recipe storage, automatic execution, and automatic publishing. OME-2083 remains open
for its Colab destinations after this increment.

## Owner-requested preview refinement

Use three consistent action sections: Replay eval, Run model, and Use a coding agent.
Each available action shows a compact excerpt with an expandable full preview of the
exact clipboard payload. Keep the copy control beside its heading, with explicit
Copy replay code / Copy model code / Copy prompt labels. Explain where to paste the
content and that copying does not execute it. Unavailable replay keeps its reason and
disabled control, without a misleading preview. Preserve cost and confirmation wording,
responsive layout, keyboard access, and clipboard fallback.

## Compact mixed layout

The owner requested a compact layout closer to the original: three stacked action rows
with labels/descriptions on the left and copy buttons on the right. Use a slightly wider
popup on desktop, with one-line expandable previews beneath each row. Remove the intro
paragraph and combine setup/raw-copy links in one footer row. Keep full previews, cost
labels, disabled replay and clipboard behavior. Do not use three side-by-side columns.

## Final preview simplification

The owner found the truncated inline snippets visually confusing. Collapsed controls now
say Preview Python or Preview prompt, without any partial code or prompt text. Expanding
still shows the exact full copied payload; keep the compact layout and 44px targets.

# Run model → Copy Python

Owner approved implementation under OME-2083 on 4 December 2026. Extend the existing
3b Run-menu grid: Replay eval first, Run model second, coding-agent section below.

Run model says **Your questions · may incur costs**. Its Copy Python button shares the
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

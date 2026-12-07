# OME-2074 — Readable initial leaderboard HTML

The homepage and public board pages must contain usable benchmark content before scripts execute. No data cache, new runtime dependencies, authentication changes or database schema changes.

## Homepage

Serve the current compact catalogue at `/` and `/index.html`. Render up to nine scored cards, ordered with fusion-leading boards first and alphabetically within each group. Render remaining public benchmarks (including unscored ones) inside a noscript continuation so every board is discoverable without JavaScript. Existing interactive search, session Has scores preference and Show more behavior remain authoritative after enhancement. Database unavailability leaves the public landing shell available and the existing client error handling able to retry.

## Board

Keep existing canonical URLs, metadata and private/unknown-board behavior. Reuse the public leaderboard response (top 50, selected revision), serialize through its public field serializers, and render readable ranked rows including eligible imported references, score, cost, providers, author attribution and date. Preserve sub-cent cost precision and the partial-grading note. Show the selected revision explicitly. Imported references must remain distinguishable and retain comparison context. Unknown revision links receive a readable latest-results link; JavaScript retains its current recovery behavior. No private board metadata, participant results or bootstrap payload may appear in server HTML.

## Enhancement and safety

Embed inert JSON for exact API paths, escaped against script termination. The shared fetch helper consumes each matching initial response once, then subsequent reads use the network normally. This is request-local initial data, never a cache. Rendered data and JSON share the same response snapshot; no new await after its visibility check. Do not fetch a complete catalogue once per card. Existing tab-picker, revision-list and frontier reads remain separate enhancements.

All HTML data is escaped and external URLs allow only HTTP(S). Data-bearing responses use no-store. Preserve existing static-file behavior for bare benchmark.html and non-data assets. The metadata catalogue read on board pages remains in this first change; eliminating it is not required for removal of the client request waterfall.

## Verification

Structural HTML and JSON tests cover populated/empty/private/unknown/revision pages, imports, escaping and freshness. Client tests verify one-use exact-path initial data and network fallback. Browser tests disable JavaScript, exercise enhancement and count initial requests; desktop/mobile previews cover both themes. Compare before/after with fixed data and controlled request latency, reporting the initial-response tradeoff honestly.

## Review clarifications

If Latest changes between HTML generation and script startup, the selector, table and
frontier must remain in the same revision. Pin initial frontier reads to the embedded
revision and reconcile against the revision list, fetching the newly selected revision
when necessary. Normal loads still avoid a duplicate table request. Explicit revision
links remain pinned.

An empty revision query means Latest. An unlisted revision, including an overlong value,
still gets HTML with a latest-results link and the existing JavaScript recovery. Read the
first revision query value, consistently with URLSearchParams. Embedded API keys use the
same encoding as encodeURIComponent for both the benchmark id and revision.

A public benchmark whose ID cannot form a board URL must not break the homepage.
Omit dot-segment IDs (`.` and `..`) from initial HTML before selecting the first nine
cards, including the noscript continuation. Preserve the summary API/bootstrap payload.

Initial board data must match actual API JSON serialization, including nonfinite
stored scores normalized to null. Such values must not break the HTML page. Keep
existing imported eligibility and browser ordering/display for null community scores.

Author rendering must tolerate historical metadata accepted before strict write
validation. Match the browser: link only string HTTP(S) websites without credentials;
use a non-empty string full name or fall back to the published author name.

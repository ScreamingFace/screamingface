# OME-2048 — Run-history names containing slashes

The portal encodes recipe names, but ASGI decodes URLs before matching routes: a slash
cannot match the existing single-segment recipe parameter. A greedy path parameter would
also overlap the existing external-results/{baseline_id}/history endpoint.

Add GET /v1/leaderboard/{benchmark_id}/history?spec_id=<encoded name>, implemented by the
existing handler, and point spec.js at it. Existing spec.html page links stay unchanged,
as does the legacy single-segment history API. No extra decoding, storage change or
migration is needed. The query accepts the exact name even if it resembles another route.

Acceptance: the reported OpenRouter name returns its stored history; spaces, parentheses,
Unicode, repeated slashes, literal percent escapes and reserved URL characters survive
exactly. Public missing recipes remain empty, missing boards remain 404, limits retain
their validation/clamping, and private rows remain visible only to their owner. Legacy
history and external-result history responses keep their contracts.

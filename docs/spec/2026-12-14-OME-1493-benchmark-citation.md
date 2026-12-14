# OME-1493 — Citation preview and copy

The user authorized the citation slice on 14 December, including showing citations
on historical revisions clearly labelled as current. This is not completion of the
larger provenance/sidebar/catalogue ticket.

## Behavior

Use the existing Sources fold when present; otherwise add a compact Sources fold
beneath the benchmark description. Label the citation "Current benchmark citation"
on every revision. A collapsed "Preview BibTeX" disclosure opens the exact text in
a bounded-height, scrollable area. Copy BibTeX copies the complete original text,
including whitespace, without opening the preview. Reuse existing clipboard
success/failure feedback. On failure, leave the preview available for manual copy.

No blank controls: missing, whitespace-only or non-string citation produces no
citation panel. Existing Sources links remain. Safely render supplied content as
text; do not parse or reformat bibliographic entries or claim their accuracy.

Initial server HTML includes a readable native disclosure; the copy button is
added only when JavaScript is active. JavaScript replaces the fallback and mounts
one panel in the existing Sources fold, without duplicating citation text.

## Constraints and acceptance

- No API, schema, ingestion, ranking, saturation or catalogue change.
- No new library or per-board requests; use the existing benchmark response.
- Keyboard, touch, desktop/mobile and both themes supported.
- Long text stays within a bounded preview but is copied in full.
- Revision switches and failures clear stale citation content alongside board data.
- Private pages keep their existing public-data boundary.
- User sees a local preview using real public benchmark data before PR publication.

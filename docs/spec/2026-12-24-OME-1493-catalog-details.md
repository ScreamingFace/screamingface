# Conditional facts on benchmark cards

The board-page metadata portion of OME-1493 shipped in #2469. The remaining
catalogue change lets a researcher see exam size and the stored saturation verdict
while browsing, without opening every board.

## Behavior

- Add `case_count` and `saturation` to the shared compact summary used by
  `/v1/benchmarks/summary`, `/v1/homepage` and initial homepage HTML.
- Counts come from the current registered Benchmark, never a submission or historical
  revision. Only a positive integer is usable; absent/invalid values become null.
- Pass through only `open` and `saturated`; unknown, absent and future words become
  null for this display contract. Do not derive a verdict from the best score.
- Place one quiet, wrapping facts row after the description and before the existing
  best-score footer: e.g. `1,319 cases` and a neutral `Saturated` badge. Use `1 case`
  for singular. Both fields are independent; omit the container if neither is usable.
- Match the board-page wording (`Open`, `Saturated`). These are the current stored
  benchmark verdicts, not claims about the visitor's model or a newly computed score.
- Server HTML and enhanced cards render equivalent facts. Old responses missing the
  optional fields remain usable. All text is escaped/inserted as text nodes.

## Boundaries

No changes to score eligibility, fusion ordering, Has scores, search, nine-card
paging, holder attribution, SDK discovery, full board APIs, Engine data, or caches.
Select the two already stored columns in the existing query; no N+1 reads or migrations.
Taxonomy, overview seeding, reference-data curation and Colab remain separate tickets.

## Validation

Integration tests on SQLite and PostgreSQL cover wire values, refresh, sparse data,
public visibility and constant query count. Structural HTML/DOM tests cover complete,
partial, absent and invalid values, singular/plural and safe rendering. Local preview
checks cover desktop/mobile, both themes, filtering/paging and JavaScript disabled.

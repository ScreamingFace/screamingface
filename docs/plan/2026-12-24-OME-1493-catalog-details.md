# Implementation plan

1. Add failing tests in new catalogue-details Python and Node files. The existing
   exact summary-key assertion needs the two new fields; request approval before
   editing it and record a byte-pinned test-change manifest if approved.
2. Select case_count/saturation in catalog_rows. Add optional, fail-soft summary
   fields so malformed optional metadata cannot take down the catalogue.
3. Add conditional facts to the existing JS card and Python HTML renderer, using
   shared CSS classes and neutral design-system tokens. No new JS module or request.
4. Register the Node test in the card/CI and Python tests in the PostgreSQL CI lane.
5. Run required gates and CodeGraph caller/data-path review. Correct verified issues
   within scope, then verify the local preview at desktop/mobile in both themes.
6. Record evidence, commit and open a draft PR against main under the existing
   OME-1493 ticket. Do not merge without a subsequent user instruction.

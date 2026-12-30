# Implementation plan

1. Update approved draft contract tests first; show failures for the three-state indicator.
   Retain privacy, eligibility and query-count coverage.
2. Replace summary saturation with score_status; select the registered revision in the
   existing query. Derive status from the eligible community score and Engine scope.
3. Render a neutral, always-present badge and tooltip in JS and server HTML.
4. Run scoreboard/repository gates and CodeGraph caller/data-path review.
5. Refresh public-data preview with production board links; check desktop/mobile, both
   themes and no-JS. Record production status counts and examples.
6. Update existing draft PR #2494 and documentation. Do not merge.

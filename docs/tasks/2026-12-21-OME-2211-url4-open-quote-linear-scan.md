---
id: OME-2211
linear_url: https://linear.app/openmined/issue/OME-2211/eliminate-quadratic-unterminated-quote-rescanning-in-packagesurl4
status: In Progress
type: task
priority: high
labels: [url4-engine, autonomous, agentic]
parent: OME-1306
created: 2026-12-21
closed:
---

# Eliminate quadratic unterminated-quote rescanning in packages/url4 scanners

Eliminate quadratic (`O(n^2)`) rescanning after an unterminated single quote across
`packages/url4` scanners (`packages/url4/src/url4/core/_scan.py` and
`packages/url4/src/url4/dag/_remote_walk.py`):

- Maintain per-scan local open-quote state in `iter_top_level`, `balanced_braces`, `balanced_body`,
  `find_unquoted`, and `iter_non_string_chars` so interleaved independent scans remain linear in
  combined work.
- Maintain a `threading.local` open-tail record for `skip_quoted` multi-call loops
  (`grammar._parse_bare`, `render._braces_end`, `_splitters._depth0_opener`) without cross-thread
  contention.
- Update `_remote_walk._unquoted` to stop `_QUOTE_RUN` matching on the first failed quote run.
- Preserve 100% existing URL4 grammar, AST, DAG, valid-prose (such as apostrophes like `don't`),
  malformed-input, and public API/surface behavior with zero modifications to existing tests.
- Append deterministic unit and regression coverage in
  `packages/url4/tests/unit/test_scan_open_quote_tail.py` and
  `packages/url4/tests/regressions/test_open_quote_linear_time.py`.

Plan: `docs/plan/2026-11-16-router-recipe-extension.md` section 10.
Ledger: `docs/work/2026-12-21-url4-open-quote-linear-scan.md`.
Branch: `OME-2211-url4-open-quote-linear-scan`.

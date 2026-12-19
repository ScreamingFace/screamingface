---
id: OME-2206
linear_url: https://linear.app/openmined/issue/OME-2206/add-sdk-c15-stored-recipe-reader-seam-and-shared-router-carrier
status: In Progress
type: task
priority: high
labels: [client-sf, autonomous, agentic]
parent: OME-1306
created: 2026-12-19
closed:
---

# Add SDK C15 stored-Recipe reader seam and shared Router carrier encoder

Add the offline SDK C15 stored-Recipe reader seam and shared private original-carrier encoder in
`packages/screamingface` ahead of public writer exposure:

- Add `_evaluation/router_carrier.py` (`carrier_text`, `reference_envelope`, `reference_carrier`)
  and reuse `carrier_text` from `_evaluation/router_compile.py` to escape literal `$` (`\u0024`)
  and DEL (`\x7f` -> `\u007f`) without mutating canonical C3 definition `D`, rejecting lone
  surrogates and enforcing the `65,536` UTF-8 byte cap.
- Add `_evaluation/router_stored.py` (`stored_envelope`, `with_reference_carriers`) and wire a
  private `router_definitions=()` keyword through `url4.py` (`_decode_candidate`, `_router_rules`,
  `_recompiles`), `_evaluation/router_topology.py` (`checked_router`), and `_evaluation/url4.py`
  (`_replayed_url4`) enforcing C15 rules 4 and 6.
- Validate stored definition rows, single root ADMIT binding, row revision alignment, raw
  canonical C3 SHA-256 digest, exact 6+3 closed JSON carrier equality (rejecting reordered keys
  and same-`R` inline substitution), and bounded rebuilt inline carrier `R` (`<= 65,536` bytes).
- Recompile rebuilt `Router` recipes against the stored reference carrier while preserving
  stored reference URL4 on replay.
- Keep existing callers un-wired, bare URL4 decode/replay failing closed on prepared references,
  no public API additions, and `accounting.py` / `router_reference.py` unchanged.
- Add unit tests in `tests/test_router_carrier_encoder.py` and
  `tests/test_router_stored_recipe_reader.py`.

Spec: `docs/spec/2026-11-16-router-recipe-extension/` C3, C9, C15.
Plan: `docs/plan/2026-11-16-router-recipe-extension.md` section 10.
Ledger: `docs/work/2026-12-19-sdk-router-stored-recipe-reader.md`.
Branch: `OME-2206-sdk-router-stored-recipe-reader`.

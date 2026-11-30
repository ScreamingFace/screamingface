---
ticket: OME-2068
stack: url4
status: in_progress
started: 2026-11-29
finished:
---

# url4-execution-carriers — no-I/O executable-carrier inspection with provenance

## Intent

Add a pure, synchronous, zero-I/O executable-carrier inspector in public submodule
`url4.dag.execution_carriers` supporting the merged definition-static contract (C9). Given a URL4
expression (or AST) and an optional caller-supplied closed set of nested evaluator route paths, the
inspector performs abstract evaluation over URL4's own compiler, sibling scoping, one-pass `$`
substitution, local call-context classification, deferred groups, and iteration body/intent/reducer
rules. It reports `StaticCall`, `DynamicCall`, `MalformedCarrier`, and `InertText` entries with
exact provenance, source order, and multiplicity without executing any I/O, enforcing Router policy,
or globally refusing dynamic URL4.

## Planned changes

- `packages/url4/src/url4/dag/execution_carriers.py` (new public submodule, <= 350 lines)
- `packages/url4/tests/unit/test_execution_carriers.py` (new, <= 450 lines)
- `docs/work/2026-11-29-url4-execution-carriers.md` (this ledger)

## Test plan

- RED first against `url4.dag.execution_carriers` (`inspect_execution_carriers`,
  `ExecutionCarrierReport`, `CarrierProvenance`, `StaticCall`, `DynamicCall`, `MalformedCarrier`,
  `InertText`).
- Public API & runtime substitution parity: static bindings, positional `$N`, sibling visibility
  (later siblings hidden), one-pass `$$` collapse, JSON-blob escaping, field-path traversal,
  `has_raw_dollar` / `raw_intent` preservation (`$name`, unbound `$name`, `$$`, `\u0024`),
  verbatim code-pointer intents, bare relative fetches, and `CodeCallNode` static/dynamic pointers,
  cross-checked against `url4.dag.run()` on a recording `IOLayer`.
- Full carrier closure & provenance: root, deferred groups (`LazyExprNode`), local call contexts
  (source-list vs prose vs `@` holdings), iteration collection/body/intent/reducer (relative call
  reducer, code reducer, non-call prose reducer, malformed reducer), nested evaluator recursion via
  caller-supplied closed `evaluator_routes`, and remote-node exclusion.
- Source order, multiplicity & alias identity: repeated literal calls preserve multiplicity and
  order; shared DAG bindings execute once; repeated evaluator calls to one static alias scan the
  bound carrier text once while preserving outer call multiplicity; distinct literal nested
  evaluator calls scan each site; nested evaluator cycles terminate safely; unreachable/empty
  iterations still inspect declarations once without row multiplication.
- Dynamic classification with zero I/O: fetched values, local call outputs, remote fetches,
  blob refs, holdings, `$item`/`$index`, `$current`, and `dynamic_env` classify as `DynamicCall`
  (preserving static path/params when known, or `path=None` for dynamic paths) with zero I/O and
  no global refusal (Router-free dynamic compatibility).
- Process output: keep source and computed-intent dependencies visible, but never resolve the
  process hook during inspection. A downstream evaluator sees different intents under the default
  and custom hooks; inspection reports it as dynamic in either case. Use a recording I/O layer
  for both runtime controls and never evaluate the generated nested expression.
- Custom lowering: a registry-provided built-in subclass must never run its resolver. Prove both
  that a dependency-free subclass stays dynamic and that its declared call dependency is visited.
  Also report each non-built-in node as a path-free dynamic carrier. Check a same-name subclass
  of a call node: the built-in-looking name and fields must not turn it into a static route.
- Malformed ownership & inert prose: malformed root returns `root_malformed=True` with zero calls
  and does not raise; malformed deferred/iteration/nested carriers record `MalformedCarrier` without
  hiding siblings; inert quoted parenthesized text, prose contexts, holdings contexts, and
  non-evaluator intents never yield spurious calls.

## Acceptance

- `StaticCall`, `DynamicCall`, `MalformedCarrier`, `InertText`, `CarrierProvenance`,
  `ExecutionCarrierReport`, and `inspect_execution_carriers` exposed from public submodule
  `url4.dag.execution_carriers`.
- All carrier kinds, provenance, source order, multiplicity, alias deduplication, dynamic zero-I/O
  classification, malformed ownership, inert prose, and Router-free dynamic compatibility verified.
- New source <= 350 lines, new test <= 450 lines, zero Engine imports/policy, zero `# noqa` or
  `# type: ignore` suppressions, zero prior-test edits.
- Python 3.12 and 3.13 URL4 stack gates (`ruff`, `format`, `pyright`, `pytest --cov=url4 >= 95%`,
  layering, import isolation, hygiene ratchets, module size, suppressions) and `repo` gates all
  green.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:**
  - `packages/url4/src/url4/dag/execution_carriers.py` (350 lines, 99% statement coverage)
  - `packages/url4/tests/unit/test_execution_carriers.py` (450 lines, 29 tests including
    the default/custom process-hook and registry-subclass regressions)
  - `docs/work/2026-11-29-url4-execution-carriers.md` (this ledger)
- **Commits:** none (uncommitted candidate on `OME-2068-url4-executable-carriers`, base `92c5116c2`)
- **Regression:** the default hook handed `/eval` `make\n\nsource`, and the custom hook handed
  it a different URL4 expression. The previous inspector reported the default text as static
  (1 failed, 25 passed). Now both process outputs are dynamic; the `/seed` source and `/prompt`
  computed-intent calls are still inspected in order. The regression uses only recording I/O.
- **Custom-node regression:** on both versions the old code called a custom struct resolver once
  during inspection (1 failed, 26 passed). The corrected scanner calls it zero times, reports
  the dependent evaluator as `dynamic_intent`, and still visits the subclass's declared call
  dependency. Built-in handlers also require exact type identity, not just a class name. The
  registry's lowering code remains trusted; the scanner does not run custom node resolvers.
- **Subclass carrier reporting:** every non-built-in node now contributes exactly one path-free
  `DynamicCall` after its declared dependencies, without executing `resolve`. A matching class or
  module name is not a built-in identity. The previous source misses these entries (3 failed,
  26 passed on both versions); the candidate preserves all 27 cases and adds two registry cases.
  An offline graph matrix verified six built-in parent classes and an unknown node, each with two
  names, a shared reference, zero resolver calls and no I/O.
- **Gates:** CPython 3.12.9 and 3.13.11: 55 focused tests (including layering, import isolation
  and hygiene); Ruff, format, Pyright, module-size and suppression checks passed. Full URL4 suite:
  3,663 passed and 17 xfailed on each version with 98.92% coverage on both. The URL4
  gate commands were run directly under the two pinned interpreters. Repo gate runner passed on
  both versions, including append-only verification against HEAD.
- **Deviations:** Kept `url4.dag.execution_carriers` as a public submodule rather than extending
  `url4.dag.__all__`, preserving the pinned H2 export count in
  `packages/url4/tests/unit/test_hygiene_ratchets.py` without editing any prior test or adding a
  test-change approval manifest.
- **Process expectations:** all 25 existing candidate test cases remain. In two cases, the `/ep`
  assertion now requires `dynamic_intent` because the value comes from a process hook. The
  static dependencies remain asserted. The custom-node follow-up keeps all 26 existing cases and
  compacts equivalent assertions and layout to add one new case within the line cap.

---
ticket: OME-2056   # Engine; sibling OME-2057 (Client SDK) lands in the same lockstep PR
stack: screamingface-engine, screamingface   # one lockstep reader change on both sides (C15)
status: done
started: 2026-11-27
finished: 2026-11-28
---

# router-result-readers — lockstep readers for stored Router records and definition snapshots (C15, first reader PR)

## Intent

Add the reader side of C15 (`docs/spec/2026-11-16-router-recipe-extension/contracts.md`, C15),
before any writer exists:
- **The completed C5 record on an operation.** A stored operation may carry the completed
  `screamingface.router-decision.v1` record under `router`, the way it carries the E4c Gate
  record under `decision`.
- **The definition snapshot on a result.** A Candidate result may carry `router_definitions`:
  the prepared Router definitions as binding-sorted `{binding, revision, definition}` rows.
- **The JOIN binding.** `router_N` becomes an attributed operation binding on both sides, through
  the shared binding fixture. `router_N_admit`, `_decide`, `_block`, `_classify` and `_open` stay
  non-operations.

Both readers accept the same synthetic records and refuse the same malformed ones. A Router
abstention at the root marks the Case abstained. Results without a Router stay byte-identical.
This unit adds no writer, no live output, no saved-result persistence, no public SDK surface and
no capability activation.

## Planned changes

Product:
- `apps/screamingface-engine/src/screamingface_engine/benchmarks/contract.py`:
  - `OperationOutput.router`, the completed C5 record, omitted when absent and read by the
    record's own strict reader;
  - strict JSON (no repeated key, no non-finite value) for a Candidate Invocation that names a
    Router; other envelopes decode as before;
  - `CandidateResult.router_definitions`, omitted when absent.
- `apps/screamingface-engine/src/screamingface_engine/benchmarks/operation_outputs.py`:
  - `_BINDING` adds `router`;
  - the final-reference reader follows a root `$router_N_block` to its JOIN;
  - a Router whose `status` is `abstained` marks its final operation abstained, with its reason.

  The attribution walk (`_scope_sources`, `_gated_scopes`, `_attributed`) is unchanged; gathering
  Router operations is a writer change.
- `packages/screamingface/src/screamingface/_operation_bindings.py`: the binding body adds
  `router`. `FINAL_BINDING` is unchanged.
- `packages/screamingface/src/screamingface/_evaluation/router_records.py` (new, private): a
  dependency-free reader for the completed C5 record.
- Definition snapshot readers (C2 `D`, C3 revision, C15 rows), placement owner-approved on
  2026-11-27:
  - `apps/screamingface-engine/src/screamingface_engine/router_definition.py` (new shared leaf):
    the C2 `D` model, C3 `canonical` and `definition_revision`, the C16 bounds and `field_rule`,
    moved verbatim from `world/router_spec.py`, plus the C15 row readers
    `parse_definition_rows` (raw JSON text) and `read_definition_rows` (decoded value). WHY: the
    result contract in `benchmarks/` may not import `world/`.
  - `apps/screamingface-engine/src/screamingface_engine/world/router_spec.py`: a pure move. It
    re-exports the moved names, its `__all__` keeps the same 31 names, and no importer changes.
  - `packages/screamingface/src/screamingface/_evaluation/router_definitions.py` (new, private):
    the C2, C3 and C15 reader, standard library only.
  - `packages/screamingface/src/screamingface/_evaluation/router_fields.py` (new, private,
    owner-approved on 2026-11-27): the strict field checks and strict JSON decoding that both
    SDK Router readers share, so each file stays under 450 lines.

New tests:
- `apps/screamingface-engine/tests/unit/test_router_result_reader.py`;
- `packages/screamingface/tests/test_router_result_reader.py`;
- `apps/screamingface-engine/tests/unit/data/combine_contract/router_record_cases.json` (new
  shared test fixture, owner-approved on 2026-11-27): one parity table that both new tests read.

Prior test fixture, owner-approved on 2026-11-28:
`apps/screamingface-engine/tests/unit/data/combine_contract/binding_names.json`, blob
`226c5a61e17332f57a6c38fc182864e04e499fbd` to `f7b5ea961eebdeaea5dd63bcd0dcd234baa769bf`.
- The pattern adds the one-based ASCII Router alternative `router_[1-9][0-9]*`. The older
  alternatives are unchanged.
- `accept` adds `router_7` and `router_10`.
- `reject` adds `router_7_admit`, `router_7_decide`, `router_7_block`, `router_0`, `router_01`,
  `router_+1`, `router_ 7` and two non-ASCII digits.
- No existing entry changes.

No dependency, lock, writer, public SDK surface or other prior path changes.

Additional reader corrections, in the same paths:
- SDK `router_fields.py`: a JSON integer too large for a float is refused as no finite number,
  never raised as an `OverflowError`.
- SDK reader test: the shared fixture is read only when the Engine app is present. In an
  installed-wheel run only the shared-table tests skip; a present app with a missing or empty
  table fails.
- Record-to-row identity on both readers. When rows are present, a retained C5 record with a
  revision, whose binding has a row, must carry that row's revision.
  - Engine: `CandidateResult` collects the records of every Case and Attempt operation and calls
    `check_record_revisions` in `router_definition.py`.
  - SDK: a private `check_record_revisions` in `router_definitions.py`, called later by the
    saved-result reader.
  - Not compared: a record with no row (an inline Router keeps `D` in the url4), a row with no
    record (a prepared Router that did not run) and a record with a null revision (an input or
    admit failure). Checking which Routers are prepared needs the url4 intent reader and belongs
    to the rebuild.
- Shared fixture: huge-integer rows, more two-sided regex rows and an `identity` table. The
  comment no longer implies that the listed regex differences are complete.
- Router binding grammar, both sides. The Router alternative becomes the Router vocabulary's
  one-based ASCII `router_[1-9][0-9]*` instead of `router_\d+`; Python's `\d` also matches
  non-ASCII digits. The older alternatives keep their grammar.
  - Engine `operation_outputs.py`: `_BINDING`, and the Router part of `_FINAL_BLOCK`.
  - SDK `_operation_bindings.py`: the binding body.
  - Prior test fixture `binding_names.json`: the approved blob above carries this pattern, and
    its new rows pin both ends.

Quorum and reference corrections:
- C5 synthesis presence, both readers. A selected subset carries a synthesis exactly when its
  quorum was met (`answered >= floor`). With no synthesis, the quorum was not met and the record
  failed at `synthesize`.
  - Engine `router_decision.py` (a prior product path, owner-approved on 2026-11-28): the C5
    validator that the Router JOIN and the stored-result reader share, so the rule has one owner.
  - SDK `router_records.py`: the same rule.
  - Shared fixture: rows for a met quorum with an answered, abstained or failed synthesis, a met
    quorum at its floor, an unmet quorum, and the malformed combinations of each.
- Router reference boundary, SDK test only. url4 reads `$name` as an ASCII identifier, so
  `$router_1` followed by a non-ASCII character references `router_1` and the character is
  literal text. The readers keep that boundary; no product grammar changes. A test pins it
  against url4's own reference finder, the SDK operation reference and the SDK url4 reader.
  Zero, leading-zero and leading non-ASCII forms name no Router.
- Installed-wheel run: every SDK reader test that reads the shared fixture already carries the
  Engine-app guard, so no change is needed; the run is checked again.

Literal-dollar correction:
- Literal-dollar escape in SDK dependency extraction. url4 reads `$$` as one literal dollar,
  left to right, before it reads a reference. So `$$router_7` and `x$$router_7` reference
  nothing, and `$$$router_7` references `router_7`. The SDK call reader read `$router_7` from
  the second dollar and added a false dependency; older operations had the same gap.
  - SDK `url4.py` (a prior product path, owner-approved on 2026-11-28): the reference scanner
    takes url4's escape first, and both dependency readers (a call's context and a quorum
    panel's member slots) drop it. Reference names, the ASCII end and text order are unchanged.

ASCII-reference and raw-decoding corrections:
- ASCII references in SDK dependency extraction. url4 reads every `$name` as an ASCII
  identifier. The SDK scanner still read the older alternatives' `\d+` as any Unicode digit, so
  `$model_1` followed by an Arabic digit named `model_1` plus that digit, and `$model_` followed
  by one named an operation that url4 never sees.
  - SDK `url4.py`: the reference scanner is ASCII, so every operation, panel and Gate block
    reference ends where url4 ends its name. The operation-binding pattern keeps its grammar;
    only the scanner changes.
- Path-aware strict decoding (Engine). The Candidate Invocation decoder turned strict whenever
  a key named `router` appeared at any depth. A legacy envelope whose authored map names
  `router` (a declared signal, say) therefore lost its legacy decoding.
  - Engine `contract.py`: strict decoding starts only when an operation record carries a
    `router` field, in any copy of the operations list or of the operation.
- Installed wheel: checked again across the whole SDK suite with the Engine app absent. Every
  test that reads the shared fixture is guarded, so no change is needed.

## Test plan

Each new case is written first and must fail first.

- **Binding parity.**
  - Both sides accept `router_7` and refuse `router_7_admit`, `_decide`, `_block`, `_classify`
    and `_open`, as well as prefix and suffix impostors.
  - A reference ends at a word boundary.
  - The Engine literal stays discoverable by the unchanged conformance test.
- **Root abstention.**
  - A synthetic root `$router_7_block` whose JOIN record abstained marks the Case abstained. This
    covers both a `no_selection` outcome and an abstained synthesis.
  - None of these is marked abstained:
    - an answered record, including one with an empty output;
    - a failed record;
    - an unattributed or unknown terminal;
    - a sibling Router's abstention;
    - a root that names the block alone.
  - The JOIN record is not a provider call.
- **Completed C5 strictness, both sides.**
  - Accepted, from the same literal bytes on both sides: synthetic `selected`, `default`,
    `no_selection` and `failed` records. `classifier_call` is `null` when no classifier ran, and
    unknown attempt counts and cost stay `null`.
  - Refused:
    - a draft schema;
    - a repeated or unknown key at every record level;
    - a non-finite value, and a Boolean posing as a number;
    - an illegal status, outcome or phase combination;
    - a mismatch between the operation ID and the record binding;
    - a malformed index or an unknown reason.
  - The same record is tested on a Case operation and on an Attempt operation.
- **Definition snapshots, both sides.**
  - The C3 golden vectors V1 to V5 recompute.
  - Each row's revision is recomputed from its exact `D`.
  - Refused:
    - a wrong scheme, or altered params or order;
    - duplicate or unsorted bindings;
    - a malformed `D`;
    - reversed rows;
    - a missing key.
  - An absent list reads as no snapshots, and absence is kept on re-export.
- **Shared definition leaf (Engine).**
  - `world.router_spec` re-exports the same objects as `router_definition`, with 31 names.
  - With RE2 unavailable, importing the result contract and the row reader loads no RE2
    operator module. A non-regex row reads, and a regex row fails closed on the missing module.
- **Parity table.** Each row is `[id, base, old, new, verdict]`, run by every reader on both
  sides. A verdict is one of:
  - `accept` or `refuse`: both readers agree;
  - `refuse-raw`: a repeated key in rows, `D`, `params`, `args` or a rule, which only the raw
    readers can see;
  - `refuse-client`: patterns RE2 runs but the stricter SDK check refuses: `[[:alpha:]]`,
    `\Q...\E`, `\x{41}` and `\C`;
  - `refuse-engine`: a pattern whose RE2 program exceeds 5000 instructions.
- **Rows, both sides.**
  - A row is written back byte for byte, keeping an omitted and an explicit `ignore_case`.
  - `["router_10", "router_2"]` is accepted. Reversed order, a repeated binding, `[]`, `null`
    and 257 rows are refused; 256 rows are accepted.
  - A `D` of exactly 64 KiB of canonical JSON is accepted, and one byte more is refused.
  - A refusal never echoes a `params` key, an `args` key or a pattern.
  - The vote synthesizer refuses a text `normalize` and an empty step `op`.
- **Legacy identity.** Envelopes and results without a Router keep their bytes and their decoding.
- **SDK base wheel.** The private readers import no Pydantic, Tortoise or LiteLLM.
- **Additional boundary cases, both sides unless noted.**
  - Huge integers: a score or cost of ±(2**1024 − 2**970), the smallest integer a float rounds to
    infinity, is refused; one less is accepted as a cost.
  - Installed wheel (SDK): with no Engine app, the module collects, the SDK-only tests pass and
    the shared-table tests skip.
  - Identity table:
    - refused: a stale record revision, and two rows whose definitions are swapped;
    - accepted: one revision each, a record with no row, a row with no record, and a failed
      admission with no revision.
    - The Engine runs each row on Case operations and on Attempt operations.
  - Regex rows:
    - `refuse-engine`: `\Z`, a comment group, `\N{...}`, `\U0000hhhh`, `(?u)` and `(?u:...)`;
    - `refuse-client`: `(?U)` and `(?<name>...)`.
  - Router grammar:
    - Both sides accept `router_10`.
    - Both sides refuse `router_0`, `router_01`, `router_+1`, `router_ 7`, a leading non-ASCII
      digit and a trailing non-ASCII digit.
    - The Engine block reader agrees on `<name>_block`, and so do the SDK topology and
      reference readers.
    - A probe checks that every name not starting with `router` gets the same answer as under the
      older pattern.
  - Synthesis presence (shared rows):
    - a met quorum with an answered, abstained or failed synthesis is accepted, and so is one
      met at its floor;
    - a met quorum with no synthesis is refused, at its floor too;
    - an unmet quorum with no synthesis, failed at `synthesize`, is accepted; with a
      synthesis, an answer, an abstention or another phase it is refused.
  - Reference boundary (SDK): `$router_1` followed by an Arabic, fullwidth, combining or
    accented character names `router_1` in url4's finder and both SDK readers; `$router_0`,
    `$router_01` and a leading non-ASCII digit name nothing.
  - Literal dollars (SDK), through the call reader: `$$router_7`, `x$$router_7` and
    `$$$$router_7` name nothing; `$$$router_7` names `router_7`; a mixed context keeps its
    text order; each set equals url4's own reference finder. A quorum panel's member slot
    drops an escaped member the same way.
  - ASCII references (SDK): an operation, panel or Gate block name followed by an Arabic or
    fullwidth digit ends before it, and a number that starts with one names nothing, after an
    escape or a triple dollar too. A mixed context keeps its text order, and each set equals
    url4's own reference finder. The call reader and a panel's member slot read the same names.
  - Path-aware strict decoding (Engine): a legacy envelope whose combine step declares a signal
    named `router` keeps last-key-wins decoding. A Router field kept only in a dropped copy
    inside its operation still makes the envelope strict.

## Acceptance

- Both readers accept the same synthetic completed C5 records and definition snapshots, and
  refuse the same malformed ones.
- Only the `router_N` JOIN is an operation. The JOIN is never a provider call.
- Legacy bytes are unchanged.
- The SDK base-wheel smoke stays free of Pydantic, Tortoise and LiteLLM.
- New files are at most 450 lines.
- The Engine and SDK gates pass on Python 3.12 and 3.13, and the repo gates pass.
- Mutation controls are killed.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned, 15 paths on base `61f471f76`.
  - Modified:
    - `benchmarks/contract.py` (1020 lines; 917 at base);
    - `benchmarks/operation_outputs.py` (421);
    - `world/router_spec.py` (a pure move);
    - `binding_names.json` (the approved blob `f7b5ea96`);
    - `_operation_bindings.py`;
    - `router_decision.py` (443 lines; 441 at base);
    - SDK `url4.py` (1109 lines; 1098 at base).
  - New:
    - Engine `router_definition.py` (396 lines);
    - SDK `router_records.py` (449), `router_definitions.py` (291) and `router_fields.py` (198);
    - tests: Engine 449 lines, SDK 449 lines;
    - the shared fixture `router_record_cases.json`: 106 parity rows (19 `accept`, 67 `refuse`,
      7 `refuse-raw`, 7 `refuse-engine`, 6 `refuse-client`) and 6 identity rows.
  - No importer of `world/router_spec.py` changed.
- **Commit:** this ledger ships in the same publication commit as the implementation; the branch
  history and PR record its exact SHA.
- **Gates:**
  - Python 3.13: `run_gates.py screamingface-engine --skip-append-only`,
    `run_gates.py screamingface --skip-append-only` and `run_gates.py repo` are all green.
  - Python 3.12: the same component checks are green.
  - Append-only check: clean for the SDK and the repo. For the Engine it reports only the
    approved `binding_names.json` change.
  - Mutation controls: 99 mutants, 97 killed, 2 equivalent.
    - Engine: 16 on the C5 record and JOIN, 13 on the C15 rows, 5 on record-to-row identity.
    - SDK: 19 on `D` and the rows, 6 on the shared field checks, 7 on the C5 record, 4 on
      record-to-row identity, 2 on huge integers.
    - Binding grammar: 4 Engine and 3 SDK, each widening the Router alternative to any digit or
      a leading zero.
    - Synthesis presence: 4 Engine and 4 SDK. Each lets a met quorum skip its synthesis, an
      unmet quorum run one or answer, or a quorum at its floor count as unmet.
    - Reference boundary: 2 SDK, each making the Router reference end stricter than url4's.
    - Literal-dollar escape: 5 SDK. Each drops url4's escape from the scanner or from one
      dependency reader, keeps the escape's empty name, or lets the escape take one dollar.
    - ASCII references: 1 SDK, the scanner reading Unicode digits again.
    - Path-aware strict decoding: 4 Engine. Three are killed: strictness for a `router` key at
      any depth, only the last copy of `operations` read, and a `router` key anywhere inside an
      operation. The three earlier strictness mutants now target the new condition; one of them
      reads only the kept Router field.
    - Two survivors, both equivalent:
      - One lowers the SDK quorum floor to 0. The quorum-count rule refuses the same records.
      - One drops the any-depth `router` key precheck. An operation's `router` field is such a
        key, so the precheck only saves the second parse.
- **Deviations:**
  - TDD order: the Engine row readers and the SDK definition and field readers were written
    before their tests. The tests and the mutation controls above cover them. Subsequent
    corrections were written test first.
  - Placement: three paths were added to the plan with owner approval: the Engine shared
    `router_definition.py`, the SDK `router_fields.py` and the shared test fixture. The C5
    vectors moved from inline literals into that fixture. A fourth, the prior Engine
    `router_decision.py`, was added with owner approval so the synthesis rule has one owner.
    A fifth, the prior SDK `url4.py`, was added with owner approval so its dependency readers
    honor url4's `$$` escape.
  - `contract.py` was already over 450 lines at base. The Router fields and the record-to-row
    check call stay with the result models they extend; the check itself lives in
    `router_definition.py`.
  - Record-to-row identity is conditional. A record is compared only when it has a revision and
    its binding has a row. Whether every recorded Router was prepared is not checked here; that
    needs the url4 intent reader and belongs to the rebuild.
  - Regex boundary (two-sided, pinned by `refuse-client` and `refuse-engine` rows; not
    exhaustive):
    - the SDK check refuses POSIX classes, `\Q...\E`, `\x{...}`, `\C`, `(?U)` and
      `(?<name>...)`, which RE2 runs;
    - the Engine's RE2 refuses `\Z`, a comment group, `\N{...}`, `\U0000hhhh`, `(?u)` and
      `(?u:...)`, which the SDK check lets through, and only RE2 enforces the 5000-instruction
      program cap.
  - Binding grammar: the Router alternative is one-based ASCII, as the Router vocabulary reads
    it. The older alternatives keep `\d+`, so a binding name check still accepts leading zeros
    and non-ASCII digits as before. The SDK reference scanner that builds on it is ASCII.
  - Binding blast radius: the SDK binding body is shared, so `router_N` is an operation binding
    for every SDK caller of `OPERATION_BINDING`, `OPERATION_REFERENCE` and
    `OPERATION_BINDING_PARAM`, as `_BINDING` is in the Engine. No writer emits a Router yet.
  - The Engine follows a root Router block through a new `_FINAL_BLOCK` pattern instead of
    widening the Gate's `_GATE_BLOCK`.
  - Reference boundary: a Router reference ends where url4 ends its ASCII identifier. The
    boundary test pinned existing behavior, so it passed when written; the two boundary mutants
    show it fails on a stricter end. Since the fourth correction, every operation, panel and
    Gate block reference ends there too, so `$model_1` followed by a non-ASCII digit names
    `model_1`, as url4 reads it.
  - Literal-dollar escape: SDK `url4.py` was already over 450 lines at base. The fix stays in
    the scanner it corrects, with a small helper both dependency readers share; no other
    responsibility moved in. Reference names, the ASCII end and text order are unchanged.
  - Path-aware strict decoding: `contract.py` grows by 25 lines in the decoder it corrects; no
    other responsibility moved in. An envelope with a `router` key anywhere is parsed a second
    time to find an operation's `router` field.
  - Python's `json` reads a lone surrogate. Both readers refuse it at the field level.
  - The Engine and SDK tests sit at 449 lines, and so does SDK `router_records.py`.

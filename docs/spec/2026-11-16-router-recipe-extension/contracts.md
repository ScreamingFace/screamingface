# Contracts: Router Recipe extension

Base `31c1158e8`. Paths are relative to `packages/screamingface/src/screamingface/` (SDK),
`apps/screamingface-engine/src/screamingface_engine/` (Engine) and `apps/aigateway/src/aigateway/`
(Gateway) unless written in full. Design citations are to screamingface-design PR #35 at `3e903bd`,
under `solutions/screamingface/product/`; where this file and the design differ, the design wins and
this file is wrong (overview §7). C7-C9 are in [contracts-replay.md](contracts-replay.md), C13 and
C17 in [contracts-entry.md](contracts-entry.md), C18 and C19 in
[contracts-placement.md](contracts-placement.md).

**Strict records.** Every new record is a closed union. A value matches exactly one variant; every
key that variant lists is present, a key typed `| null` carries `null` for "none", and a key the
variant does not list is absent. A missing or unknown key, a wrong type, a value outside its variant
or a broken invariant is a compatibility error, never an ignored extension.

The implementation cannot delegate those rules to a lax/default decoder. Gateway and Engine
Pydantic boundaries use explicit strict fields, `extra="forbid"`, finite-number validation
(`allow_inf_nan=False` or an equivalent field validator), and discriminator/explicit variant dispatch
that proves exactly one match. Raw JSON readers reject non-standard `NaN`/`Infinity` constants and
every value that becomes non-finite after parsing, including `1e999` and `-1e999`. No numeric contract
field is typed or decoded as `Any` before the finite/type check.
The base SDK has no Pydantic runtime dependency, so its existing dependency-free readers enforce the
same closed/finite rules manually; this extension does not add Pydantic to the base SDK.

## C1 — SDK authored values (Unit 6)

```python
class _RouterCandidate(TypedDict):      # private, not exported; annotation only
    model: Required[str | sf.Model]
    description: NotRequired[str]

sf.ScoringClassifier(classifier: str, *, instructions: str | None = None)
sf.RoutingPolicy(*, match: Literal["best", "exact"])
sf.Router(
    *,
    classifier: sf.ScoringClassifier | sf.LLMClassifier | sf.RegexClassifier,
    policy: sf.RoutingPolicy,
    select: Literal["one", "all"],
    candidates: Mapping[str, _RouterCandidate],
    synthesizer: str | sf.Model | sf.Vote | None = None,
    quorum: int | Literal["all"] | None = None,
    default: str | sf.Model | None = None,
    name: str | None = None,
)
```

Construction makes no I/O, deep-copies and freezes every input, and stores candidates as an ordered
tuple in author order (`client/router-recipes.md:129-133`). Equality, the IR and the revision follow
that order. The TypedDict is static only. The matrix below is the complete runtime check, in this
order: each argument in signature order, then the cross-field rules. Messages follow the SDK form
`"sf.Router quorum= ..."` (`_surface/selectors.py:46-53`). Every row is a Unit 6 test.

| Argument | `TypeError` | `ValueError` |
|---|---|---|
| `ScoringClassifier(classifier)` | Not `str` | Empty after the route validation `sf.Model` applies (`recipe._model_route`, `recipe.py:78`), or a control character |
| `ScoringClassifier(instructions=)` | Not `str` or `None` | Empty, whitespace only, or outside C16 |
| `RoutingPolicy(match=)` | Not `str` | Not `"best"` or `"exact"` |
| `Router(classifier=)` | Not `sf.ScoringClassifier`, `sf.LLMClassifier` or `sf.RegexClassifier` | none |
| `Router(policy=)` | Not `sf.RoutingPolicy` | none |
| `Router(select=)` | Not `str` | Not `"one"` or `"all"` |
| `Router(candidates=)` | Not a `Mapping` | Count outside C16 |
| A candidate key | Not `str` | ScoringClassifier: empty or outside C16, never trimmed, case-folded or normalized; selector source: see cross-field rules |
| A candidate record | Not a `Mapping`; `model` not `str` or `sf.Model` (a Recipe, Router or Fusion included); `description` present and not `str` | Missing `model`; a key other than `model` and `description`; `description` empty or outside C16 |
| `Router(synthesizer=)` | Not `None`, `str`, `sf.Model` or `sf.Vote`; every other step (`Median`, `Mean`, `Rank`, `Filter`, `Concat`, `ArgMax`, `ArgMin`, `First`, `Merge`, `JudgePick`, `Judge`, `Gate`, `Synthesize`), Recipe, Pipeline or Fusion included | `sf.Vote` with `weights=` or `over="benchmark"` |
| `Router(quorum=)` | Not `None`, `str` or `int`; a `bool` (`quorum=True`) | A `str` other than `"all"`; an `int` outside `1..len(candidates)` |
| `Router(default=)` | Not `None`, `str` or `sf.Model` | none |
| A candidate, default or synthesizer Model | none | `optional=True` or an explicit `name=`: the label or role is the identity, and neither field has Router meaning |
| `Router(name=)` | As `sf.Fusion(name=)` | As `sf.Fusion(name=)` |

A `str` candidate, default or synthesizer becomes `sf.Model(str)`, and `sf.Model`'s own errors
propagate unchanged; equal inputs give equal IR. An unnamed Router has the name `router`.
Replacing candidate Models does not change it; it is not derived from candidate labels or routes
(`client/router-recipes.md:138-140`). An explicit name keeps the existing Fusion name rules.

Cross-field rules, all `ValueError`:

| Rule | Refused |
|---|---|
| Dynamic choice (`ScoringClassifier` with `instructions`) | A candidate without `description` (`client/router-recipes.md:151-153`) |
| Fixed labels (`ScoringClassifier` without `instructions`) | A candidate with a `description` key, any value (`client/router-recipes.md:154-158`) |
| Selector source (`LLMClassifier`, `RegexClassifier`) | Candidate keys unequal to the selector's declared label set. `description` is optional per candidate, as the candidate record allows (`client/router-recipes.md:124-125`); it is kept in the definition and report and not sent to the classifier |
| Policy and source | `match="best"` without `ScoringClassifier`; `match="exact"` with `ScoringClassifier`; `match="best", select="all"` (deferred, `engine/router-execution.md:236`) |
| Select shape | `select="one"` with `synthesizer` or `quorum`; `select="all"` without both |

Whether a hosted target accepts text or choice input is decided by classifier metadata, read by the
SDK through the Engine catalog (C17) during preflight and again by Engine ADMIT, never by authored
data. `sf.ScoringClassifier` and `sf.RoutingPolicy` are not Recipes; `sf.Router` is. No
`sf.RouterCandidate` export and no `sf.Classifier` name.

## C2 — Router IR `screamingface.router-spec.v1` (Units 5.2 and 6)

The intent of the Router ADMIT step (C4). The Engine owns validation; the SDK writer is only an author.
A prepared definition (C14) uses the `router-spec-ref.v1` form below; every inline byte stays as
written here.

```text
router-spec.v1 = {"schema": "screamingface.router-spec.v1", "router": <binding>,
                  "revision": "sha256:<64 hex>", "revision_scheme": "router-definition-v1",
                  "calls": Calls, "definition": D}
Calls          = {"classifier": <binding> | null, "candidates": [<binding>, ...],
                  "default": <binding> | null, "synthesizer": <binding> | null}

D              = {"classifier": Classifier, "policy": Policy, "candidates": [Candidate, ...],
                  "default": Model | null, "synthesizer": Synthesizer | null,
                  "quorum": "all" | int | null}
Classifier     = FixedScoring | ChoiceScoring | LlmSelector | RegexSelector
FixedScoring   = {"source": "scoring", "model": <Gateway classifier id>,
                  "contract": "classification-scores-v1", "input": "text"}
ChoiceScoring  = {"source": "scoring", "model": <Gateway classifier id>,
                  "contract": "classification-scores-v1", "input": "choice", "instructions": str}
LlmSelector    = {"source": "llm", "model": Model, "labels": [str, ...], "prompt": str | null,
                  "multi": bool}
RegexSelector  = {"source": "regex", "rules": <RegexClassifier._spec()["rules"]>, "multi": bool}
Candidate      = Plain | Described
Plain          = {"label": str, "model": Model}
Described      = {"label": str, "model": Model, "description": str}
Model          = {"model": <sf.Model.model>, "prompt": str | null, "params": {<name>: str}}
Policy         = {"type": "router-policy", "version": 1, "match": "best" | "exact",
                  "select": "one" | "all"}
               | {"type": "unique-argmax-v1"}
Synthesizer    = {"kind": "model", "model": Model}
               | {"kind": "vote", "extract": PinnedStep | null, "normalize": PinnedStep | null}
PinnedStep     = {"op": str, "args": {<name>: <JSON value>}}      a combine-spec pinned step
```

| Classifier variant | Candidate variant | Design |
|---|---|---|
| `FixedScoring` | every candidate `Plain`; a `FixedScoring` with an `instructions` key, even `null` or `""`, matches no variant | `client/router-recipes.md:154-158` ("fixed IR omits them") |
| `ChoiceScoring` | every candidate `Described`; `instructions` and every `description` non-empty | `client/router-recipes.md:151-153` |
| `LlmSelector`, `RegexSelector` | each candidate `Plain` or `Described`, as authored | `client/router-recipes.md:124-125` |

- `Model.params` is exactly the compiled call's parameters: `dict(resolved_params(model.params))`
  (`_evaluation/policy.py:18-29`), so every value is the string the call sends (`True` gives
  `"true"`, `0.2` gives `"0.2"`). Two authored values that compile to the same call share a revision.
  The `llm` source's `Model` is `LLMClassifier.model`, including its merged `max_tokens`. The `vote`
  record's `extract` and `normalize` are the values `combine_spec_text` (`_evaluation/combine_spec.py`)
  writes for that `sf.Vote`. No record carries a URL, header, credential, code, `optional`, `name` or
  transport option.
- Policy is a closed union with `type` as its discriminator. `router-spec.v1` accepts only
  `router-policy`; a named-profile definition (Unit 5.2) accepts only `unique-argmax-v1`, with
  `default`, `synthesizer` and `quorum` all `null`. Both decode into one internal policy value that
  the pure core (C6) evaluates.
- Named profiles stay in `[routing.profiles.<id>]`. A fixed profile keeps exactly `classifier`,
  `classifier_contract`, `policy` and `branches`, its three labels, and the branch keys `model`
  and `max_tokens`. A dynamic profile adds exactly `revision_scheme = "router-definition-v1"`
  and `instructions`; each `[routing.profiles.<id>.branches.<label>]` adds exactly `description`.
  Both use `classifier_contract = "classification-scores-v1"` and `policy = "unique-argmax-v1"`.
  For dynamic profiles, the branch keys are the whole label set, and table order is candidate
  and choice order. Each `model` names a declared provider-prefixed chat route. `max_tokens` is
  an integer in `1..32768`, not a boolean. Dynamic labels, instructions, descriptions, count and
  normalized size satisfy C16. Missing, extra, mistyped or mixed keys fail world validation
  without a Gateway request. The error names the field and rule, not the value.
- The dynamic form normalizes to `ChoiceScoring` and ordered `Described` candidates. Each Model
  has its canonical Gateway ID, `prompt: null` and exactly the explicit call parameters as
  strings: `max_tokens` and `web_search: "false"`. Before inference, check caller-visible
  classifier details, `choice` capability, the result contract and valid non-null C7 limits
  for the input and choices, plus access and `max_tokens` acceptance for each branch. The Engine
  interprets `web_search: "false"`; preflight does not require Gateway support for it. Send the C7
  choice input to the classifier and the exact original question to the selected Model.
  Fixed profiles keep scalar input and do not begin requiring C7 limits. Both keep the existing
  named-profile wire, mode checks and authorization on actual dispatch.
- `router` and every `Calls` value are compiler bindings, never derived from a raw label. `router` is
  `router_N`, numbered like E4c's `gate_N`; `Calls` names the binding each role's model call carries:
  the LLMClassifier call's `selector_N` (`null` for `scoring` and `regex`; a scoring classify call is
  keyed by `router` itself, C8), each candidate's `model_N` in candidate order, the default's
  `model_N`, and the synthesizer's `synthesis_N` (`null` without one). `router` and `Calls` are not
  in `D`, so they do not change the revision; compile, rebuild and both input carriers keep them
  (`engine/router-execution.md:385`).
- **Definition-static syntax (C9).** The C4 compiler writes each Router ADMIT call at a literal route
  with literal `binding=router_N` and a static intent. The no-raw-`$` rule applies only to that
  `router-spec.v1` or `router-spec-ref.v1` intent, including one inside a nested carrier; a literal
  dollar inside `D` is JSON `\u0024`. Unrelated Router-free text and runtime non-Router values keep
  existing substitution behavior. Route, binding, carrier, Calls, `D` and a definition reference do
  not depend on fetched values, collection rows, provider output or runtime interpolation. Nested
  Router blocks passed through Candidate Invocation,
  corrective member/role, chat or C13 are static text or statically resolvable aliases. The question
  and ordinary operation inputs remain runtime values. This declaration rule does not replace C2's
  one per-occurrence validator at ADMIT.
- Engine ADMIT checks, before any I/O of the occurrence: schema, the variant of every record, C16
  bounds, unique labels, the policy variant and its compatibility with the source, the
  select/default/synthesizer/quorum shape, unique `Calls` bindings, and that `revision` recomputes
  from `D` (C3). For a prepared definition it makes these checks on the rebuilt envelope `R`
  below. The metadata preflight is in C4.
- **Prepared definition (Unit 6, C14).** A prepared Router's ADMIT intent replaces `definition`
  with a typed reference; the other five members keep their meaning above:

  ```text
  router-spec-ref.v1 = {"schema": "screamingface.router-spec-ref.v1", "router": <binding>,
                        "revision": "sha256:<64 hex>", "revision_scheme": "router-definition-v1",
                        "calls": Calls, "definition_ref": DefinitionRef}
  DefinitionRef      = {"contract": "router-input-ref-v1", "kind": "definition",
                        "sha256": "sha256:<64 hex>"}
  ```

  `schema` is the closed discriminator. `router-spec-ref.v1` has exactly these six keys and
  `DefinitionRef` exactly these three, and every `<64 hex>` here is 64 lowercase hexadecimal
  digits. A `definition` key in this form, a `definition_ref` key in `router-spec.v1`, any other
  key and any other `contract` or `kind` match neither form. The form exists only as the literal
  static intent of an ADMIT call (C4, C9): no URL4 resource ref, route or runtime value carries a
  definition reference, and the URL4 grammar does not change. An intent that matches neither form
  names no readable reference, so the executor reads no source for it, and ADMIT refuses it with
  `router_definition_invalid`.
- `definition_ref.sha256` is the SHA-256 of the raw canonical C3 bytes of `D`, the bytes that C14's
  `PUT` stores. It is not the revision. The revision hashes the domain-separated preimage
  `{"scheme": "router-definition-v1", "definition": D}` (C3), so the two digests of one `D` differ,
  neither is derived from the other, and both are checked.
- ADMIT rebuilds the inline envelope `R` from the executor's frozen `D` for its binding (C14) and
  never from the source. `R` has `schema` `screamingface.router-spec.v1`, `"definition": D` in
  place of `definition_ref`, and `router`, `revision`, `revision_scheme` and `calls` copied
  unchanged; it is byte for byte the intent that the inline carrier writes for the same occurrence
  (C3). Before any I/O of the occurrence, ADMIT refuses with `router_definition_invalid` when the
  frozen `D` does not hash to `definition_ref.sha256`, when `R` is over 65,536 UTF-8 bytes (C16), or
  when `R` fails the one C2/C3 codec, including a declared revision that does not recompute from
  `D`. The size check measures the exact bytes of `R`, never the size of `D` plus a constant: the
  wrapper grows with `Calls` and the binding widths.

## C3 — Definition revision `router-definition-v1` (Units 5.2 and 6)

```text
revision = "sha256:" + hex(sha256(canonical(
               {"scheme": "router-definition-v1", "definition": D})))
canonical(v) = json.dumps(v, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                          allow_nan=False).encode()
```

- `D` is the C2 definition. Candidates are a list, so author order is part of the revision; `D`
  holds no object keyed by a label, so key sorting never reorders candidates.
- The preimage is independent of transport. The IR rides in a url4 intent through the SDK's
  `canonical_json` (`ensure_ascii=False`, `$` escaped), and the Engine recomputes the revision from
  the decoded values.
- The author `name`, `router`, `Calls`, the question and the input carrier are not in `D`.
  Classifier, instructions, descriptions, order, every Model's prompt and parameters, policy variant,
  default, synthesizer and quorum are (`engine/routing-inputs.md:109-111`).
- The pilot's legacy profile revision (pilot `world/routing_config.py:175-187`) and
  `RoutedAnswer.revision` bytes do not change. A dynamic-choice named profile uses this scheme with
  `{"type": "unique-argmax-v1"}`; its config states `revision_scheme = "router-definition-v1"`, the
  Engine's routing evidence records it, and the `routed-answer-v1` wire is unchanged, so a v1 reader
  sees only the `sha256:<64 hex>` string.
- The dynamic profile hashes `D` from C2 normalization: branch order, instructions, descriptions
  and bound parameters enter the digest; the profile ID and question do not. V3 tests the
  hash scheme, independent of the profile configuration's parameter mapping. Use a new profile
  ID when changing a binding or classifier template. Deploy compatible readers before distributing
  dynamic configuration; withdraw it and drain its runs before reintroducing old readers.

Golden vectors, shared by Unit 5.2 and Unit 6 tests. `D` (dynamic choice):

```json
{"candidates":[{"description":"Programming questions.","label":"code","model":{"model":"openrouter/openai/gpt-4o-mini","params":{},"prompt":null}},{"description":"Everything else.","label":"general","model":{"model":"openrouter/meta-llama/llama-3.1-70b-instruct","params":{},"prompt":null}}],"classifier":{"contract":"classification-scores-v1","input":"choice","instructions":"Pick the expert for the question.","model":"laya/router","source":"scoring"},"default":null,"policy":{"match":"best","select":"one","type":"router-policy","version":1},"quorum":null,"synthesizer":null}
```

`F` (fixed labels; no `instructions` or `description` key anywhere):

```json
{"candidates":[{"label":"LABEL_0","model":{"model":"openrouter/openai/gpt-4o-mini","params":{},"prompt":null}},{"label":"LABEL_1","model":{"model":"openrouter/meta-llama/llama-3.1-70b-instruct","params":{},"prompt":null}}],"classifier":{"contract":"classification-scores-v1","input":"text","model":"bert/router","source":"scoring"},"default":null,"policy":{"match":"best","select":"one","type":"router-policy","version":1},"quorum":null,"synthesizer":null}
```

| Vector | Definition | Revision |
|---|---|---|
| V1 | `D` | `sha256:25d95f844082f8802647d75bbfcc0cb4452528990df72d92a640ead3b4e98930` |
| V2 | `D`, candidates reversed | `sha256:61273d67ca5ac7ad6711072150f20d21f36662690d2cdfcc8a7d81db870477eb` |
| V3 | `D`, `"policy": {"type": "unique-argmax-v1"}` | `sha256:4817721933b6f2fe964f8fc6f856fe71fc3a211bc48b0b02ded1bc7188a2b208` |
| V4 | `F` | `sha256:c75782a7999e73e1ba8bad72ae16b2083daba323c2d385c9ce9e5f1e357985ae` |
| V5 | `D`, candidate `code` authored as `sf.Model(..., params={"temperature": 0.2, "max_tokens": 256, "logprobs": True, "stop": "END"})`, so its `params` is `{"logprobs":"true","max_tokens":"256","stop":"END","temperature":"0.2"}` | `sha256:71feeae5684881461a5c4b70513cfd1841f471d54666df3d56ffbacb1f5a2a9f` |

## C4 — Compiled Router block on the E4c substrate (Units 5.2 and 6)

The design keeps the E4c branch runtime as substrate while Router keeps its own definition, evidence
and one-answer semantics (`engine/router-execution.md:93-96`), and the compiler emits inert routing
data plus one lazy routing operation (`client/router-recipes.md:393-394`). In url4 that operation is
one named block per Router occurrence, as E4c compiles one `gate_N_block` (`world/branch.py:1-20`).

The input adapter supplies one strict internal document: `{"input": str}` for the exact question, or
`{"failed": {"code": str, "permanent": bool}}` when a prepared-question read was missing, denied,
expired, malformed or digest-mismatched. Control-plane deadline/cancellation still propagates. `Q` is
the successful document's input: the value the compiler already gives a Model in the same position
(`input_context`, `_evaluation/candidate.py:444`): `$input` at the top of a Case, the previous stage in
a Pipeline, `$_sf_recipe_input` in a nested invocation, and the entry-bound input for C13.

```text
router_N_input   = <C14 input adapter: {"input": str} | {"failed": {"code": str, "permanent": bool}}>
router_N_admit   = /ensemble/router/v1/admit($router_N_input)!'<router-spec.v1 | router-spec-ref.v1>'?binding=router_N
router_N_scores  = /ensemble/router/v1/classify($router_N_admit)                           scoring
router_N_open_s  = /ensemble/router/v1/open($router_N_admit)!'classify'                    llm, regex
router_N_sel     = $router_N_open_s*(<LLMClassifier call over Q>);iteration.on_error=collect          llm
router_N_sel     = $router_N_open_s*(<KEYWORDS over Q>);iteration.on_error=collect                    regex
router_N_decide  = /ensemble/router/v1/decide({admit: $router_N_admit,
                                               evidence: $router_N_scores | $router_N_sel})?binding=router_N
router_N_open_cK = /ensemble/router/v1/open($router_N_decide)!'cK'          select="one", per candidate
router_N_cK      = $router_N_open_cK*(<candidate K Model call over Q>);iteration.on_error=collect
router_N_open_d  = /ensemble/router/v1/open($router_N_decide)!'default'     only with default=
router_N_d       = $router_N_open_d*(<default Model call over Q>);iteration.on_error=collect
router_N_open_p  = /ensemble/router/v1/open($router_N_decide)!'panel'       select="all"
router_N_panel   = $router_N_open_p*(<panel body>);iteration.on_error=collect                         select="all"

<panel body>, in order:
router_N_open_cK = /ensemble/router/v1/open($router_N_decide)!'cK'          per candidate
panel_N          = (*member_<K+1> = $router_N_open_cK*(<candidate K Model call over Q>)
                       ;iteration.on_error=fail;optional;expand.at_most_one=true    per candidate, index order
                   );quorum=0                                     text panel (Model) | broadcast panel (sf.Vote)
router_N_floor   = /ensemble/router/v1/floor({admit: $router_N_admit, decision: $router_N_decide,
                                              panel: $panel_N})?binding=router_N
synthesis_N      = <Model synthesizer call over {input: Q, outputs: $router_N_floor}>
                       ?binding=synthesis_N&router_floor=router_N                             model
                 | /ensemble/combine/v1({input: Q, panel: $router_N_floor})
                       ?binding=synthesis_N&router_floor=router_N!'<vote spec>'              vote
the body's value = $synthesis_N
router_N         = /ensemble/router/v1/join({admit: $router_N_admit, decision: $router_N_decide,
                                             cK?, d?, panel?})?binding=router_N
```

This is a data-flow sketch, not canonical URL4 syntax; `?binding` denotes a call parameter.
Both subset synthesizer calls carry their `Calls` synthesizer binding (written `synthesis_N` here;
its suffix need not equal `N`) and `router_floor=router_N`, the ADMIT binding of their Router
occurrence, on the ordinary Model or `/ensemble/combine/v1` route, and keep their actual
`$router_N_floor` value dependency inside the same panel iterate. `router_floor` is internal routing
metadata, never an authored Model param or provider input; it does not enter the C2 definition or
change the `Calls` binding grammar.
ADMIT and DECIDE each take exactly one parameter, the same compiler-supplied occurrence `binding`,
as non-provider identity.
An accepted C2 envelope must name that same `router`; a refused definition supplies no identity or
metadata for the record. A context without a valid occurrence binding is a contract error, not a
Router failure record.
An accepted ADMIT document has exactly `input` (the original question string) and `spec` (the
validated C2 envelope, including `Calls`, revision and normalized definition). For a prepared
definition `spec` is the rebuilt `router-spec.v1` envelope `R` (C2), equal to the inline carrier's
`spec` for the same occurrence and never holding `definition_ref`. The scoring route
receives only that whole document, validates the accepted variant and then extracts its
input inside the route before dispatching; caller-side URL4 traversal never reads an absent field.
For LLMClassifier, RegexClassifier and every model body, OPEN is the success gate and `Q` means the
accepted `$router_N_admit.input` resolved only inside the opened iterate. An input failure therefore
reaches DECIDE/JOIN without URL4 substituting `""` and without any classifier call.

When the scoring route receives a non-accepted ADMIT document, it returns exactly
`{"not_run": true}` without calling the classification port. DECIDE accepts that document only beside
the same non-accepted ADMIT result and ignores it as evidence; `{"not_run": true}` beside accepted
ADMIT is `router_evidence_invalid`.

Inputs of each step:

| Step | Reads |
|---|---|
| ADMIT | The strict `router_N_input` document; it carries an input failure forward before metadata preflight |
| Scoring classify, LLMClassifier call, KEYWORDS, every candidate, the default | `Q` |
| Model synthesizer | Exactly `{input: Q, outputs: <FLOOR's value>}`, both values strings: the context a quorum Fusion's Model writer reads (`_evaluation/candidate.py:555`), with the original input and the completed selected answers as the text panel (`engine/router-execution.md:327`) |
| `sf.Vote` synthesizer | Exactly `{input: Q, panel: <FLOOR's value>}`, both values strings: the reducer context (`_fusion_context`, `_evaluation/candidate.py:1135-1161`) without `selection` or `floor`; it votes over the completed selected answers only |
| Panel | Selected candidates' answers only, in ascending candidate index; an unselected or failed candidate's output never enters it |
| FLOOR | `{admit, decision, panel}` and, for each selected member, its recorded call outcome and attempt facts (C8); it never reads `Q` |

**Failure completion.** Every Router outcome, including failures, ends in exactly one publication of
the completed C5 record, by JOIN, before the occurrence fails or answers. The mechanism has four
parts, and the inline entry (C13) uses it rather than its own:

1. **Failures travel as data until JOIN.** ADMIT returns a closed refusal document for a definition
   or metadata preflight refusal: `{"refused": {"code": str, "permanent": bool}}`. It also carries the
   input adapter's strict failure document forward without metadata or provider I/O. The Router's own
   classify route catches the classification port's failure and returns
   `{"failed": {"code": str, "permanent": bool}}`. Every
   model call of the occurrence sits in an OPEN-gated iterate with `iteration.on_error=collect`, so
   its failure becomes one error row `{"error": {"kind", "message", "code"?, "retryable"?}}`
   (`packages/url4/src/url4/dag/nodes/_shared.py:163-183`). This differs from E4c on purpose: E4c
   bodies use `iteration.on_error=fail` (`_evaluation/branch.py:608`), and E4c JOIN accepts only
   text rows (`world/branch.py:788-794`).
2. **The subset path is one row.** For `select="all"`, the selected candidates' calls, the Router
   FLOOR step and the synthesizer are all inside the one `router_N_panel` body. Every member slot is
   optional and the url4 panel counts no quorum (`quorum=0`), so every selected call ends with its
   own outcome and attempt facts. FLOOR runs once, after every slot has settled and before the
   synthesizer. It proves the panel against the members' recorded outcomes and applies the design's
   quorum (`client/router-recipes.md:113-117`). Under a numeric quorum `q`,
   `floor = min(q, selected)`. When fewer than `floor` selected calls answered, Router FLOOR raises
   `quorum_not_met` with `permanent=True`. This is a Router contract rule. Under `quorum="all"`,
   FLOOR raises the lowest-index failed selected member's own code and permanence. A normal member
   failure does not cancel any other selected member; control-plane cancellation and deadlines still
   propagate. Refusal supplies no authority to synthesize and the panel iterate collects the one
   error row; a synthesizer failure becomes the same iterate's error row. Native url4 still raises
   its own `quorum_not_met` with `permanent=False`, and the E4c adapter's permanent translation of
   `CombineError` is unchanged. The panel does not use the E4c skip-member combine (`selection`,
   `floor`): its selection codec reads E4c Gate records only (`combine/spec.py:685-704`) and cannot
   serve a Model synthesizer.
3. **DECIDE never raises for a Router outcome.** It returns the internal draft (C5): failed at phase
   `input` for an input failure document, failed at phase `admit` for an ADMIT refusal (copying its
   `code` and `permanent` unchanged), failed at phase `classify` for a classifier failure or error row,
   failed at phase `decide` with `router_evidence_invalid` for invalid evidence, else the C6 result.
   It raises only an Engine contract error for a malformed context, a defect that ends the run like
   any E4c contract error.
4. **JOIN is the single publisher.** It reads the ADMIT result, the draft and the iterate rows.
   It checks occurrence identity, draft/ADMIT agreement and slot roles. For an accepted ADMIT it
   uses the `Calls`, default Model, quorum and synthesizer kind in `admit.spec` to match actual iterate
   results and C8 attempt facts to roles; it never infers a binding from a label or a default
   Model from an attempt.

   For a subset, JOIN recomputes the verdict and the returned panel fingerprint with FLOOR's
   helpers, from the member outcomes and attempt facts. It matches the admitted occurrence, the
   accepted input and the exact consumer:

   - **Verdict failed** (a member failure under `quorum="all"`, or `quorum_not_met`). It requires the
     exact error row, no FLOOR pass, no consumption and no synthesis outcome. The record has `quorum`
     from the verdict, `synthesis` `null`, and `failure`
     `{"phase": "synthesize", "code": <the verdict's code>}`.
   - **Verdict passed.** It requires the exact FLOOR proof and a matched consumed receipt tied to the
     unambiguous terminal outcome for that invocation. A Vote answer or abstention also requires that
     invocation's combine evidence. The iterate row must agree with that outcome. The synthesizer's
     evidence then sets `synthesis`:
     - A Model synthesizer is read as a bound branch is read: its row, recorded outcome and attempt
       fact.
       - Answered: `{"kind": "model", "status": "answered", "reason": null, "code": null}` plus
         `Attempts`. Its reply is the answer, also when empty (C10).
       - Failed after an Engine attempt: `{"kind": "model", "status": "failed", "reason": null,
         "code": <code>}` plus `Attempts`, and the record fails at `synthesize` with that code.
       - Failed before any Engine attempt, as its outcome's attempt witness says (FLOOR, below):
         `synthesis` is `null`, and the record fails at `synthesize` with the synthesizer's recorded
         code (C5).
     - An `sf.Vote` synthesizer is read from the combine call's recorded outcome under the
       synthesizer binding and that invocation's recorded combine evidence.
       - Evidence `answered`: `{"kind": "vote", "status": "answered", "reason": null, "code": null}`.
         The evidence status decides, never an empty output (C10).
       - Evidence `abstain`: `{"kind": "vote", "status": "abstained", "reason": <its reason>,
         "code": null}`. The Router status is `abstained`, and JOIN returns `""`.
       - A failed outcome: `{"kind": "vote", "status": "failed", "reason": null, "code": <bounded
         code>}`. The record fails at `synthesize`, permanent.

   Missing, cancelled, ambiguous, foreign or differing data is a permanent
   `benchmark_contract_error`, without publication. Among them:
   - a panel row that disagrees with the verdict or with the synthesizer's outcome;
   - a missing or different FLOOR proof for a passing verdict, or any FLOOR proof for a failing one;
   - a synthesizer outcome or receipt when the verdict failed;
   - when it passed: a missing receipt, a receipt from another scope, a receipt that does not link
     the exact terminal outcome object (an equal but distinct outcome does not), a missing or
     `cancelled` synthesizer outcome, one for a route other than the admitted synthesizer's, or a Vote
     answer or abstention without that invocation's combine evidence.

   A refused consumer guard is not an ordinary synthesis failure.

   The question is not stored, published or logged by JOIN. It builds the
   completed C5 and publishes it under its own fingerprint (`?binding=router_N`) as
   `record_gate_call` does (`operation_calls.py:258`), and only then either
   returns the answer text, returns `""` for an abstention, or raises a `ResolutionError` with the
   failing operation's code and permanence, built like `fail_closed`
   (`benchmarks/failure_classes.py:102`). An error row's `message` is dropped: the record keeps
   bounded codes only. To callers the occurrence stays atomic: one answer, one abstention or one
   failure, never a partial success.

`record_operation_call` publishes only while an identity is bound and a recorder scope is active
(`operation_calls.py:191-210`). ADMIT therefore refuses `router_unsupported` when no recorder scope
is active, so a Router never runs model I/O where its record would be lost. A benchmark Case and the
inline entry (C13) always provide one. Control-plane endings (deadline, cancellation) are not
Router failures; they propagate unchanged through `collect` and end the run.

Step contracts:

- **ADMIT** validates C2 and runs the per-occurrence metadata preflight, with no inference, for every
  model-bearing role: the scoring classifier's visibility, input capability and limits (the C17
  source); the LLMClassifier Model; every candidate; the default; a Model synthesizer. For each Model
  it checks the canonical route, its Connection, the parameter contract and an executable route in
  this world, as the E4c preflight does for a Gate member. Every step that can reach a provider
  depends on ADMIT in the url4 graph, so a refusal runs nothing of this Router. It is not a whole-plan
  pre-pass: Fusion siblings may already have spent.
- **Run-file admission.** On base `31c1158e8`, OME-1809's `run_model_routes`
  (`benchmarks/picture_admission.py:416-443`) checks every model route a file-carrying url4 run can
  reach before its first provider call. Every Router model call is a literal url4 call in the block's
  gated iterate bodies for both input carriers. A prepared definition moves only `D`; the same block
  remains url4 and is never hidden inside non-expression text, which the scan does not read. Private
  routes the caller cannot list keep the admission code's existing non-disclosure behavior. Failure
  refuses the run with zero Router, sibling or synthesizer provider calls; a Gateway content-part
  refusal remains the backstop for a dynamically unreachable route. When the run carries files,
  ADMIT awaits this run's shared OME-1809 admission check before returning an accepted document. The
  scoring CLASSIFY step therefore cannot reach `/v1/classifications` before file admission succeeds;
  an LLMClassifier's existing chat call and every selected branch await the same shared result. A
  failed shared check is a run refusal, not a Router outcome: ADMIT re-raises it unchanged and
  publishes no C5 record.
- The C9 declaration scan neither replaces nor extends run-file admission's timing or authority. For
  inline `D` it performs no metadata, Connection, credential, classifier or model I/O; C14 later adds
  only the approved prepared-definition read. A scan failure is terminal before Router execution and
  publishes no C5 record. While a run lease is active, C9 membership is checked before the C4
  input-failure branch, C2/C3, the shared run-file check and the occurrence-model file-admission
  port. A non-member therefore performs neither admission read and publishes no input-failure record.
- **CLASSIFY.** A scoring source calls the Engine classification port (C8) once with `Q`. An
  LLMClassifier call follows the E4c selector call (`_evaluation/candidate.py:363-381`), but it
  reads `Q` instead of the fixed `$input` and sits behind `router_N_open_s` instead of `;optional`.
  The Router uses `router-label-template@1` to describe raw `Q` as the user message. Gate keeps
  `label-template@1` and its JSON-object user message. A classifier call failure is a Router
  failure, never a default (`client/router-recipes.md:170-173`).
  A RegexClassifier runs the E4c KEYWORDS route (`_evaluation/branch.py:89`) over `Q` and makes no
  model call.
- **DECIDE** is pure: it applies C6 to the evidence and returns the draft.
- **OPEN** returns `[{}]` only for a branch the draft chose (`classify` when ADMIT accepted; a
  selected `cK` for `select="one"`; `default` when the policy chose it; `panel` for a selected subset,
  and, inside that panel, each `cK` the subset selected), else `[]`, as E4c OPEN does
  (`world/branch.py:660`). Unselected bodies make zero calls.
- **Bodies** are the candidates' ordinary compiled Model calls on the existing chat path
  (`world/connector.py:230`), with chat capture, cache, connector retries and attribution unchanged.
  The SDK compiler owns their rendering exactly as for the same `sf.Model` in any other position. A
  candidate or the default carries `model.prompt or DEFAULT_ANSWER_PROMPT`; a Model synthesizer
  carries `model.prompt or DEFAULT_SYNTHESIS_PROMPT` (`_evaluation/candidate.py:565-575`, `:680-692`;
  `_evaluation/policy.py:7`, `:11`). Each body carries the C2 `Model.params`. C2 `Model.prompt` stays
  the authored value (`null` when none): a role default is visible in the compiled `url4`, not in `D`,
  and no C3 revision depends on it. The Engine never reads or checks an intent. A subset synthesizer
  body also carries `router_floor=router_N` (flow sketch above), which only the consumer guard reads.
- **FLOOR** (`/ensemble/router/v1/floor`, subset only). Its one parameter is `binding=router_N`, as
  for ADMIT, DECIDE and JOIN. It claims its step for that binding before it reads its context, so a
  second FLOOR for the same binding in one occurrence is a contract error with no effect. Its context
  is exactly `{admit, decision, panel}`, within the Router step context bound (1 MiB), and `panel` is
  a string. It proves `admit` and `decision` for its binding, and their agreement, as JOIN does. A
  draft that did not select a subset is a contract error. FLOOR reconstructs the full input panel
  from member outcomes before it evaluates the verdict.

  **Reading the members.** For each selected index `K`, in ascending order, FLOOR reads the recorded
  outcome of candidate `K`'s `Calls` binding and its latest attempt fact (C8).
  - **Answered:** the outcome is `answered` and an answered attempt fact exists. Its output `o_K` is
    the recorded reply.
  - **Failed:** the outcome is `failed` and the latest fact, if any, is `failed`.
    - The code is the fact's origin code when the fact has one, else the outcome's code, bounded
      (C11).
    - The permanence is the outcome's: permanent unless recorded `false`.
    - A member whose outcome's attempt witness is `false` failed before any Engine attempt and has
      no fact. It still counts as failed, with its recorded code and permanence.

  Any other combination is a contract error:
  - no outcome, or a `cancelled` or ambiguous one;
  - an outcome for a Model other than candidate `K`'s;
  - an answered outcome without an answered fact;
  - a failed outcome whose latest fact is not failed;
  - a fact whose outcome's witness is `false`, or no fact after a `true` or unknown witness.

  **Attempt witness.** A live bound Model invocation's terminal `CallOutcome` carries an optional,
  non-wire `engine_entered_attempt: bool | None`. It starts `false` and is read in the
  `observed_call` body's `finally` as `observer.attempts() is not None`, independently of publishing
  the attempt fact; `None` is unknown. A subset treats a Model failure with no fact as pre-attempt
  only when the witness is explicitly `false`. The status of an existing fact must still agree; a
  Model answer requires an answered fact. A known local failure keeps its actual code and permanence
  and counts as not answered; no branch, attempt or cost is invented. If a send took place but its
  fact was dropped, no misleading completed record and no `may_have_billed=false` is published. The
  C8 wire, counters, transport retries and non-subset readers are unchanged.

  **Panel agreement.** FLOOR builds the panel url4 produces from the answered members and compares it
  with `panel` byte for byte. It never parses the panel.

  ```text
  V(o)      = json.dumps(json.loads(o))   when o begins with "[" or "{" and json.loads(o) succeeds
            = o                           otherwise, including when json.loads raises a JSON decode error
  text      = "\n".join("member_<K+1>: " + V(o_K))                for each answered K, ascending
  broadcast = json.dumps([{"source_position": r_K, "source_name": "member_<K+1>", "result": V(o_K)}
                          for each answered K, ascending])
  r_K       = 1 + the number of selected indices below K
  ```

  - Encoding uses Python's `json` defaults: separators `", "` and `": "`, `ensure_ascii=True`,
    `allow_nan=True`.
  - Because each subset member slot uses C19 `;expand.at_most_one=true`, url4 re-encodes a
    visibly structured JSON member reply through those same `json.dumps` defaults before
    `panel_N` reaches FLOOR (`packages/url4/src/url4/dag/nodes/_shared.py:116-125`,
    `iteration.py:57`, `semantics/collection.py:376-377`). This occurs before FLOOR and does not
    change FLOOR's proof or FLOOR-to-synthesizer identity; only byte equality against a non-C19
    ordinary Fusion writer request is limited to non-JSON-container replies.
  - The text panel serves a Model synthesizer; the broadcast panel serves `sf.Vote`.
  - An unselected member takes no rank, and a failed member keeps its rank but has no row (C19).
  - No answered member gives `""` (text) or `"[]"` (broadcast).
  - Any other error while re-encoding is a contract error.
  - A difference is a contract error, raised before any synthesizer call.

  **Deciding, in this order:**
  1. `quorum="all"` and a selected member failed: raise the lowest-index failed member's failure.
  2. A number `q`, and fewer than `min(q, selected)` members answered: raise `quorum_not_met`,
     permanent.
  3. Otherwise FLOOR returns:
     - for a text panel, the panel unchanged;
     - for a broadcast panel, `json.dumps` of the same rows with each `source_position` set to the
       member's declared position `K + 1`. The unchanged combine reads these
       (`combine/spec.py:817-846`).

     On this pass FLOOR records its proof for its binding: `{"floor": f, "selected": s,
     "answered": a}`, where `s` counts the selected members, `a` the answered ones, and `f` is `s`
     under `"all"`, else `min(q, s)`, and alongside the counts the byte length and SHA-256 of the
     exact string it returns (the original text, or the re-keyed rows at declared positions). It
     hashes strict UTF-8 without Unicode normalization; unencodable text is a contract defect. Order,
     positions, whitespace, multiplicity and embedded text are covered. FLOOR retains no duplicate
     panel, request, prompt or question; the guard reuses the accepted `Q` already scoped by ADMIT.

  **What FLOOR does not do.** It makes no model call and publishes no operation record. It records
  its proof only on a pass. The panel iterate's `collect` turns its failure into the panel's error
  row.
- **Synthesizer consumption** (subset only). The admitted synthesizer consumes exactly FLOOR's
  verified output, and JOIN proves it:
  1. Once it accepts a subset, ADMIT reserves its `Calls.synthesizer` in the same synchronous
     publication as `Accepted`. The reservation names its Router occurrence, kind and exact admitted
     Model route (using the existing route mapping) or `/ensemble/combine/v1`. It lives in the
     innermost live provenance scope. Two occurrences cannot share a synthesis binding in that scope.
     A refusal publishes no reservation. The binding comes from typed `Calls`; its numeric suffix
     need not match `router_N`.
  2. The first instruction of both actual dispatch adapters checks whether the decoded
     `router_floor` parameter is present or the call's binding is reserved by this scope. Such a call
     requires the exact marker, reservation, consumer kind, route, binding and a successful FLOOR.
     There is no marker fallback on a reserved binding. Vote accepts exactly `binding` plus the
     marker (no deferred `phase=decide`). If neither marker nor reservation is present, behavior is
     ordinary; a Router is never inferred from `synthesis_N` alone. The marker is an address, never
     authorization on its own.
  3. On the checked path the guard snapshots path, context, intent, copied decoded params and the
     immutable attachments tuple. Before parsing it caps the resolved context at
     `12 * 1024 * 1024 + 65536` UTF-8 bytes, a parser backstop and not a new panel budget; the
     ordinary combine cap is unchanged. It parses the resolved context as strict JSON with exactly
     the two required string fields, rejecting duplicate keys, non-strings and extra fields. `input`
     must equal the accepted `Q` in strict UTF-8; the panel must match FLOOR's byte length and
     digest. It checks and claims synchronously, with no await. A missing, mismatched or duplicate
     claim raises a permanent `benchmark_contract_error` before the consumer starts, before any Model
     file read or POST or Vote reducer invocation, and before any synthesizer outcome or attempt is
     recorded. A refused claim cannot replace a valid receipt or authorize a second call. The
     resolved-context rule does not detect duplicates already collapsed by url4 source parsing.
  4. The consumer receives that same immutable context. Model egress and policy and the combine
     parser use a copy with `router_floor` removed; the internal operation-source fingerprint keeps
     the original path and params, while provider bytes, C8 attempt binding and connector cache and
     replay behavior stay ordinary. After awaited preparation the Model adapter verifies that the
     claim still belongs to the current live scope before its chat loop. It renders messages from the
     checked context and never rereads a request from a mutable holder. The initial user context
     bytes are unchanged for text; native media lifting may change the representation of `Q` into
     parts and placeholders but preserves the decoded `outputs` byte for byte. The initial messages
     stay owned: tool rounds may append but never replace the prefix. Vote hands the same checked
     context string to the unchanged combine. A caller mutation after the claim reaches neither
     consumer. A later task or retry scope cannot reuse the claim; retries and tool rounds inside one
     logical Model call reuse its checked input. Ordinary cancellation and run drain still own
     stopping in-flight work.
  5. The invocation that owned the claim publishes its terminal `CallOutcome` and a consumed receipt
     synchronously. The receipt links the exact proof and the recorded outcome object, not merely its
     fields, reply, error code or binding. For an answered or abstaining Vote it also links the exact
     recorded combine evidence from that same call. A cancelled call is not a completed synthesis. A
     receipt is neither replayed into another live scope nor published after its scope ends. No
     public field, additional operation or second recorder is needed.

  **Guarantee boundary.** A marked invocation without ADMIT, including a raw or early call, cannot
  dispatch. After ADMIT even an unmarked request using its reserved synthesis binding is refused. An
  unrelated, unmarked call before any reservation is an ordinary Model or Fusion call and cannot
  furnish a consumed Router receipt. This proves what the admitted synthesizer consumes and what JOIN
  may publish; it does not promise zero arbitrary sibling effects. C12 and C13 keep their own
  pre-effect obligations. A duplicate discovered after a valid call cannot undo that already
  authorized call's effect.
- **JOIN** returns the Router answer text as the node value. A Fusion, Pipeline, Gate or Cascade
  reads only that text and the outcome on the recorded call, as it reads a Gate's
  (`_call_result`, `world/branch.py:777`), never a serialized envelope. C18 pins each position.
- **Prepared question** (C14): the input adapter resolves the reference once into the strict input
  document. ADMIT/DECIDE/JOIN consume a failed document and publish one C5 record at phase `input`;
  otherwise the block reads its `input` as `Q`. No later step reads the reference itself.

The Router runtime installs `/ensemble/router/v1/{admit,classify,decide,open,floor,join}` and the inline
entry `/ensemble/router/v1/answer` (C13). The Router runtime, the branch runtime
(`install_branch_runtime`, `world/branch.py:219`, which also serves KEYWORDS) and the combine runtime
(`install_combine_runtime`, `world/combine.py:51`) install whenever the Gateway world is composed,
after the direct-mount snapshot, so none becomes a direct mount. The Router runtime joins the
existing branch and combine runtimes in worlds without benchmarks. Candidate invocation and the
corrective runtime stay benchmark-only. The named-profile mount keeps
`node.fetch(encode_subrequest(...))` for its selected call; both paths end in the connector's
`_ModelEndpoint` (`world/connector.py:415`). They are adapters over one Engine-owned routing
application boundary, not merely consumers of common record types: metadata/access preflight,
evidence validation, C6 policy, selected-route dispatch ports, attempt facts and C11 normalization
have one implementation. The shared connector endpoint is the selected-route dispatch port; the
profile adapter may reach it through `node.fetch` while the Router DAG reaches it through its compiled
call. The profile wire/presenter and Router DAG/JOIN remain separate adapters.

`world/routing_policy.py` owns the pure C6 decision over validated evidence, with no imports of
HTTP, url4, configuration or recorders. `world/routing_core.py` owns shared preflight, evidence
validation, selected-call ports, attempt facts and error normalization. Keep one strict C2/C3/C5
codec at that boundary; it does not expose transport or presentation types to the policy.
`world/routing.py` keeps the profile envelope and its non-disclosing refusal presentation. The
Router DAG adapter consumes the same core without changing the existing E4c Gate parser or JOIN.
Unit 5.2 owns the strict C2/C3/C5 records and pure C6 `select="all"` decisions, including
ordered selected indices, unknown labels and `default`/`no_selection` outcomes. Its runtime
execution covers `select="one"`, default and no selection; it does not execute a subset panel
or change `combine._parse_selection`. Unit 6 owns:
- the subset OPEN;
- the FLOOR step;
- the checked subset consumers and their receipts, alongside FLOOR;
- the compiled panel body, with its quorum and synthesizer failures;
- the combine route adapter's call outcome;
- the C13 inline subset entry.

FLOOR uses the accepted ADMIT and validated DECIDE for the same binding, and admitted candidate
indices, never raw labels, as URL4 bindings. Only successful selected answers reach the reducer or
synthesizer; quorum and the collected panel row follow rule 2 above. In the quorum trace, the Router
applies the floor and owns numeric failure permanence; the matched synthesizer consumes the same
verified input before dispatch, and JOIN proves that consumption.

**The combine core is unchanged.** No Router draft reaches it, and `_parse_selection` and the panel
row rule (`combine/spec.py:685-704`, `:817-846`) stay as E4c uses them. The combine route adapter
(`world/combine.py`) records one call outcome for a combine call that carries a string `binding`,
as a bound Model call has one:
- `answered`, with the output (also `""` for an abstention, which the combine evidence tells
  apart);
- `failed`, with the combine error's code, permanent.

A call without a binding records none, and neither does the E4c deferred skip-member call; neither
mints a Router receipt.

**Panel hold:** before subset runtime or compiler code, approve the canonical subset goldens the test
plan lists, against the landed Unit 5.2 prefix and the unchanged combine.
- A golden is the fixed point `render(build(text)) == text`. The canonical renderer drops a default
  `iteration.on_error=collect`, so authored text can differ by that alone.
- Each member and synthesizer body is the ordinary SDK rendering of its Model (Bodies above), never a
  hand-written stand-in.
- The goldens pin the slots, the FLOOR call and context, the synthesizers' `router_floor=router_N`,
  the synthesizer and reducer contexts and the JOIN context. The flow sketch above is not executable
  syntax.
- Golden testing includes the claim seam around the real consumers, not only a FLOOR stand-in that
  returns the right bytes.
- Both lockstep C5 readers accept each golden's expected records before approval.
- The approved Vote panel golden is `router_subset_gb_numeric_two` (`select="all"`, an `sf.Vote`
  synthesizer, numeric `quorum=2`, no `default`) with its seven GB rows: GB+, GB-gap,
  GB-gap-unselected, GB-tie, GB-floor, GB-abstain and GB-fail. It covers only a Vote with a numeric
  quorum and no default; a Vote with a `default`, or with `quorum="all"`, stays held until its own
  golden is approved. The C15 node needs no extension for it: the SDK walk takes the
  synthesizer's kind from the checked `D` (the C15 walk extension), and rule 4 admits a Vote `D`
  only in this golden's shape.

## C5 — Decision record `screamingface.router-decision.v1` (Units 5.2 and 6)

Only the completed record exists outside the Engine. DECIDE's draft is a closed JSON object with
exactly `schema`, `router`, `revision`, `revision_scheme`, `policy`, `evidence`, `outcome`, `reason`,
`selected` and `unknown_labels`, plus `failure` only when `outcome` is `failed`. `schema` is
`screamingface.router-decision-draft.v1`. `router` is the C4 occurrence binding; `revision`,
`revision_scheme` and `policy` are the admitted C2/C3 values, or all null iff failure is at `input`
or `admit`. `evidence`, `outcome`, `reason`, `selected` and `unknown_labels` use the types and
order below. On success the draft carries valid evidence; `selected` is nonempty only on
`selected`, has one entry for single selection and names only consistent zero-based C2 candidate
indices. On failure, `evidence` and `reason` are null and both lists are empty. `failure` has
exactly `phase` (`input`, `admit`, `classify` or `decide`), a bounded C11 `code` and a Boolean
`permanent`. A failed draft opens no body. Readers reject repeated or unknown keys, invalid types,
non-finite values and inconsistent combinations without coercing them. JOIN uses `permanent`
when raising; the completed record does not store it. No stored result, report reader or envelope
accepts a draft. The completed record holds labels, numbers, IDs and bounded codes only, never
question, answer, description or error message text.

| Key | Value |
|---|---|
| `schema` | `"screamingface.router-decision.v1"` |
| `router` | As C2 |
| `revision`, `revision_scheme`, `policy` | As C2; all `null` iff `failure.phase` is `input` or `admit`. An input failure takes precedence and a refused definition is not echoed. |
| `evidence` | `null` when no valid evidence exists; else one of the forms below |
| `outcome` | `selected` \| `default` \| `no_selection` \| `failed` (no policy result: `input`, `admit`, `classify` or `decide`) |
| `reason` | `null` iff `outcome` is `failed`; else `unique_max` or `exact` for `selected`, and `tie`, `empty`, `unknown_only`, `unknown_selected` or `multiple_selected` for `default` and `no_selection` |
| `selected` | `[{"index": int, "label": str, "model": str}]` in classifier order (returned order for scores, reply order for llm, KEYWORDS order for regex); `model` is that candidate's canonical Model ID (C2 `Model.model`); `[]` unless `outcome` is `selected` |
| `unknown_labels` | Every returned label with no candidate, in classifier order: all of them for scores, the selector's `unknown` list for a selector |
| `classifier_call` | `null` for regex or when the classifier did not run; else `{"binding": str, "cost": number \| null}` plus `Attempts` |
| `branches` | `[{"role": "candidate" \| "default", "index": int \| null, "label": str \| null, "model": str, "status": "answered" \| "failed", "code": str \| null}` plus `Attempts]` for every branch call that ran, from the attempt facts of its `Calls` binding; `index` and `label` are `null` for the default; `model` is the branch's canonical Model ID; JOIN writes subset entries in ascending candidate index, and a reader does not refuse another order |
| `quorum` | Subset after selection: `{"floor": int, "selected": int, "answered": int}`. `selected` is the count of selected candidates; `floor` is `selected` under `quorum="all"` and `min(q, selected)` under a number `q`; `answered` counts selected members whose call answered. Else `null` |
| `synthesis` | Subset after quorum was met: `{"kind": "model", "status", "reason", "code"}` plus `Attempts`, or `{"kind": "vote", "status", "reason", "code"}`; `status` is `answered` \| `abstained` \| `failed`, `reason` an `answer.v1` abstain reason or `null`; else `null`. It is also `null` when a Model synthesizer failed before any Engine attempt, as its attempt witness says (C4); the record then fails at `synthesize` with the synthesizer's code (never `quorum_not_met`) |
| `status` | `answered` \| `abstained` \| `failed` |
| `failure` | `null` unless `status` is `failed`; then `{"phase": <C11 phase>, "code": str}` |

`Attempts` = `{"engine_attempts": int ≥ 1, "upstream_attempts": int ≥ 0 | null, "possibly_billed":
bool}`: every Engine request of that logical call and the Gateway's upstream count, defined in C8.

Evidence forms:

- Scoring: `{"source": "scoring", "model": str, "contract": "classification-scores-v1",
  "scores": [{"label": str, "score": number}]}` in returned order.
- Selector: `{"source": "llm" | "regex", "labels": [str], "unknown": [str], "parse": "ok" |
  "no_match" | "unrecognized" | "unparsed"}`. `labels` are the recognized labels in classifier order,
  each once. For llm the Router's reply parser keeps E4c's tokenization, trimming, case-insensitive
  match, single-token read for `multi=False` and reply-size bound (`combine/ports.py:694-715`), but
  orders recognized labels by first occurrence in the reply and keeps every distinct unknown token
  in reply order, each cut at 64 characters, at most 32; a reply naming more distinct unknown tokens
  is `unparsed`. This follows "keeps every recognized label in classifier order" and "Unknown labels
  remain in evidence" (`engine/router-execution.md:235`, `:238`); E4c's own parser, which returns
  declared order and only the first unknown, stays unchanged for Gates. For regex, `labels` is the
  KEYWORDS output and no matching rule gives `no_match` (`world/branch.py:455`). `no_match` occurs
  only for regex, `unrecognized` and `unparsed` only for llm.

The record therefore carries the selected label and Model set (`engine/router-execution.md:335-338`)
on its own: a reader needs no definition to name the Models that answered.

Invariants: `answered` has `outcome` `selected` or `default` and no failed required branch;
`abstained` has `outcome` `no_selection`, or a subset whose synthesis abstained; `failed` has a
`failure`, and its `outcome` is `failed` for `input`, `admit`, `classify` or `decide`; otherwise it
keeps the decision it was executing. A `phase` is fixed by which binding failed (C11), never by a code.
Unselected candidates appear as declared alternatives only; no record invents an operation, usage
or a zero cost for them. A subset record lists every selected member whose call made an HTTP
attempt, whichever member failed first: no member's failure cancels another selected call (C4
rule 2). A selected member that failed before any Engine attempt, as its attempt witness says (C4),
has no `branches` entry and no `Attempts`; it counts in `quorum.selected`, not in
`quorum.answered`. A missing fact after an attempt is lost evidence, never this case, and publishes
no record. `selected` keeps classifier order. `branches` as JOIN writes them, both panels, FLOOR's
failure precedence and the `sf.Vote` first-holder tie-break follow ascending candidate index. A met
quorum has a `synthesis`, except after a Model synthesizer that failed before any Engine attempt.
Structurally, standalone C5 readers accept a met-quorum record with `synthesis` `null` only when
`status` is `failed` at phase `synthesize` with a bounded code other than `quorum_not_met`, while
keeping attempted-failure object validation unchanged (`engine_attempts >= 1` and matching status
and code). Because a `synthesis` `null` row carries no synthesizer kind, attempt witness or error
origin, standalone readers add no public field or code blacklist; JOIN enforces the Model-only
pre-attempt exception (a failed `sf.Vote` synthesizer remains a `vote` synthesis object) and
refuses to publish any record for a refused consumer guard (C4). Unknown classifier cost stays
`null` in the Router and in enclosing totals.

## C6 — Pure policy, version 1 (Unit 5.2)

| Policy | Evidence | Result |
|---|---|---|
| any | Classifier failure document or error row (an LLMClassifier call failure included) | `failed`, phase `classify`, the failing call's code; no default |
| `best/one` | Not a complete finite non-boolean vector in `[0,1]`, duplicate label, or a candidate label missing | `failed`, phase `decide`, `router_evidence_invalid` |
| `best/one` | Unique maximum on a candidate label | `selected` that candidate / `unique_max` |
| `best/one` | Unique maximum on an unknown label | `default`, else `no_selection` / `unknown_selected` |
| `best/one` | Tie at the maximum | `default`, else `no_selection` / `tie` |
| `exact/one` | `ok`, one recognized label | `selected` / `exact` |
| `exact/one` | `unrecognized`, one recognized label and unknown tokens | `selected` / `exact`; unknown kept |
| `exact/one` | More than one recognized label (`multi=True` selector) | `default`, else `no_selection` / `multiple_selected` |
| `exact/all` | `ok` or `unrecognized`, one or more recognized labels | `selected` all recognized, in classifier order / `exact`; unknown kept and skipped |
| `exact/one` | `unrecognized`, no recognized label | `default`, else `no_selection` / `unknown_selected` |
| `exact/all` | `unrecognized`, no recognized label | `default`, else `no_selection` / `unknown_only` |
| `exact/*` | `no_match` (regex) or `unparsed` (llm) | `default`, else `no_selection` / `empty` |
| `unique-argmax-v1` | Unique maximum on a profile label | The selected profile route |
| `unique-argmax-v1` | Complete vector with exactly the profile labels; tie at the maximum | `routing_ambiguous`; no branch call |
| `unique-argmax-v1` | Well-formed vector with a missing or extra profile label | `routing_invalid_scores`; no branch call |

The policy never sorts, normalizes or invents scores, never promotes a runner-up and claims no
calibration (`engine/router-execution.md:229-251`). With a selector source, every recognized label
has a candidate (C1). No Router-policy retry: the policy never re-runs a classifier or a selected
Model, and a classifier failure never runs the default. Retries below the policy stay as on main
and are recorded (C8).

## C10 — `no_selection` in `screamingface.answer.v1` (Unit 6, first PR)

Readers accept the value before any writer exists, as E4c did for `budget_refused`. One PR adds it to
all of:

- Engine `AbstainReason` (`combine/ports.py:58`), `AnswerReason` (`:61`) and the explicit
  `ABSTAIN_REASONS` tuple (`:77`).
- SDK `AbstainReason` (`answer.py:29`) and `AnswerReason` (`:33`); the derived `ANSWER_REASONS` and
  `ABSTAIN_REASONS` (`:59-60`) follow and feed `_evaluation/gate_decision.py:418` and the
  combine-evidence reader. Unit 6 adds here any display word it needs.
- Both pinned schemas: `packages/screamingface/tests/data/schemas/screamingface.answer.v1.json` and
  `apps/screamingface-engine/tests/unit/data/combine_contract/schemas/screamingface.combine-evidence.v1.json`.

A Router abstention is a non-answer for Fusion quorum, makes a Cascade Case abstain unless a
`sf.escalate_if(sf.unanswered())` line follows, stops a Pipeline and stays the taken Gate branch's result.
C18 wires each of these positions.

## C11 — Failure origin and presentation (Units 5.2 and 6)

- The shared use case classifies every Gateway refusal after a classifier or branch POST as execution
  origin, `aigateway_http_<status>`, with a bounded cause. It never consults a mount table; the
  pilot's mount mapping (pilot `world/gateway_endpoints.py:95`) becomes the direct presenter only.
  The direct presenter preserves its shipped access-loss and refusal mappings, without changing
  the internal origin or attempt facts.
- Phases, fixed by where the failure was observed: `admit` (a refusal document from
  `router_N_admit`), `input` (the prepared-question reader), `classify` (`router_N_scores` or
  `router_N_sel`), `decide` (`router_N_decide`), `generate` (a selected `router_N_cK`), `default`
  (`router_N_d`), `synthesize` (`router_N_panel`: FLOOR's member failure under `quorum="all"` and
  its `quorum_not_met`, and the synthesizer's failure, also one before any attempt).
- New Engine codes: `router_definition_invalid` and `router_unsupported` at ADMIT,
  `router_evidence_invalid` at DECIDE. Router failures otherwise keep the failing operation's code
  and permanence; the three new codes are permanent.
- The new codes form `ROUTER_CODES`. Unit 5.2 adds it to `ENGINE_RESERVED_CODES`, which already
  contains `ENGINE_ERROR_CODES | CONTROL_PLANE_TERMINAL_CODES | ROUTING_CODES`
  (`error_text.py:147-149`). `gateway_transport._upstream_code` (`world/gateway_transport.py:1300-1315`)
  lifts only string codes in the closed `GATEWAY_CODES` set that are not Engine-reserved; otherwise
  it keeps `aigateway_http_<status>`. A branch chat failure cannot present an Engine-authored
  `router_definition_invalid` as if ADMIT had refused before model I/O.
- Per case: declared codes stay themselves (`benchmarks/contract.py:60`, including `quorum_not_met`);
  undeclared Router and pilot routing codes become `upstream_error` with `source_code`
  (`benchmarks/aggregation.py:176-183`). No Router code joins `ENGINE_ERROR_CODES` (`error_text.py:64`).
- Terminal run HTTP keeps `_sanitized_error` (`rest/routes.py:90`): a Router code there becomes
  `internal_error` with only `permanent` kept. Phase and spend reach a caller through records, never
  through that code: the C5 record in stored results (C15), and the C13 envelope for the inline entry.
- Recipe retry advice is conservative when siblings may have spent; a "no model I/O" statement is
  scoped to one Router occurrence. The direct helper keeps its retry table.

## C12 — Capability gate (Units 6 and 7)

```json
{"object":"engine_capabilities","contract":"engine-capabilities-v1","capabilities":[]}
```

- Unit 6 ships one `GET /v1/capabilities` on the Engine App (`rest/capabilities.py`) and one
  SDK codec in `_engine/capabilities.py` shared by sync and async Clients. OME-1921/1922
  closed without a discovery landing, so the plan's fallback applies. Keep `/v1/operators`
  ingress exposure, with no run capability required
  on discovery itself. The object above is closed, including rejection of duplicate keys; the
  list contains unique nonempty strings, emitted in lexical order. Readers ignore unknown
  IDs in a valid document. Responses use `Cache-Control: private, no-store`; no ETag or stale
  fallback. `/v1/operators`, route presence and App version are not substitutes.
- `Settings.advertised_capabilities` (`URL4_CLOUD_ADVERTISED_CAPABILITIES`) is one JSON string
  array, default `[]`. The dormant release allows only the empty set. Subsequent releases
  reject duplicate or unknown configured IDs and any ID that release cannot advertise.
  `classify-frozen-copy-v1`, `router-input-ref-v1` and `router-placement-v1` each require
  `router-v1`. `e4c-branch-v1` is not enabled by this Unit. Configuration is not fleet evidence.
- `router-v1` covers C2-C6, C10, the run definition set (C9), the inline entry and envelope (C13), the
  stored-result changes (C15) and the classifier catalog (C17);
  `classify-frozen-copy-v1` covers C9, its run manifest included; `router-input-ref-v1` covers C14;
  `router-placement-v1` covers C18 and the url4 reader of C19. A Recipe with a Router anywhere but
  its root needs `router-placement-v1`. Unit 7 adds it; until then the SDK refuses such a Recipe
  before submission. For C9, `router-v1` covers the definition-static declaration scan and ADMIT
  membership guard. It does not authorize a runtime-produced Router definition or weaken the
  dynamic-carrier limit.
- Compute required IDs for the whole plan and mode: base Router, classify replay/capture when
  requested for a Router run, prepared input when used, and placement in Unit 7. Fetch once
  per capability-requiring submission, fresh, before mint, `POST /runs` and root `GET /?q=`.
  Explicit C14 preparation checks base Router and prepared-input IDs before uploading.
  Missing, invalid or insufficient discovery raises `EngineCapabilityError` before run creation;
  an auth or transport failure is not replaced with a cached positive or silently retried as a
  legacy plan. Preserve its existing diagnostic category. The string-profile helper and non-Router
  evaluation incur no capability request. ADMIT independently validates the occurrence.
- `POST /v1/chat/completions` checks a URL4 `model` against the advertised IDs before C9 governs a
  run (`_check_routers`, `rest/chat_model.py`). Each refusal below is a 400 before any input write,
  run or provider call. Chat runs a Router only as the whole root: it needs `router-v1`, and
  `router-placement-v1` too when it holds a C19 mark. A recipe that states a Router with a valid
  definition anywhere else is `recipe_not_supported`, whatever is advertised. A Router step or a C19
  mark with no Router needs both IDs. The check also comes first for these recipes, which state no
  Router and which C9 alone would let run:
  - a. A call of the node's own address (`/v1`) that does not state its whole recipe in that address.
    It needs both IDs; without them it is `recipe_not_supported`, as `POST /runs` and the root
    `GET /?q=` refuse it with `engine_capability_missing`.
  - b. A recipe that only the run knows, such as a Candidate that a Model writes. It has the rule of a.
    A Candidate that a chat message writes needs both IDs too, in chat alone: only chat binds the
    messages to `$input`.
  - c. A nested part that url4 cannot read: an iteration body, a group, a reducer, the context of a
    call or a Candidate. It is `recipe_invalid`, whatever is advertised, even where the run would
    never reach it. The other two entries refuse the same recipe with `invalid_request`.

  C9 itself does not change. A recipe that passes this check runs under C9: Router-free work in a
  runtime-produced carrier runs as before, and a Router that runtime text produces still has to match
  a frozen declaration at ADMIT.
- An ID states what the whole fleet can run. The App advertises it only when every worker that can
  take a current or queued run, and the Gateway, have its readers. App metadata alone is not
  evidence (`engine/router-execution.md:147-154`).
- Deploy the dormant discovery path and C10/C15 readers, then the corresponding Gateway and
  Engine runtime readers; qualify every App replica, eligible worker (including queued work),
  Gateway and applicable result reader before advertising. Release or enable SDK writers only
  after the required IDs are proved. For rollback withdraw dependent IDs before the base ID across
  all replicas, fence new affected admissions and drain accepted runs before older workers take
  work. A discovery check alone leaves a check-to-submit race: keep compatible readers servicing
  racing starts until the admission fence is effective. Preserve readers for retained results and
  frozen copies after withdrawal (`engine/router-execution.md:427-430`).
- Before hosted activation, characterize a new App with an old eligible worker for standalone and
  composed Router plans, a Fusion whose Router member carries the C19 mark included. It passes only
  when the work is refused before any source, classifier, selected-model, sibling or synthesizer
  I/O, with zero paid calls. A paid call falsifies the simple rollout; the operations mechanism
  (homogeneous pool, drain or capability-aware queue) then follows that evidence (`:155-158`).
- **SDK integration hold:** sequence shared Client composition with open GitHub PR #1952 or use
  an explicitly coordinated, reviewed base. Recheck the final `client.py` and package exports
  before qualifying the reader or writer.

## C14 — Prepared inputs (Unit 6, last PR)

Fixed here: two carriers, inline and prepared reference, chosen by the final encoded size and
capabilities before the first run-start; plain strings stay literal; no silent upload, transport
switch, profile registration or rerun after a refusal or uncertain outcome; definition and question
can each be prepared; the input adapter resolves a question into C4's strict success/failure document,
so the same normalized definition and exact successful `Q` reach the classifier either way, while a
domain read failure reaches JOIN as phase `input` with no provider call; the
source digest, the definition revision and the run identity stay distinct; stored results read back
after the source expires without the source, a frozen copy or a rerun (C15). A prepared definition is
definition-static: `router`, declared revision, Calls and the typed reference remain inline in its
literal `router-spec-ref.v1` ADMIT intent (C2); only `D` is read through the approved C14 authority.
Duplicate and 256-site checks run first, so
duplicate/site-257 refusal performs no prepared-source read. The executor then reads, verifies and
decodes each unique authorized reference once before copy or URL4/chat evaluation and freezes
canonical raw `D` bytes in the same declaration set as inline definitions. Its manifest revision is
recomputed from those bytes. ADMIT reconstructs the ordinary C2 envelope from the frozen set,
validates it through the one C2/C3 codec, never rereads the source, and refuses a declared revision
that does not recompute with `router_definition_invalid`. A reference determined by runtime URL4 data
is not definition-static. A prepared-definition read failure fails the run before `url4_run`; a
prepared-question read failure is phase `input` of its occurrence (C11).

### Prepared-input boundary and candidate wire

- Engine owns preparation, admission and reading. Use a verified caller principal for `PUT`,
  not a run token or a digest as permission. Admit against that principal and declare every held
  reference before scheduling. Only a worker with the trusted accepted run context can read a held
  reference; it rechecks authority and integrity. A hold does not preserve revoked permission.
  Do not accept owner claims or credentials from the URL4 expression. Equal bytes across callers
  confer no access or existence signal. There is no public raw-read route.
- Candidate SDK surface, pending the input-leaf decision: `prepare_router_definition(router)`
  returns `PreparedRouterDefinition` (reference plus C3 revision), and
  `prepare_router_question(input)` returns `PreparedRouterQuestion`; sync and async share their
  semantics. `router.with_prepared_definition(ref)` is inert, pairs the ref only with the same
  C3 revision, and retains authored Models to compile literal `Calls`. The Router overload alone
  accepts a prepared question. Preparation is explicit; recheck final encoded size before mint
  for the chosen carriers and refuse if even that form does not fit (C16).
- Candidate write is `PUT /v1/router-inputs/{kind}/sha256/{hex}`, with `kind` exactly `definition`
  or `question` and `hex` exactly 64 lowercase hex digits. Definition bytes are canonical C3 JSON
  of `D` without its enclosing revision preimage (`application/json`, at most 65,536 bytes);
  question bytes are strict UTF-8 text (`text/plain; charset=utf-8`), never normalized. Use the
  raw bytes for SHA-256; validate size, digest and decoded format before committed visibility.
  `PUT` and the reader accept definition bytes only when they equal the canonical C3 encoding of
  their own strict decode, so the raw digest is the C2 `definition_ref.sha256` of that `D`.
  The closed receipt has exactly `contract="router-input-ref-v1"`, `kind`, `sha256="sha256:<hex>"`,
  integer `size_bytes` and `expires_at`, a whole-second UTC time `YYYY-MM-DDTHH:MM:SSZ` (RFC 3339
  without fractional seconds). The Engine truncates only the displayed `expires_at` to the second;
  the stored expiry is never shortened or rounded. A same-scope retry while valid returns the
  existing receipt without extending expiry; explicit authorized re-preparation can restore an
  expired source. This never retries a run.
- The internal resource ref `/ensemble/router/v1/input/question` takes a closed
  `{contract, kind, sha256}` value under the receipt's types and delivers the C4 input document.
  A definition reference is not a resource ref: it is only the `definition_ref` of a literal
  `router-spec-ref.v1` ADMIT intent (C2), and no URL4 route or resource serves a definition. The
  executor decodes it through the reader port before `url4_run`, never as a URL4 fetch; a prepared
  definition adds no request, so a standalone Router still sends one execution GET (C13).
  Compile one such intent per `router_N`, with literal `router`, `revision` and `Calls`; freeze by
  binding, not by digest. No URL4 grammar or attachment behavior changes. Missing, denied or
  expired data shares `router_input_unavailable`; a verified reader's
  corrupt content or wrong codec is `router_input_invalid`. Keep storage outages distinct from
  permanent input invalidity. The input-leaf decision must reserve the selected codes under C11
  and confirm their pre-run versus phase `input` presentation; do not widen the Gateway relay.

### Retention hold before the input leaf

Publish only complete immutable sources and admit only if the exact inputs can be retained across
the maximum supported queue delay, run lifetime and same-run recovery window, including clock
margin, even across an App or worker restart. Unused inputs expire and sweep under bounded
per-principal and total object/byte quotas. The input authority is separate from result retention;
C15 read-back does not need the source. C9 replay executes and still needs authorized retained
inputs. Withdraw new prepared admissions first and retain accepted input holds through drain.

**Input-leaf decision:** sign one worker-visible Engine backend and its numeric queue/run/recovery
horizon, margin, quotas, expiry and question cap before code. Holds are durable admission holds in
the Runs database (see "Admission authority and duplicate starts" below): commit them before
queueing, reconcile interrupted admissions only as that section allows and sweep only expired,
unheld data. Qualify worker recovery and sweep/admission races. Confirm the candidate SDK/API and
the 16,384- versus 65,536-byte prepared question cap against the supported C7 target and byte
budget in that same decision. A backend or horizon that cannot carry a queued run blocks the leaf.
The closed C2 discriminator for prepared definitions is pinned: the `router-spec-ref.v1` ADMIT
intent (C2). Its `definition_ref` identifies the reader codec at the executor boundary; it is not a
fetch that executes inside the URL4 block.

Check the final OME-1970 comparison base (#2067–#2069) before the decision. A process-local,
evictable Gateway attachment cache is not the worker-visible source authority; the existing image/PDF
Engine blob store and result-artifact store do not supply this contract unchanged. Reuse only
verified storage primitives behind the bounded text/JSON reader and write policy. World/runner use
a framework-free port; only `runs/` may import the database stack or own new migrations.

### Admission authority and duplicate starts

- Prepared-input admission has one durable authority, the Engine's Runs PostgreSQL database, with
  two admission kinds. `run`: the registered `evaluate` path keeps `POST /runs` and its Run
  lifecycle unchanged. `get`: the standalone Router keeps the authenticated root `GET /?q=` with an
  internal admission identity, no public `run_id` (C13) and no `POST /runs` fallback. Qualification
  covers both kinds.
- One transaction commits the admission, the exact authorized input generations and their
  retention holds before enqueue; queue publication follows that commit. A refused admission
  commits neither holds nor a queued job. Holds preserve bytes through the required horizon; they
  never override revocation, integrity checks or the read cutoff.
- When publication may have succeeded, keep the holds through their cleanup horizon. The client
  recovers through the same capability's events and never sends a second execution GET (C13).
  Internal recovery may continue only that same admission, and only when continuing is proved
  safe: a missing local queue sequence, an absent queue record or broker deduplication alone does
  not prove that a publish failed. Reconcile and every republish path skip terminal admissions, and
  a terminal or unreadable stream tail prevents republish.
- Stop and prepared admission contend on one unique topic decision in that database, or an
  equivalent transaction guard. Separate reads of each other's records are not enough.
- Runs owns settlement for every `get` admission. Its completion path records success or failure
  on the durable admission independently of the HTTP handler. This applies after a requested or
  fallback `202`, a disconnect, or `503 start_unconfirmed` when the admission did commit. Neither
  a waiting caller nor a subscriber is required. Success, failure and stop compete to set the
  same terminal outcome while it is unset. The first commit wins. A later stop cannot replace
  committed success or failure, and a late result cannot replace a committed stop.
- A worker frame alone does not establish the winner. While the original HTTP response is
  pending, the Engine must confirm the committed outcome before sending a terminal answer.
  Confirmation uses the remaining synchronous wait budget. If that budget expires after a
  confirmed start without a confirmed terminal outcome, the existing `202` fallback applies;
  settlement continues independently.
- A repeated execution GET on an admitted topic is refused with `409` and no new enqueue, and the
  first execution is unchanged. This holds after that execution ended and its stream was
  reclaimed, beyond the broker deduplication window and across an App restart. The refusal reads
  the durable admission identity, kept while the capability could still pass admission, never queue
  or stream state (`QueueJobRunner.exists` sees only scheduled or running work). Keeping that
  identity does not keep the input bytes. A duplicate GET is never a recovery operation.

### Cancellation

- The existing topic-scoped capability token authorizes both the durable terminal write and the
  stop for its topic. It grants no admission or read permission. While prepared admission is
  enabled or draining, check the token before any admission lookup.
- Runs owns one cancellation decision. `DELETE /`, the WebSocket `StopEvent` and the orphan reaper
  (`RunReaper`) each translate its outcome and do not repeat the ordering rule. For an admitted
  prepared GET, commit terminal state idempotently, then make the bound stop
  (`IdentityAwareJobRunner.stop_bound`), also when this App has no local schedule. No queue stop or
  stream purge happens before the durable decision. The WebSocket stop purges no stream and emits
  no synthetic terminal. A reaper that cannot record terminal state re-arms without stopping or
  purging.
- If the stop wins before any admission exists, record a stop marker for the topic. The marker
  creates no admission, Run, binding or hold, and only prepared-GET admission enforces it: a later
  prepared GET on that topic is refused before enqueue. Ordinary root GET and `POST /runs` keep
  their admission behavior. Keep the marker while the topic could still pass prepared admission,
  including a start already in flight: check the signed `exp` after winning the topic decision, on
  the same clock as cleanup, and never sweep a marker that a paused GET could still pass. This bound
  applies only to unused-topic markers; it never shortens the retention or recovery of a committed
  admission.
- Unused-marker work has its own bound. Exhausting it never blocks the stop of an admitted
  execution and must not make ordinary stops unavailable (gate 3 below).
- While prepared admission is enabled or draining, a database outage also refuses otherwise
  authorized ordinary root stops, because the topic alone does not show whether a prepared
  admission exists. Once prepared admission is dormant and no admission remains to drain, or it
  was never enabled, the root stop keeps the legacy path with no new lookup.
- Withdrawal stops new prepared admissions first and keeps terminal decisions, the durable stop
  path, worker readers and holds for accepted work through drain. The drain ends only when every
  replica has stopped new prepared admissions and no accepted admission can still run or recover.
  A changed configuration on one App is not that proof.
- A committed terminal decision does not prove that the worker stopped, and an accepted worker
  control message is not a terminal event. Cancellation does not retract work already dispatched;
  it stops recovery or redelivery from dispatching new paid work for that admission.

### Stop and start responses

| Entry | Outcome | Response |
|---|---|---|
| `DELETE /` | Durable decision committed and the stop operation completed, with the bound stop where one applies | `204`, the same bytes for a prepared, an ordinary and an unknown topic |
| `DELETE /` | The durable decision, a needed new marker or the queue stop after the commit cannot be confirmed | `503` problem with `Retry-After`, in the existing problem shape. Retrying `DELETE` is safe: a committed terminal decision survives a queue failure, and a retry makes no second terminal transition |
| `DELETE /` | Token for another topic | `403`, before any database lookup |
| WebSocket `StopEvent` | Stop decided | Unchanged: no acknowledgement; an attached stream receives the stopped terminal frame |
| WebSocket `StopEvent` | Stop cannot be confirmed | `ai.url4.error` with `code: stop_unconfirmed` and `ref_id` set to the `StopEvent` id, to the sending connection only. A database failure makes no queue stop |
| Prepared `GET /?q=` | A marker or terminal state won before admission and before any publish | `409` problem with `code: run_canceled`, before any admission row, hold or enqueue |
| Prepared `GET /?q=` | Stop won the durable terminal decision for this GET's admission, and the pending response's last read of that decision sees it | Immediate `409` problem with `code: cancelled` and detail `the run was stopped`; `Cache-Control: private, no-store`, `Vary: X-User-Email`, and no `Retry-After`. Same response for a synchronous GET and `Prefer: respond-async` |
| Prepared `GET /?q=` | Publication or continuation uncertain after the admission commit, with no confirmed terminal outcome | `503` problem with `code: start_unconfirmed`, without `Retry-After` or advice to resend |
| Repeated prepared `GET /?q=` | The topic already has an admission, even one that ended | `409` without a code, no new enqueue |
| Prepared `GET /?q=` | An ordinary run owns the topic | The same `409` without a code, before any admission row, hold or enqueue. A marker on the topic answers `409 run_canceled` first |
| Ordinary root `GET /?q=` | Fleet switch on, and a prepared GET owns the topic | The existing ordinary `409` without a code, after every existing check and before any topic claim, queue read, audience hold or enqueue. The first run is unchanged |
| Ordinary root `GET /?q=` | Fleet switch on, and the topic's owner cannot be read | The existing `503` with `Retry-After`; nothing is enqueued |
| Ordinary root `GET /?q=` | Fleet switch on, and a new ordinary claim finds the capability expired on the database clock | The existing `401`; nothing is claimed or enqueued |
| Ordinary root `GET /?q=` | Any other | Unchanged |

- The root `DELETE` response declaration lists only `204` and `403` today. Declare the `503`, and
  state that `204` means the durable decision is committed and the stop operation completed, with
  the bound stop where one applies. It does not mean that a worker received the stop.
- Document `cancelled` in the root GET's `409` response alongside the distinct pre-admission
  `run_canceled` and duplicate responses.
- The prepared path sends `409 run_canceled` only when the stop won before admission and before
  any publish. Today the root GET also sends that code when a stop lands after a successful queue
  publish (`StoppedBeforeSchedule`). A prepared GET never yields `run_canceled` after admission.
  If stop wins after admission, the original pending GET returns `409 cancelled` even if the
  publish acknowledgment was lost. A stop attempt, a queue sequence or a missing acknowledgment
  does not prove which terminal won. A `202` already sent is not rewritten. The pending response's
  last read of the terminal decision is the final read of a synchronous wait or the single read
  of a `Prefer: respond-async` start. A stop that this read does not see, because the stop
  commits after it (even before the response is written) or the read fails, is not this GET's
  answer: the GET answers `202` after a confirmed start, or `503 start_unconfirmed` after an
  uncertain one. Apart from the topic's kind below, the ordinary root GET keeps its existing
  behavior.
- One execution kind per root topic. While the fleet switch is on, the first committed claim fixes
  a topic's kind, ordinary or prepared, for good (`public.c14_topic_owners`, migration 0007). A
  prepared GET claims after it wins the topic's decision and before anything is read or held, so
  every refusal rolls its claim back. An ordinary GET claims in its own transaction, and the claim
  stays even when its start later fails or is refused. The opposite kind gets the existing `409`
  without a code; it is not a cache hit and does not attach to the first run. The claim adds no
  JWT, WebSocket, URL4, Run ID or retry semantics. While the switch is off, nothing is claimed.
- For a prepared `409 cancelled`, the SDK applies C13's structured HTTP error mapping: it raises
  `ExecutionError` with `code="cancelled"` and `permanent=True`, states that the call may have
  run and been billed, and counts `may_have_billed` as `True` (the attribute exists only on
  `RouterExecutionError` and `RouterResultError`; a plain `ExecutionError` expresses this count
  through its message and the call context, and an absent attribute never means `False`).
  Permanence comes from the SDK mapping, independent of any `permanent` member in the problem.
  The SDK opens no recovery WebSocket and never resends the execution GET.
- The prepared path never reuses the ordinary root GET's queue-unavailable branch or its
  `Retry-After`. Only an Engine-authored `start_unconfirmed` marks a start as uncertain; any other
  structured `503` proves nothing about whether the execution started (C13).
- `stop_unconfirmed` means that the durable stop decision could not be recorded or the queue stop
  after it could not be completed; it does not mean that no stop was recorded. It has a fixed
  message that names no internal state and is never published to the run's stream, so other
  observers do not see it. The connection and its subscription stay open and heartbeats continue.
  The client may send the stop again or use `DELETE /`. It uses the advisory error envelope of
  `apps/screamingface-engine/docs/protocol.md` §5.5; pin the code's entry there before
  implementation.
- A stop or start-cancel outcome is not a prepared-input diagnostic. It never uses phase `input`
  or a reserved input code.

### URL4 boundary

- C14 adds no dependency to URL4 grammar, AST, DAG semantics, the generic I/O port, provider routing
  or the core URL4 SDK. It adds no retry, transport choice or cancellation mechanism to the generic
  URL4 runtime.
- The root execution GET is single-shot; never infer idempotence from the method. An uncertain start
  follows only the existing capability and event stream, with no second execution GET, automatic
  `POST /runs` or new public Run ID. Recovery keeps the same trace, event and accounting identity.
- `stop_unconfirmed` uses the existing per-connection advisory error envelope, whose shape is
  unchanged. It is not a run event or a telemetry signal.

### Migration timing

- Hold every C14 product migration in `runs/` until the generalized X4 PostgreSQL authority
  qualification and the generalized X5 broker claim-fault qualification both pass on the same exact
  schema candidate. X4 covers the generalized key for both admission kinds, durable transaction
  visibility, worker authorization and cleanup. X5 exercises actual delivery, restart and recovery
  beyond the broker deduplication window. Earlier run-keyed X4 and partial X5 results do not
  qualify that schema.
- This adds qualification before the product migration inside the Unit 6 sequence. It moves neither
  activation nor prepared-input parity out of Unit 6. The migration and its SQLite and PostgreSQL
  tests still land before their reader, readers before `router-input-ref-v1` is advertised (C12),
  and the SDK writer last.
- A released migration runs before install or upgrade even while the feature is dormant, so it is
  not inert: verify the previous Engine against the expanded schema for rollback. Landing the
  migration activates nothing.

### Qualification before activation

Prepared admission stays dormant, and `router-input-ref-v1` unadvertised, until each gate passes.
Gates 1 and 3 run on the qualified hosted profile. Ordered queue doubles prove order and error
mapping only; they do not qualify these availability and redelivery claims.

1. **Hosted non-replay.** Through every hop in front of the App (edge, any tunnel in front of the
   origin, ingress), inject each fault in turn: the first start response lost after publication, a
   transport reset, and a `start_unconfirmed` answer. Correlate at the App and at the client:
   exactly one execution GET reaches the Engine, one admission is used and recovery reads the
   original stream. Any replayed execution GET that reaches the Engine fails the gate. A repository
   chart without a retry directive is not evidence.
2. **Duplicate refusal**, separate from gate 1: a repeated execution GET gets `409`, makes no new
   enqueue and leaves the first execution unchanged, after its terminal state and stream reclaim,
   beyond the broker deduplication window and after an App restart.
3. **Ordinary stop under unrelated marker load.** At the actual App, database and queue limits,
   saturate unused-marker work from one traffic class. Ordinary queued and running work must still
   stop through HTTP and through an already connected WebSocket, and stops of admitted prepared
   executions must not spend the unused-marker budget. No success response is allowed when the
   required durable state or the ordinary stop was not established. A global marker cap alone fails
   this gate. The candidate mechanism, verified caller isolation at ingress plus bounded
   unused-marker storage and reserved stop capacity at the shared resources, is qualified here, not
   fixed. Automatic admission pause and new token semantics are not part of this contract.
4. **Lost acknowledgment and worker loss.** When the database commit applies but the App loses its
   acknowledgment, a repeated stop still drives the queue stop, and a named durable owner completes
   it if the client disappears. A worker killed after accepting a stop and before its terminal
   frame must not let redelivery or recovery dispatch new paid work for that admission.
5. **Same-topic identity.** An ordinary and a prepared submission on one topic never let recovery
   read the other's events as its own, across restart and different App replicas. Local queue state
   is not proof of identity.
6. **Withdrawal.** Withdraw prepared admission across the fleet before the drain cutoff, then stop
   and recover already accepted work.
7. **Event delivery after admission.** Before activation, separately specify and verify how the
   committed outcome reaches an attached subscriber and a reconnecting client when worker frames
   disagree with it. Cover the wait bound, SDK outcome and billing indication for each winner.
   The pending HTTP response rules and the database settlement checks do not qualify this path.

**Not fixed here:** the overload mechanism and its limits, the `Retry-After` values, the marker time
bound, the retention horizon and quotas (input-leaf decision), the preparation wire (candidate
above), and the C11 presentation of reserved input codes.

## C15 — Kinds, topology, stored results and reports (Units 6 and 7)

- `router` joins every closed-kind consumer the E4c `gate` kind touches: `recipe.py:113-163`,
  `_surface/lowering.py:525-532`, `_surface/rebuild.py:286-293`, `_surface/render.py`,
  `_evaluation/candidate.py`, `_evaluation/model.py:392-399`, `_evaluation/topology.py`,
  `_evaluation/url4.py`, `url4.py`, `report.py:61` and `:865-872`, `accounting.py:335`, `_ui/cards.py`
  and `_ui/branch_view.py`. Cascade tier normalization admits a Router wherever it admits `sf.Model`.
  A signal line directly after a Router is refused before submission (Router v1 publishes no signals).
- Recipe metadata (Unit 6, root only). The compiler records a root Router in the Candidate's
  `_sf_recipe` source as one closed node, encoded like every other node
  (`_evaluation/topology.py:389-391`):

  ```text
  {"binding": "router_N_block", "calls": Calls, "kind": "router", "name": str}
  Calls = {"candidates": [model_N, ...], "classifier": selector_N | null,
           "default": model_N | null, "synthesizer": synthesis_N | null}
  ```

  Every `N` is one-based ASCII (`[1-9][0-9]*`). The node's `N` names the occurrence's C4 block;
  the Router binding `router_N` is derived from it and not stored. `calls` holds 1-32
  candidates (C16), repeats no binding, and equals, by value, the `Calls` of that occurrence's
  ADMIT intent, `router-spec.v1` or `router-spec-ref.v1` (C2). `name` is the Router's name (C1). The
  node holds no `D`, revision, label, model, prompt, policy, `select`, `quorum` or `optional`; `D`
  stays in the inline envelope or, for a prepared Router, in `router_definitions`.

  The binding patterns do not change. `TOPOLOGY_BINDING`, `FINAL_BINDING`, `OPERATION_BINDING`
  and `GATE_BLOCK` (`_operation_bindings.py:8-29`) keep their alternatives, and
  `router_N_block` is still not a topology binding. The SDK's
  `test_only_a_router_join_is_an_operation_binding` (`tests/test_router_result_reader.py:115-121`)
  and `tests/unit/test_binding_pattern_conformance.py` run unchanged. A closed list of readers
  takes `router_([1-9][0-9]*)_block` (ASCII) as a node binding: the Router root (rule 2), a direct
  member of the root Fusion (rule 2a) and, each from its own leaf, the `decision` of a generated
  Gate, a Router at the end of a Recipe and a Router tier (the three blocks after rule 6). One
  block-to-JOIN helper beside
  `gate_join` (`:32-36`) maps `gate_N_block` to `gate_N` and `router_N_block` to `router_N`;
  `router_N`, `router_N_admit` and `router_N_decide` are never a final binding. Both decoders
  (`url4.py:157`, `_evaluation/url4.py:369`) accept a Router node only when these hold, checked
  in this order so that each refusal comes from its own rule:
  1. The existing metadata rules: exactly one `_sf_recipe`, with the keys `schema` and `recipe`.
  2. The node is the topology root. The metadata decoder takes a Router root before it calls
     `_decode_node` (`_evaluation/topology.py:383-386`). Anywhere else the node reaches
     `_decode_node`, whose `_binding` (`:536`) refuses `router_N_block` (`:913-917`) before the
     closed dispatch (`:537-546`), so a Router node as a Pipeline stage, a Fusion member, a
     corrective node or a Gate panel (decoded at `:845`, before the Fusion check) stays refused
     until Unit 7 (C18), whose first leaf accepts only a direct member of the root Fusion (rules 2a
     to 6 for a member, below). A Router node that is itself the `panel` of a Gate stays refused in
     every leaf; the separate key `decision` is defined below. The node has exactly its four keys
     and the four `Calls` keys and carries
     no `optional` (the Router decoder refuses it itself, since `_decode_node` would strip it
     before dispatch, `:530-533`). `name` is non-blank text. The binding is `router_N_block`;
     `candidates` is a list of 1-32 `model_N`; `classifier` is `selector_N` or `null`, `default`
     `model_N` or `null`, and `synthesizer` `synthesis_N` or `null`; each is a full match, and no
     binding repeats across the four fields.
  3. The Candidate intent is exactly `$router_N_block` for the node's `N`, that source exists,
     and its JOIN `router_N` is a decoded call. Both `_final_binding`s (`url4.py:304-324`,
     `_evaluation/url4.py:537-555`) take this branch for a Router root, before their
     `FINAL_BINDING` match.
  4. The block holds exactly one ADMIT call: bound `router_N_admit`, on
     `/ensemble/router/v1/admit`, with exactly the one parameter `binding=router_N` (C4) and a
     literal intent in one of the two C2 forms: at most 64 KiB (C16) and strict JSON, with no
     repeated name, `NaN` or infinity. An inline intent has exactly the keys `schema`, `router`,
     `revision`, `revision_scheme`, `calls` and `definition`, with `schema`
     `screamingface.router-spec.v1`, and its `D` is `definition`. A prepared intent has exactly
     the keys `schema`, `router`, `revision`, `revision_scheme`, `calls` and `definition_ref`, with
     `schema` `screamingface.router-spec-ref.v1` and C2's closed three-key `definition_ref`. Its `D`
     is the `definition` of the stored `router_definitions` row (below) whose `binding` is
     `router_N`; that row's `revision` equals the intent's `revision`, and the raw canonical C3
     bytes of that `D` hash to `definition_ref.sha256`. The prepared ADMIT bindings of the `url4`
     equal the row bindings exactly: a row for no ADMIT or for an inline ADMIT, and a prepared
     ADMIT without a row, are refused. A decoder given no stored `router_definitions`, as for a
     bare `url4`, refuses every prepared intent here, and no decoder reads an input source, a
     frozen copy or the network for `D`. Either form then passes the checks the Engine's ADMIT
     makes (C2), a prepared intent through its rebuilt `R`: `R` at most 65,536 UTF-8 bytes (C16);
     `revision_scheme` `router-definition-v1`, `router` `router_N`, and `revision` `sha256:` with
     64 lowercase hexadecimal digits; `calls` equal to the node's `calls` in every value, order and
     `null`; a `D` that passes `check_definition` (`_evaluation/router_definitions.py`) and carries
     a `router-policy`; a `classifier` binding exactly when `D` has an LLM classifier, one
     candidate binding per candidate, and `default` and `synthesizer` `null` exactly when `D`'s
     are; and a revision that recomputes from `D` (C3).
  5. The Router topology walk below yields exactly the parsed calls, with equal context
     dependencies, and each call passes `_require_call_kind` (`url4.py:541-564`) with the gated
     bindings below.
  6. The Recipe rebuilt from `D` and the node's `name` recompiles to the same bytes in its
     original carrier (`_require_recompiles`, `url4.py:383-400`), always, as for a Gate
     (`_has_gate`, `url4.py:487-490`): an inline Router to its `router-spec.v1` intent and a
     prepared Router to its `router-spec-ref.v1` intent, whose `definition_ref.sha256` the
     recompile derives from the row's `D` and never copies from the `url4`. The recompile is what
     proves the helper sources (classify, DECIDE, OPEN and the block layout). Like rules 1-5, it
     reads no input source, frozen copy or network, so a stored prepared result decodes the same
     after its source has expired or been removed.

  **A Router member of the root Fusion** (Unit 7, first leaf). Rules 1 to 6 stay as written for a
  Router root. When the root is a Fusion, both decoders also accept a Router node as a direct entry
  of its `members`, checked in this order:
  - 2a. Position. The entry is the closed four-key node of rule 2, with no `optional`. At every
    other position, except as the `decision` of a generated Gate, below, and for a node that is not
    complete, the refusal and its type stay.
  - 2b. Recognition only. The metadata reader checks each node alone. Overlap between members, the
    enclosing shape, the calls and `D` belong to the later rules, so a complete Router node below
    the root stays recognizable for the chat check (C12) whatever surrounds it.
  - 2c. Once one Router member is accepted, a later metadata refusal in the same Fusion keeps its
    message and is raised as the Router-below-root refusal.
  - 3. The result is the result of the writer: `synthesis_N` when the writer is a Model, else the
    binding the writer Recipe itself ends in, such as `model_N` or `gate_N_block`. The result of a
    member, or a Router block, JOIN or member read, is never that result.
  - 4b. Occurrence. For the Router at one-based position `i`, rule 4 runs with its block looked up
    directly in the panel slot `member_i`, never by a search over every slot. Its ADMIT intent is
    in either form of rule 4, and one Fusion can hold inline and prepared members. The stored rows
    are held to the whole Candidate once, before any slot: its prepared ADMIT bindings equal the
    row bindings exactly. Each prepared ADMIT is then proved by the row of its own binding, so a
    row never proves another member. The same binding set counts an ADMIT inside an `iterate` body,
    which adds no Router position: rule 2a still refuses a Router there. Rows with a root Fusion
    that has no Router member, or with any other root but a Router, are refused. All of these
    refusals are `URL4 Candidate has an invalid Router definition`. This is read-back only:
    authoring a member with a prepared definition stays refused (C18 Placement refusals). Its `D`
    has `select` `one` and a `null` synthesizer. A `D` with `select` `all` is refused here, before
    rule 5, with `URL4 Candidate has an invalid Router definition`.
  - 4a. Shape. The root is not `optional`; no member is or holds a source, or is a skip-Gate. The
    writer is any Recipe without a Router that `sf.Synthesize` accepts, and never a reducer.
    Exactly one top-level `panel_P` holds the member blocks, and its slots are exactly
    `member_1` to `member_k` for `k` members. A shape that breaks any of these is refused, before
    rule 5, with `URL4 Candidate has an invalid Router definition`.
  - 4c. Member edge. A slot depends on the JOIN `router_N` only when its intent is exactly
    `$router_N_member` and it directly holds one `router_N_block` and one `router_N_member` call:
    `/ensemble/router/v1/member` with exactly `binding=router_N`, the context `$router_N_block` and
    an empty intent (C18). Any other slot gives no such edge, and rule 5 refuses it. This is no
    reference form: the shared binding patterns do not change.
  - 5. The walk yields exactly the parsed calls. The writer's context dependencies are the member
    results in member order, a Router's being `router_N`.
  - 6. The whole Fusion, each Router rebuilt from its checked `D` and node `name`, recompiles to the
    same bytes, always, whatever policy the `url4` shows. Each ADMIT is written in its own original
    carrier: the reference form exactly for the bindings that have a stored row, and the inline
    form for every other member.

  The next three blocks pin the remaining placements of C18. Each takes effect with the leaf it
  names; until then rule 2a refuses its Router node. File:line in them is at `b3e0db6af`.

  **A Router decision of a generated Gate** (Unit 7, Pipeline stage leaf). The stages after a
  Router compile as the `then` of one generated Gate (C18). Its node is closed:

  ```text
  {"binding": "gate_G_block", "decision": RouterNode, "kind": "gate", "name": "gate",
   "otherwise": "abstain", "then": Node}
  ```

  `G` is one-based ASCII and `RouterNode` is the closed four-key node of rule 2. The one further key
  is `selectors`, a non-empty list. Rule 2d itself refuses an empty one, because `_decode_selectors`
  (`_evaluation/topology.py:1189`) accepts it. Rules 1 to 6 stay as written for a Router root
  and for a member. Both decoders check a `decision`, in this order:
  - 2d. Position and form. The Gate is the last stage of a `pipeline` node that is the root and not
    `optional`, or that is unnamed and is itself the `then` of another Gate this rule accepts.
    `panel` beside `decision`, `optional`, a word as `then`, any other `otherwise`, any other name,
    an empty `selectors` and any other key are refused with
    `URL4 Candidate has invalid Gate topology metadata`. The raw node is checked, before
    `_decode_node` strips `optional` (`_evaluation/topology.py:728`). `_decode_gate`
    (`_evaluation/topology.py:1153`) keeps requiring a Fusion under `panel`.
  - 2e. Chat type. Once a complete Router node is read under `decision`, a refusal of its position,
    of its Gate or of anything later in the metadata keeps its message and is raised as the
    Router-below-root refusal, as in rule 2c.
  - 4d. Occurrence. The scope of a Gate is the one source list that directly holds its
    `gate_G_block`: the sources of the Candidate, or, for a Gate in the `then` of a generated Gate
    `gate_H`, the body of the `gate_H_then` iterate. Rule 4 runs on the one `router_N_block` that
    this same list holds. A block of that name in any other scope does not count, a second one in the list is
    refused, and no two Router nodes of the Candidate share one `router_N`. `D` has either `select`.
  - 4e. Link. The spec of `gate_G` has `kind` `panel`, `when` `answered eq true`, `then` `recipe`,
    `otherwise` `abstain` and `panel` exactly `{"binding":"router_N"}`; DECIDE and JOIN carry the
    same spec; and `r1` of its AFTER is `$router_N_block`. A Candidate that breaks rule 4d or 4e is
    refused, before rule 5, with `URL4 Candidate has an invalid Router definition`.
  - 4f. Edge. Inside the `then` of that Gate, at any depth, a call that reads `$router_N_block`,
    directly or through a `$context_N`, has the context dependency `router_N`. Anywhere else the
    reference gives no edge and rule 5 refuses the call. The shared binding patterns and the member
    edge of rule 4c do not change. The AFTER reference only orders the Gate: it is no parsed call.
  - 4g. Stored rows, read-back only. Rule 4b stays as written for a root Fusion. A Candidate whose
    root is a `pipeline` with an accepted `decision` also takes stored `router_definitions` rows,
    held to the whole Candidate once, before any Router is checked: its prepared ADMIT bindings
    equal the row bindings exactly, each prepared ADMIT is the ADMIT of an accepted Router position,
    and no binding has two prepared ADMITs. Each prepared ADMIT is then proved by the row of its own
    binding. A root Fusion with a Router member is held to the last two conditions from the same
    leaf: today a repeated prepared ADMIT, or one only in an `iterate` body that is no Router
    position, passes the set comparison (`_evaluation/router_stored.py:86`) and is refused later.
    All of these refusals are `URL4 Candidate has an invalid Router definition`. Authoring a prepared
    Router below the root stays refused (C18 Placement refusals).
  - 5d. Calls. The walk yields exactly the parsed calls, with the edges of rule 4f. Each Router's
    calls, names and synthesizer kind come from its own checked `D`, and each synthesizer call names
    its own Router in `router_floor`.
  - 6d. The whole Recipe, each Router rebuilt from its checked `D` and node `name`, recompiles once to
    the same bytes, always, each ADMIT in its own original carrier. A constructor that refuses the
    rebuilt Recipe, such as a corrective loop as a `then` stage, is
    `URL4 Candidate does not match its Recipe metadata`, never a raw `TypeError`. A budgeted `url4`
    that holds a Router is refused with that message until the budget leaf.

  Names. `router_N`, `model_N`, `selector_N`, `keywords_N`, `synthesis_N` and the subset `panel_N`
  come from the Candidate-wide counters, so two subset Routers never share a name. A root Router and
  a Fusion with Router members keep their bytes. The generated Gate opens its Gate tree before it
  compiles its decision, so in a Router with a RegexClassifier followed by a `sf.Gate` with a
  RegexClassifier the Gate tree takes `keywords_1` and the Router `keywords_2`. `Candidate.models`
  lists the models of the decision Router (candidates, default, synthesizer) before those of `then`,
  equally on compile and on replay.

  **A Router at the end of a Recipe** (Unit 7). A Pipeline has the binding of its last stage
  (`_evaluation/topology.py:835`) and a Fusion that of its writer (`_evaluation/topology.py:900`), so a
  Recipe that ends in a Router ends in `router_N_block`. Both decoders accept the closed four-key node,
  with no `optional`, as a further exception to rule 2a, at these positions only:

  | Position | Leaf |
  |---|---|
  | The last stage of a `pipeline` that rule 2d would accept, or the whole `then` of a generated Gate | Last stage |
  | The whole `then` or `otherwise` of a chained Gate | Gate branch |
  | The `synthesizer` of a root Fusion with no Router member | Fusion synthesizer |

  A chained Gate is the root Gate or the whole `otherwise` of a chained Gate: a `sf.Cascade` lowers to
  that form, one Gate per line. A generated Gate is not a chained Gate. Which Recipes an author may write
  is the narrower rule of C18 Placement refusals.
  - 2f. Binding. Each `pipeline` or `fusion` node that ends in this Router has the binding
    `router_N_block` too, and no other node has it. `TOPOLOGY_BINDING` and `FINAL_BINDING` keep their
    alternatives. Rule 2e applies.
  - 3f. Result. The scope of the Router is the one whose intent is exactly `$router_N_block`: the
    Candidate, or the `iterate` body of the branch. Its block is looked up only in the sources of that
    scope, and the result is read by the block-to-JOIN step of rule 3 (`router_final_binding`). An
    intent that names a block of an inner or a foreign scope is refused.
  - Rule 4, on that block, and rules 4g, 5d and 6d then apply. For rule 4g, a root `pipeline` or root
    Fusion that ends in such a Router counts as the `pipeline` root does, from the leaf of its row. A
    root Gate does not: stored rows stay refused there, as in rule 4b, whichever branch holds the
    prepared Router. The last tier of a `sf.Cascade` is such a branch, the last `otherwise`; a Router
    tier before it is not a branch, and its own rule below refuses a stored row.

  **A Router tier** (Unit 7, Cascade leaf). A bare Router tier before
  `sf.escalate_if(sf.unanswered())` is the only member of the Fusion under the `panel` of its chained
  Gate (C18). That Fusion has `quorum` 0 and a `sf.Vote` reducer. Only there, the Router node carries one
  further key, `"optional": true`, and its slot is the slot of rule 4c with `;optional`. The marker
  belongs to that slot of the internal `FusionNode`, never to the public `sf.Router`; the node and the
  slot must agree, and rule 6 proves it. Rules 4 and 4c run in the slot `member_1`, and the Vote has the
  context dependency `router_N`. A tier takes no stored row: a prepared ADMIT there is refused. Rule 2e
  applies: once the complete tier node is read, any later metadata refusal, one of an enclosing Gate
  included, keeps its message and is raised as the Router-below-root refusal.

  The node stays closed for both synthesizers. A `sf.Vote` synthesizer is a combine call, which
  the walk must know before it checks the call (`_require_call_kind`), so the walk takes the
  synthesizer's kind from the `D` that rule 4 checked, never from the node (the walk extension:
  neither the node nor the envelope writes the kind). Rule 4 admits a Vote `D` only in the shape
  of the approved Vote panel golden (C4): a numeric `quorum`, no `default`, `extract` and
  `normalize` both present with the op names `last_line` and `text` (any version) and empty
  `args`, and a synthesizer call on the combine route. It refuses every other Vote `D`,
  `extract: null` included. The Router rebuilt from `D` keeps `D`'s pinned op ids, so rule 6
  recompiles with them; a `D` pin that the url4's own pins do not hold is refused there.
- Router topology walk. `_TopologyWalker` (`_evaluation/topology.py:196-223`) gains one Router
  branch, so a Router never reaches the Fusion fallthrough; the branch reads the node, and the
  synthesizer's kind from the checked `D`. Its leaves, in this order and each named after the
  Router, are: the classifier (role `selector`), each candidate in author order and then the
  default (role `model`), the synthesizer (role `synthesis`; kind `model` for a Model, kind
  `reducer` for a `sf.Vote`, whose operation kind and label suffix are then `combine`), and the
  JOIN `router_N`, with a new role `router` whose operation kind and label suffix are `router`
  (`_operation_shape`, `:134-155`), as a Gate JOIN's are `gate`.
  - Context dependencies: none for any leaf. A Router call reads `$router_N_admit.input`, which
    is no reference (`_references`, `url4.py:271-275`: `REFERENCE_END` rejects `router_N`
    followed by `_admit`), and OPEN helpers. Either synthesizer reads `$router_N_floor` (C4: a
    Model as `outputs`, a `sf.Vote` as `panel`), which is no reference either (`REFERENCE_END`
    rejects `router_N` followed by `_floor`), so
    it adds no dependency. Only the FLOOR helper reads `$panel_N`, and FLOOR is no parsed call.
    So a later change that lets a panel slot contribute its source (`_panel_dependencies`,
    `url4.py:250-268`) does not reach the synthesizer; rule 5's expectation changes only if the
    FLOOR binding becomes a reference.
  - Operation dependencies are the DAG edges: the classifier, the candidates and the default have
    none, the synthesizer depends on the candidates in author order, and the JOIN depends on
    every `calls` binding in leaf order.
  - Upstream operations (Unit 7, each placement leaf). A Router that reads an earlier stage, or the
    members of a Fusion as its writer, puts those operations on its JOIN alone, first in
    `depends_on` and before its own calls, as a Gate JOIN carries its input edge
    (`_evaluation/branch.py:895-907` at `b3e0db6af`). ADMIT is no operation, so no other edge would
    record them. In `a >> r1 >> r2 >> b`, `op_router_1` starts with `op_model_1`, the operation of
    `a`, and `op_router_2` with `op_router_1`. The accounting check compares `depends_on` exactly
    (`_owned`, `_evaluation/router_member_accounting.py:83-94` at `b3e0db6af`), so it takes this
    order in the readers leaf.
    The JOIN of a generated Gate depends on its `router_N` and then on the result of its `then`.
  - A `RegexSelector` Router has no classifier call: its KEYWORDS call is bound `keywords_N`, as
    an E4c Gate binds it (`_evaluation/branch.py:386-387`), which is no operation binding, so
    it is neither a parsed call nor a leaf and `Calls.classifier` is `null`. A KEYWORDS call
    bound `selector_N` is a parsed call with no leaf and fails rule 5.
  - Call shapes stay role-specific. Role `router` requires exactly `ensemble/router/v1/join` with
    the one parameter `binding=router_N`; role `gate` keeps requiring `ensemble/branch/v1/join`,
    so neither JOIN passes as the other. The classifier passes as role `selector` does today.
    `_gated_bindings` (`url4.py:504-522`) adds a Router's candidates, default and synthesizer
    (a Model or a `sf.Vote`), because each runs only when the Router opens it, so its call
    carries its binding parameter first. A Model or synthesis call outside a Gate branch or a
    Router is still refused when it carries one. A `sf.Vote` synthesizer's combine call has its
    own check instead of the Fusion reducer guard: exactly the parameters `binding=synthesis_N`
    and `router_floor=router_N` (the Router's ADMIT binding), a spec whose `reducer` is `vote`,
    and no `signals` key in its context.
  - Gated bindings of a placed Router (Unit 7). A Router under `decision` adds the same calls:
    candidates, default and synthesizer. Its JOIN and its classifier count as gated only through an
    enclosing Gate. The readers leaf also makes the walk enter the query model of a source and the
    `context` sources of a model, which `_leaf_holders` (`url4.py:632-645` at `b3e0db6af`) leaves
    out: the generated `then` is the first Gate body that can hold a source, and there the compiler
    writes the binding parameter on the query model's call. The source call itself never carries it.
- Router replay. `_replayed_url4` (`_evaluation/url4.py:369-415`) recovers a Router Candidate
  as the compiler built it:
  - The dependency closure starts at the block's JOIN: the final binding goes through the
    block-to-JOIN helper (`:398`), and `_result_binding` (`_evaluation/topology.py:352-359`)
    uses the same helper, so `Candidate.models` is read from `router_N`.
  - Before `_dependency_closure` (`:558-574`), `_with_join_edges` (`:588-605`) gives each
    Router JOIN its walk operation dependencies, as it gives a Gate JOIN its own. A Router has
    no `_gate_selectors` entry (`:577-585`), and its JOIN's parsed context dependencies are
    empty, so without this step the closure holds only `router_N`.
  - The kind is `router` (`_CANDIDATE_KINDS`, `_evaluation/model.py:392-399`, as listed above).
  - `Candidate.models` (`_models`, `:608-633`) keeps call order and leaves out the JOIN route
    `ensemble/router/v1/join` and the Router's classifier call, by binding, so a candidate on
    the classifier's route still counts. A Gate keeps listing its selector routes. Because
    `required_models` is the union of `Candidate.models` (`_evaluation/compilation.py:80`), the
    listing-based availability check (`runner.py:936-951`) does not probe a route used only by
    the Router's `LlmSelector`. Keep that classifier's parameter assignment, including its
    `max_tokens`, so the SDK checks its details and access through `/v1/model-parameters` before
    registering the run (`_evaluation/model_parameters.py:45-102`). A bare HTTP 404 on this
    check keeps the existing `engine_contract_error` diagnostic, which does not name the route.
    Engine ADMIT still validates the classifier route independently.
  - The fixed-seed warning (`seeded`, `:406-414`, and `_own_seed_calls`, `runner.py:912-923`)
    leaves out the JOIN and the Router's classifier call; a candidate, default or synthesizer
    seed still warns, and a Gate selector keeps today's treatment.
  - The replayed operations (ids, kinds, labels and `depends_on`) and models equal the
    compiler's. The Candidate lists the declared alternatives; the stored result attributes only
    the calls that ran (below), as `client/router-recipes.md:395-396` distinguishes them.
- Stored results carry the completed C5 the way they carry the E4c Gate record. The in-process
  `OperationCall` (`operation_calls.py:30`, `decision` at `:66`) gains `router: RouterDecision | None`,
  and `is_provider` (`:69-72`) is false when it is set, so the record is never counted as a provider
  call. The wire `OperationOutput` (`benchmarks/contract.py:370`, `decision` at `:397`) gains `router`,
  excluded when `None` like `decision`, so a result without a Router stays byte-identical; the
  projection copies it where `_attributed` copies `decision` (`benchmarks/operation_outputs.py:221-265`).
  The operation projection admits the JOIN binding: `_BINDING`
  (`benchmarks/operation_outputs.py:62`) and the SDK pattern (`_operation_bindings.py`) add `router`,
  and the shared fixture `apps/screamingface-engine/tests/unit/data/combine_contract/binding_names.json`
  accepts `router_7` and rejects `router_7_admit`, `router_7_decide` and `router_7_block`, read by
  `apps/screamingface-engine/tests/unit/test_binding_names_fixture.py` and
  `packages/screamingface/tests/unit/test_binding_pattern_conformance.py`.
- A Router abstention marks its Case abstained. `final_operation_abstained`
  (`benchmarks/operation_outputs.py:144-156`, called at `benchmarks/invocation.py:92`) uses
  `_abstained_result` (`:159-171`) to read only `combine` and the Gate `decision` today; it also
  returns true for an operation whose `router.status` is `abstained`. `_final_reference`
  (`benchmarks/operation_outputs.py:186-201`) follows a root `$gate_N_block` to its JOIN through
  `_GATE_BLOCK` (`:64`, checked in `_gate_block` at `:204-218`); that pattern also admits
  `router_N_block`. A Router whose abstention
  is the Candidate's result, standalone or in every position where a Gate's abstention marks the
  Case today, then stores the Case as abstained with the empty answer (`abstained` on
  `CandidateInvocation`, `benchmarks/contract.py:437`), never as an answered empty string (C10).
  Positions inside a composition follow C18.
- Router operations are attributed like a Gate's. `_operation_bindings`
  (`benchmarks/operation_outputs.py:281`) enters a Gate block through `_GATE_BLOCK` in
  `_scope_sources` (`:356-376`) and parses gated iterate bodies named by `_GATE_ITERATE` (`:65`,
  `gate_N_then|else`) in `_gated_scopes` (`:322-342`). The block pattern admits `router_N_block` and
  the iterate pattern admits the Router's gated iterates (`router_N_sel`, `router_N_cK`, `router_N_d`,
  `router_N_panel`), so the JOIN record and every Router model call that ran become operations, and an
  unselected candidate, gated and never called, becomes none.
- The used definition snapshot stays with the result (`engine/routing-inputs.md:113-117`). An inline
  Router's `D` is the `router-spec.v1` intent inside the stored candidate `url4` (`report.py:328`,
  `:484`). A prepared Router's `D` is not in that `url4`, so a Router-bearing result, which is
  `screamingface.candidate-result.v2` (stored-result contract below), carries `router_definitions`:
  the prepared part of the run definition set (C9) as `[{"binding", "revision", "definition": D}]`
  sorted by binding, attached once per result outside the Benchmark aggregates and excluded when the
  run has no prepared Router. Every Router-free result stays a byte-identical
  `screamingface.candidate-result.v1`. The SDK `CandidateResult` (`report.py:314`) keeps
  `router_definitions` beside `url4`.
  The saved-run rebuild and the Recipe rebuild take each Router's `D` from its inline intent or from
  `router_definitions` by binding, and refuse a `D` whose recomputed revision differs from the stored
  one or from its C5 records. Reading a stored result never fetches an input source, reads a frozen
  copy or reruns classification. A bare `url4` with no stored `router_definitions` is refused for a
  prepared Router at rule 4 above, even while its source is still readable; no decoder or rebuild
  reads the prepared source to supply `D`.
- Stored-result contract. The result body's top-level `schema` is the only authority for its
  contract version: it alone selects v1 or v2. The `screamingface.saved-run.v1` manifest,
  `run.json`, HTTP headers, copy, download and report storage carry no contract version and do not
  change. The index and its receipt are derived from the body and are never an authority: the
  index stores the body's `schema` as read, and the version 2 receipt (Index receipt) names its
  contract only so that reuse needs an exact match with the body. Neither selects a contract for
  a body, and any disagreement means the index is not reused. A v1 body keeps today's index and
  receipt bytes. File:line citations in this bullet are at `27b8d9b42`, where the stored Router
  record readers exist.
  - Partition. `screamingface.candidate-result.v1` is every Router-free result, byte for byte as
    today, and never carries a Router key: a top-level `router_definitions`, or a `router` key on
    any Case Operation of the Case or of any Attempt, `null` included, is refused on every lane.
    Legacy v1 parsing is otherwise not tightened; a repeated top-level `schema` in a v1 inline body
    is not newly refused, which is separate legacy hardening. `screamingface.candidate-result.v2`
    has the v1 keys, an optional `router_definitions` and an optional `router` on any Case
    Operation, and carries at least one Router key: a non-empty `router_definitions` or at least
    one operation `router`. A v2 body with neither is refused. A reader decides the contract only
    after it has read the whole body, so the order of top-level keys never changes a verdict.
  - Raw rules, v2 only, on the exact bytes before any value is trusted. P1: strict UTF-8 with no
    byte order mark. P2: one JSON object, followed only by whitespace. P3: no repeated member name
    in any object at any depth, compared after escape decoding, a repeated top-level `schema`
    included. P4: no unpaired surrogate escape (`validate_unicode`,
    `_results/unicode_validation.py:13`). P5: no `NaN`, `Infinity` or `-Infinity` token, and every
    number with a fraction or an exponent converts to a finite binary64; integers keep Python
    integer semantics. A v1 body is not held to P1-P5.
  - Value rules, v2 only, after P1-P5. S1: each operation `router` passes `check_router_operation`
    and `check_router_decision` (`_evaluation/router_records.py:418-446`). S2: `router_definitions`
    passes `check_router_definitions` (`_evaluation/router_definitions.py:259`). S3: each record
    names its binding's row revision (`check_record_revisions`, `:272`). S4: the partition above.
    The Engine `CandidateResult` (`benchmarks/contract.py:624`, validator `:701-722`) enforces the
    same partition and value rules for both contracts.
  - Index receipt. For a v1 body the receipt beside `result.sqlite3`
    (`_results/index_integrity.py:18-41`) stays `{"version": 1, "source_sha256", "index_sha256"}`,
    byte for byte. A v2 body that passed P1-P5 and S1-S4 publishes `{"version": 2, "contract":
    "screamingface.candidate-result.v2", "source_sha256", "index_sha256"}`. An index is reused only
    when its receipt matches exactly and the `schema` stored in the index equals the receipt's
    contract, so a version 1 receipt is never trusted for an index of a v2 body. Anything else is a
    cold rebuild that publishes the receipt of the body's own contract. A v2 index is never changed
    in place: it is published with every table, and a missing table means a rebuild, never the
    legacy table upgrade in `_open_index` and `_save_stats` (`_results/cases.py:274-308`), which
    stays for v1 indexes only.
  - Old SDK. An SDK without the v2 reader fails closed on a v2 body on every lane with its existing
    unsupported-schema or unsupported-field error. Before failing it can leave a version 1 receipt
    over the index of a v2 body in a writable directory. The next read by a v2 reader rebuilds that
    index once, strictly, and restores the version 2 receipt.
  - Lanes. Inline, a live or replayed body in memory (`_evaluation/results.py:68-132`): a v2 body
    passes P1-P5 on its bytes, then S1-S4, once per decode. Disk, cold
    (`_results/cases.py:195-220`): the existing ticket check (`_engine/result_download.py:239-251`)
    and `validate_unicode` run first; the index build decodes each Case
    (`_insert_cases`, `:176-192`), applying S1, and records whether Router content is
    present and its `(binding, revision)` pairs. After the whole body is consumed, a v1 body with
    Router content is refused and nothing is published; a v2 body passes P1-P5 over the raw file
    in one streaming pass with bounded memory, then S2-S4, before its index and receipt are
    published. Disk, warm: an exact receipt reuses the index with no raw pass. Read-only: a
    directory without a usable index keeps today's fail-closed storage error for either contract;
    an indexed v2 result is read only through an exact version 2 receipt and is otherwise refused
    with nothing written and no temporary index; v1 keeps today's verification (`_readonly_index`,
    `:232-242`). Copy (`ResultStore.copy_run`, `_results/store.py:113`) and download keep the body's
    bytes, so the contract travels with them and a copied or downloaded v2 body is read strictly
    where it lands. One Evaluation may mix v1 and v2 Candidates; each body is read by its own
    contract.
  - Trust boundary. A ticketed result keeps the Engine digest as its authority
    (`reports.py:219-231`). A local inline saved run has no digest: nothing protects it from a local
    actor who can rewrite every unsigned file, and the contract version adds no such protection.
  - Engine writer. A separate v2 constant joins `CANDIDATE_RESULT_SCHEMA`
    (`benchmarks/contract.py:43`), which keeps its value because Benchmark revisions and imported
    fingerprints hash it (`benchmarks/medxpert/definition.py:119`,
    `apps/screamingface-engine/src/screamingface_engine_inspect/single_shot.py:627`). The held
    (`finish_result`) and parked (`finish_body`) builders (`benchmarks/result_builder.py:205-255`)
    derive the contract from content the same way: `_mark` keeps each Case's Router
    `(binding, revision)` pairs, and whether the Case holds a non-finite number, before
    `scoring_projection` drops them, so both builders run `check_record_revisions` on the same
    pairs and choose the same contract. A v2 body is encoded as strict UTF-8 with
    `allow_nan=False`, and a Router-bearing result with a non-finite value is refused with a named
    error. A v1 body keeps the bytes of `compact_json` (`benchmarks/result_body.py:22-25`), `NaN`
    included.
  - External readers. Studio stays v1-only and fails closed on v2: `checkCandidateResult`
    (`apps/screamingface-studio/frontend/src/lib/engine/run-result.ts:9`, `:473-481`) refuses any
    other `schema`, and Studio neither authors nor opens foreign Router runs. If that boundary
    changes, a strict Studio v2 reader lands before Studio can open a Router run.
    `screamingface.report.v1` stays additive (below), with no report version bump.
  - Rollout. First, the SDK reader: v2 on both lanes, the v1 Router-key refusal, the value rules,
    the version 2 receipt and the old-SDK repair, with nothing writing v2. Second, after the exact
    SDK reader candidate is approved, the dormant Engine writer above, advertising nothing (C12).
    Third, before activation, audit retained environments for v1 results that carry a Router key;
    any cohort found needs an explicit disposition and is never migrated silently. Confirm that raw
    URL4 Router execution cannot store an unreadable v1 Router body: once the Engine writer lands,
    every Router-bearing path, raw URL4 included, writes v2 whether or not `router-v1` is
    advertised. Fourth, `router-v1` is advertised only after the SDK and Engine readers and the
    decided fleet are qualified (C12). Landing a reader activates no writer and no capability.
    Rollback withdraws the capability, and readers stay deployed through any Engine rollback, so
    retained v2 results stay readable. An older SDK fails closed on them. The
    [test plan](test-plan.md#c15-stored-result-falsifiers) assigns falsifiers F1-F18 to the reader,
    writer and activation steps.
- Persistence. Every path that keeps a Router-bearing result keeps `router` and `router_definitions`
  in its v2 body. Engine and SDK lockstep readers, including saved-run consumers, ship before any
  writer (rollout above). C13 decoders and applicable strict external result readers must accept
  the new form, or refuse it by explicit scope as Studio does, before exposed writers.
  Keep readers through rollback. Neither stored reports nor legacy results are migrated.
  - Saved run: `sf.reports` keeps the Engine result body as `result.json` beside the
    `screamingface.saved-run.v1` manifest (`ResultStore.record`, `_results/store.py:98-105`, and
    `ResultStore._decode_manifest`, `:209-215`) and rebuilds the
    `CandidateResult` from it (`reports.py:302-315`), so the snapshot needs no manifest field. The
    strict `_candidate_payload` (`_evaluation/results.py:254-292`) admits `router_definitions` as an
    optional key of a v2 body only, as it admits `scores`, and `_candidate_result` (`:157-225`)
    passes it on. A v1 result body decodes as before.
  - Case operations: `router` follows E4c's `decision`. It is an optional key of the wire Case
    Operation (`_evaluation/results.py:501-511`) in a v2 body only, a field of `CaseOperation`
    (`case_result.py:335-336`) and exported only when set (`:377-380`). The C5 record and the Case
    Operation keep their versions; only the result body's contract changes.
  - `screamingface.report.v1`: `CandidateResult._export_fields` (`report.py:577-635`) writes
    `router_definitions` exactly when it is not empty. Every report without a prepared Router stays
    byte-identical, the pinned exports included
    (`packages/screamingface/tests/test_report_v1_identity.py:93`,
    `packages/screamingface/tests/test_e4c_report.py:225`, `:333`,
    `packages/screamingface/tests/test_report_v1_vote_identity.py:77`). The format stays
    `screamingface.report.v1`, additive as for `scores`
    (`docs/spec/2026-10-05-OME-1268-multi-score-benchmarks.md:194-199`); a v2 result exports into
    the same `report.v1`, and the stored contract version is not exported. Unlike the candidate keys
    emitted always (`report.py:599-600`), absence has one meaning here: no prepared Router. The SDK
    has no `report.v1` decoder (`report.py` only writes it; `_inspect_log/payload.py:106-111` is a
    one-way export), so its readers are the saved-run path above and external consumers, for whom an
    absent key means an empty list.

## C16 — Bounds (Units 5.1, 5.2 and 6)

The design requires validated bounds and rules out unbounded "configurable" values
(`client/router-recipes.md:147`). These are the bounds:

| Item | Bound | Basis |
|---|---|---|
| Candidates per Router | 1-32 | Equal to E4c `MAX_SELECTOR_LABELS = 32` (`_surface/selectors.py:29`) for one authoring limit; a choice target's own `limits` may be lower |
| Raw `ScoringClassifier` label | 1-64 UTF-8 bytes, no control characters | Target metadata may be stricter |
| Candidate description | 1-1,024 characters | |
| Classifier instructions | 1-4,096 characters | Below E4c `MAX_LABEL_PROMPT_CHARS = 16_384` (`_surface/selectors.py:30`) |
| Serialized `router-spec.v1` | 64 KiB | Checked by ADMIT and the SDK |
| Prepared definition: the rebuilt `router-spec.v1` envelope `R` (C2) | 65,536 UTF-8 bytes of the exact `R` | Checked by ADMIT, and by the SDK before upload with the bindings known at preparation and again before mint with the compiled bindings, never as the size of `D` plus a constant; separate from the `PUT` bound on canonical `D` (C14), so a preparable `D` can still be refused here. The literal `router-spec-ref.v1` intent keeps the 64 KiB bound above |
| Dynamic named-profile normalized `D` | 64 KiB of canonical C3 JSON | Checked at world validation; separate from the `router-spec.v1` envelope bound |
| Engine classifier catalog upstream response | 1,000,000 identity-encoded bytes inclusive | Bounded during read before JSON (C17), independent of catalog membership and C7 target limits |
| Router members in one Fusion | 1 and 3 qualified | Design; more needs its own limit and test |
| Definition-static Router declarations in one run | At most 256 literal sites; each occurrence binding once across the complete static carrier closure | Each site counts once by its carrier-text position, regardless of alias reference count, reachability or iteration row count. SDK refuses 257 before submission; Engine refuses duplicate/site 257 before prepared-source, copy/provenance, URL4/chat or Gateway I/O with `router_definition_invalid` (C9) |
| Router nesting | Candidates are Models only | Design |
| Inline question | Remaining encoded target budget for the actual compiled plan, subject to applicable input limits; larger needs an explicit C14 carrier | Root target limit is held below |
| Engine root request target | Unit 6 chooses an application limit below the smallest qualified server/parser envelope; SDK refuses before mint, Engine after auth with 414 only inside that envelope. At or above an outer parser ceiling, 400 may occur before the App/auth and is not an Engine 414 | `_require_q` (`rest/routes.py:246-254`) has no bound today; qualify Uvicorn protocol/parser choices with one-write and fragmented delivery plus the largest real Authorization/identity/trace headers. h11 bounds the whole incomplete request head, not the target alone; httptools differs. The mount's 8 KiB is not this contract |

Count final origin-form `path?query` bytes including a transmitted prefix. Use the constructed
request target in the SDK and raw path/query in the App, removing any ASGI-only `root_path`
addition exactly once. The SDK refuses before mint. The App checks after `VerifiedClaims` and
before query admission or scheduling, with a sanitized RFC 9457 414 when the request reaches it.
Keep the separate direct-mount and non-root contracts.

**Root limit hold:** the serving owner must approve `L` from a measured header/profile matrix on
the qualified server/parser and ingress, proving `L+1` still reaches auth and the App with margin.
An in-process CPython 3.13 Darwin probe with Uvicorn 0.52.3, h11 0.16.0 and httptools 0.8.0
tested a synthetic 8,192-byte Bearer payload plus identity/trace headers. Fragmented h11 passed a
target of 8,002 bytes and refused 8,003 before ASGI; httptools passed 65,535 and refused 65,536
for that fixture. This is parser evidence, not a deployed HTTP limit. Record pinned settings,
maximum representative headers and segmentation, then test `L−1/L/L+1`, pre-App refusals,
auth ordering, escaping and carrier parity. Do not choose a production value from the stand-in app.

None of these bounds is a token count; token-aware limits are enforced inside each target (C7). A
Unit 6 measurement may lower a bound; raising one is a contract change.

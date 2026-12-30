# Contracts: Router outcome inside compositions and the url4 at-most-one source

Base `31c1158e8`. Path conventions, design citations and the strict-record rule are those of
[contracts.md](contracts.md).

## C18 — Router outcome by position (Unit 7)

The design admits a completed Router as a Gate branch, Pipeline stage, Fusion member or synthesizer
and Cascade stage under each position's existing rules (`engine/router-execution.md:203-217`). An
abstention is a non-answer for Fusion quorum, makes a Cascade Case abstain unless a
`sf.escalate_if(sf.unanswered())` line follows (`:105-110`), stops a Pipeline before downstream
stages, and stays the taken Gate branch's result without opening the other branch. A required Router
failure prevents synthesis (`:322-325`). JOIN's node value cannot carry this alone: it is `""` for
an abstention (C4), and every consumer below reads `""` as an answer today. Each consumer therefore
reads the Router's status from the C5 record JOIN published for its binding, the way a Gate's JOIN
reads its decision call (`_recorded`, `world/branch.py:800-808`), never from the text.

`R` below is the abstain reason of C13: `no_selection` when `outcome` is `no_selection`, else the
synthesis reason. Both are `AbstainReason` values after C10. A root Router, and a Router as the
final Pipeline stage, set the Case outcome through `final_operation_abstained` (C15).

### Leaves of the remaining placements

The Engine readers of the placement forms below and the direct root Fusion member have landed. The
other placements land in the order of this table, one leaf at a time. "Pinned in" names the rules; until its
leaf lands, a placement keeps the refusal of Placement refusals below.

| Leaf | What it changes | Pinned in |
|---|---|---|
| Names and input | Candidate-wide counters for every name a Router writes; the call range of a Router block; the classifier input as a parameter. No Recipe is newly accepted and no byte changes | C15; Pipeline stage before the last |
| Readers | Every SDK reader of a Recipe, a node or a url4 text sees a Router under `decision`, before anything can write one | C15; test plan |
| Pipeline stage | A Router stage before the last: lowering, compile, decode and recompile, in one leaf | C15; Pipeline stage before the last |
| Last stage | A Router as the last stage of a Pipeline | C15 |
| Gate branch | A Router as `then` or `otherwise` | C15; Gate branch |
| Cascade | A Router tier; a last tier needs the Gate branch leaf | C15; Fusion member and Cascade tier |
| Fusion synthesizer | A Router as the writer; needs the names and last-stage leaves | C15; Fusion synthesizer |
| Budget | `sf.WithBudget` over all of these; last, so that it covers them | Budget |

Each of these leaves accepts a Router itself at its position. A Recipe that holds a Router, written at
that position, stays refused until a later leaf that pins nested placement. So does a Fusion with a
Router member combined with any other stage, block or Router placement. The budget leaf differs:
`sf.WithBudget` wraps the whole candidate, so it accepts every Recipe that is accepted as a root Recipe
when it lands.

File:line in this subsection and in every paragraph below that names one of these leaves is at
`b3e0db6af`, in `packages/screamingface/src/screamingface`.

### Gate branch

- Today `_call_result` (`world/branch.py:777-785`) gives the taken branch's result through
  `_terminal_answer` (`:741-752`) and `_no_branch` (`:755-766`). It reads only a nested Gate's
  `decision` and a combine's `combine` and calls every other call answered, so a Router branch that
  abstained is recorded as answered.
- Change: `_call_result` also reads `call.router`. Status `abstained` gives
  `GateResult(status="abstain", reason=R)`; `answered` gives answered. A failed Router raised in its
  JOIN, so the branch and the Gate fail. The other branch never opens.

### Pipeline stage before the last

- Today `_pipeline` (`_evaluation/candidate.py:1254-1297` at `b3e0db6af`) hands each stage's
  reference to the next one unconditionally, so a stage after an abstained Router would run on `""`.
- Change: the stages after a Router compile as the `then` recipe of an E4c panel Gate. Its decision
  call is that Router's JOIN, its condition is the one a Cascade line uses (`answered`,
  `_surface/lowering.py:301-305`), and its `otherwise` is a word body that makes no call.
  `_panel_reading` (`world/branch.py:639-643`) refuses an answered gate whose decision call has no
  `combine`; it also reads `call.router.status`. When the Router did not answer, `_panel_choice`
  (`:610-629`) wants no branch and `_joined` (`:707-728`) calls `_no_branch`, which copies the
  Router's result through `_call_result`: the later stages make zero calls and the Pipeline abstains
  with `R`. A failed Router fails its JOIN, on which the Gate and every later stage depend.
- The existing combine rule does not change: a combine abstention inside a Pipeline still hands `""`
  to the next stage (E4a AB-D2, `docs/spec/2026-10-02-e4a-gap-closure/prd/abstain.md:80-82`). The
  new rule applies to a Router stage only, because the design states it for Router.

**SDK form** (Pipeline stage leaf). Lowering makes the generated Gate in `_chain`
(`_surface/lowering.py:444-456`), before the compiler scans a Gate tree for selectors. The Router is
the `decision` of the internal `BranchNode`, never its `panel`; C15 pins the node. The condition value
is the Boolean `true`, checked by type, because `1 == True` in Python. A second lowering of the
result returns it unchanged.

| Authored | Lowered stages | `then` |
|---|---|---|
| `r >> m` | `[Gate(r)]` | `m` |
| `a >> r >> b >> c` | `[a, Gate(r)]` | An unnamed Pipeline of `b` and `c` |
| `r1 >> r2 >> m` | `[Gate(r1)]` | An unnamed Pipeline of the one stage `Gate(r2)`, whose `then` is `m` |
| `r1 >> r2` (last-stage leaf) | `[Gate(r1)]` | `r2` |
| `r >> sf.Pipeline([b, c], name="x")` | `[Gate(r)]` | The named Pipeline |

The outer chain stays a `pipeline` node even with one stage.

- Name. An unnamed chain takes its name from its lowered stages (`_surface/chain.py:372-378`), so
  `r >> m` is named `gate` and `a >> r >> m` is named `a->gate`. A chain the author named keeps that
  name. `Candidate.name` is this lowered name on compile and on replay.
- Depth. Each generated Gate is one of the eight Gate levels, so one more Router stage in front of a
  tree at the limit is refused at compile with the existing `ValueError`
  `sf.Gate nests at most 8 deep` (`_evaluation/branch.py:250-251`).
- Selectors. A `sf.Gate` after a Router keeps the rule of a `sf.Gate` after any stage: its selectors
  read the Case `$input`, and its branch recipes read the Router's answer. A Router after a stage
  classifies that stage instead: ADMIT reads the stage reference. One Gate tree spans the whole `then`,
  so two later Gates with one LLMClassifier share one call. The call is placed inside the closed
  `then` and is not made when the Router abstains. KEYWORDS stays at the tree top, runs on every Case
  and is present even when the tree has only LLMClassifiers.
- Sources. The generated `then` is the first Gate body that can hold a source, because an authored
  Gate branch refuses one. `SOURCE_AFTER_STAGE` (`_surface/source_positions.py:23-28`) is unchanged. The
  terminal of the generated `then` is checked as the root is: when it is a source call, compile raises
  the `ValueError` `a sf.DataSource is not an answer: a recipe must end with a model step or a block`
  (`_evaluation/candidate.py:79-81`). A source call is no model call and is not counted in
  `calls.then`; the query model of a source is. The body has its own source reuse scope: a source
  compiled inside `then` is never reused outside it, and one from outside may be reused inside.
- Corrective loop. No new support. A loop written as a stage keeps the `TypeError`
  `Pipeline stage must be a model route, a sf.Model or a sf.Pipeline` (`recipe.py:132-133`), and a loop
  as a Gate body keeps the `ValueError`
  `a sf.Gate cannot sit inside a sf.CorrectiveLoop, and a sf.CorrectiveLoop cannot be a sf.Gate branch`
  (`branch.py:38-41`). Metadata that puts a loop in the generated `then` is refused by C15 rule 6d.
- Skip members. `r >> sf.Fanout([skip members]) >> sf.Synthesize(m)` compiles with the selectors listed
  on the generated Gate only; the order of `Candidate.models` for it is the walk of that Gate.

**Call range.** The compiler registers the model-call range of a `router_N_block`, which `calls.then` and
`calls.otherwise` of an enclosing Gate add up; today the block counts as zero calls
(`_evaluation/branch.py:990-1005`). `e` is 1 for an LLMClassifier and 0 for a RegexClassifier or a
scoring classifier, whose classify call is no model call (`_evaluation/branch.py:1031-1032`). `k` is
the number of candidates.

| `select` | Minimum | Maximum |
|---|---|---|
| `one` | `e`, or `e + 1` with a default | `e + 1` |
| `all` | `e`, or `e + 1` with a default | `e + k`, plus 1 with a Model synthesizer |

The default and the selected candidates never run in the same Case, so the maximum does not add them.
No Gate reads the range of a root Router, so its bytes do not change.

### Fusion member and Cascade tier

- Today a Fusion whose members are all required under quorum `"all"` compiles without a panel
  (`_compile_fusion`, `_evaluation/candidate.py:492-508`), and its synthesis context lists every
  member's reference as `outputs` (`_fusion_context`, `:1157-1160`). The panel path (`:509-563`) and
  the skip-member panel (`_skip_panel`, `_evaluation/branch.py:314-356`) count every slot that
  resolved, `""` included (`_gather`, `packages/url4/src/url4/dag/nodes/_shared.py:214-238`). The
  skip-member `selection` (`combine/spec.py:685-704`) is read only by a reducer or writer, so it
  cannot serve a Model synthesizer.
- Change: a Fusion with a Router member always compiles through a panel. The Router member's slot
  keeps its `member_i` name, expands, and carries the at-most-one mark (C19); its value is the
  Engine's member read of that Router's binding. The read waits for the Router's JOIN and answers
  from the C5 record JOIN published for that binding, never from the text: a JSON array with no
  element when the status is `abstained`, and with the answer as its one element when it is
  `answered`. An abstention therefore contributes
  no source and no failure: url4 leaves it out of `quorum` and out of both panels, and no
  synthesizer reads it. An answer contributes `member_i: answer` like any member, `""` included. A
  failed Router failed its JOIN, so its read fails and the member's `required` or `optional`
  applies.
- Quorum stays the enclosing Fusion's. Under quorum `"all"`, one abstained Router ends in
  `quorum_not_met` with no synthesis call. Under a numeric quorum, the members that answered are
  synthesized when they meet it, else `quorum_not_met`. Under the skip-member floor an abstained
  Router counts as selected and unanswered (`_check_floor`, `combine/endpoint.py:1599-1612`).
  `required` and `optional` decide only what a Router failure does, unchanged: a required Router
  failure fails the Fusion.
- A Cascade tier needs no rule of its own. A bare Model or Router tier before
  `sf.escalate_if(sf.unanswered())` becomes `Fanout([value]) >> Vote()` with optional members and
  quorum 0 (`_surface/cascade.py:211-214`, `:222-236` at `b3e0db6af`). An abstained or failed Router
  leaves the panel empty, the Vote abstains `no_votes` (`combine/endpoint.py:491-494`) and the answered
  gate runs the next tier. A bare tier before any other line is refused
  (`_surface/cascade.py:212-213` at `b3e0db6af`), and a Router as the last tier is a Gate branch.
- "No rule of its own" is about the outcome. In the SDK the Cascade leaf wraps a bare Router as it wraps
  a bare Model, only under `sf.unanswered()`. An abstention is absent through `;expand`, but a failure
  is absent only when the slot is `;optional`, so the tier's member must carry that mark. The public
  `sf.Router` has no such field and gains none (`_surface/router.py:162`): the mark is on the slot of
  the internal `FusionNode`, and C15 pins how the node and the slot carry it. A test with an abstention
  alone does not prove this leaf. The generated Vote may close this one block; an authored
  `sf.Fanout([router]) >> sf.Vote()` stays refused. A Router tier with a prepared definition or
  `select="all"` keeps the member messages of Placement refusals, as member 1. Each later tier is the
  `otherwise` of the Gate before it (`_surface/cascade.py:138-141`), so a Router may be any tier: the
  refusal of a Recipe that holds a Router is for a Gate the author wrote, not for these Gates.

### Budget

Under `sf.WithBudget`, the enclosing E4c decision treats one Router branch or tier as one optional
branch with its authored `sf.Estimate`; it never budget-gates the classifier, selected Models or
internal synthesizer separately (`engine/router-execution.md:111-117`). A branch refused before start
records `budget_refused` and makes zero classifier/model calls. Once started, the Router's actual
classifier, selected/default and synthesis charges reach later budget decisions; unknown classifier
cost counts as zero with the existing warning for the decision but stays unknown in Router evidence.
Pinned replay carries the captured classifier price through `cache.reference`, so live and replayed
budget decisions are equal. These are existing E4c budget rules, not a Router-specific budget policy.

In the SDK, the calls whose charge a DECIDE folds are the model calls upstream of it
(`_evaluation/branch.py:796-815`), and a scoring classify call is not one of them. The budget leaf adds
the classify call of each upstream Router, with the fingerprint the Engine records for it:
`["/ensemble/router/v1/classify",[["binding","router_N"]]]`. Until that leaf, `sf.WithBudget` over a
Router is refused when written, and a budgeted `url4` that holds a Router is refused by both decoders
(C15 rule 6d).

### Fusion synthesizer

A Router synthesizer compiles through `_recipe_synthesizer` (`_evaluation/candidate.py:676-678`,
`:744`), so the Fusion's terminal call is the Router's JOIN and the Fusion ends as the Router ends.
This is the current synthesizer projection, with no new rule for the outcome. The enclosing consumer
reads that JOIN: a root Fusion through `final_operation_abstained` (C15), a Gate branch through
`_call_result`, a Pipeline through the gate above, an outer Fusion through the member slot. The
members are paid before the Router abstains; an abstention neither refunds nor hides their calls.

The compiler does need rules (Fusion synthesizer leaf):

- Input. The Router's `Q` is what a Model in that position reads (C4): the JSON text of the whole
  synthesis context, the question and every answer together:

  ```text
  {"input": "<question>", "outputs": {"member_1": "<answer>", "member_2": "<answer>"}}
  ```

  In the panel form `outputs` is one string. The classifier and the selected or default Model all read
  this text. A RegexClassifier therefore sees JSON-escaped text: a newline inside an answer is the two
  characters `\n`, so a line-start pattern does not match there. It scans only the first 65,536
  characters, so a long question can hide the answers. `max_text_chars` (C17) applies to the whole
  text, not to one answer.
- Binding. The compiler binds the context as a `context_N` source through the layer binding of a nested
  Fusion (`_evaluation/fusion_layers.py:55-68`), before ADMIT, and ADMIT reads `$context_N`. The raw
  struct text is never written inside ADMIT's own struct: ADMIT would accept it and pass url4 text to
  the classifier. A plain reference or `$input` stays as it is, so root and Pipeline bytes do not change.
- Layers. The Router's own synthesis context is one more layer. It counts to the limit of eight, with the
  existing refusal at compile (`_evaluation/fusion_layers.py:42-48`).
- Prompt. A candidate or a default without a prompt keeps the default answer prompt, as under a Gate that
  is a writer. `sf.Synthesize(router, prompt=...)` keeps its refusal (`_surface/synthesize.py:51-58`).
- After a narrow step or skip members, the block lowers to a Pipeline whose second stage is the writer
  (`_surface/lowering.py:104-117`). A Router there is a last-stage Router: it classifies the
  combined text of the first stage, without the question.

### Placement wire and decision identity

C4 renders one named `router_N_block` source for the occurrence. Its internal JOIN is `router_N`.
Use `$router_N_block` for text, context and every dependency outside that block. Never reference the
inner `$router_N` there: a missing binding can be passed as literal text without a dependency edge.
For recording and Gate spec fields only, map the canonical source name `router_N_block` to
`router_N` (the one-based ASCII grammar `router_[1-9][0-9]*`). `panel.binding` and `terminal` use the
JOIN binding; report links use `op_router_N`. Neither the block nor its member read is an operation.

For a Router binding, the reader must find the completed C5 call in the same live Case/Attempt
capture. The current recorded call for that binding must have path `/ensemble/router/v1/join`,
exactly the parameter `binding=router_N`, a completed C5 `router` record with that same binding and
no provider accounting. An absent, ambiguous, out-of-scope or different record is a
`benchmark_contract_error`; do not fall back to an older call, infer status from text, or treat it as
answered. C4 already allows JOIN to publish only once per occurrence and scope. Non-Router bindings
keep the existing E4c rules.

**Member slot.** Register `/ensemble/router/v1/member` with the existing Router runtime and its
declared-route collision check. The route takes exactly `binding=router_N`, context from the lexical
reference to `$router_N_block`, and empty intent. After validating the completed JOIN, require the
resolved context to equal the recorded output; this check is not a substitute for the binding or the
dependency edge. An answered record yields compact JSON `[answer]` with the exact recorded answer,
including `[""]`; an abstention yields `[]`. A failed JOIN propagates its original failure before the
dependent read; if a failed completed C5 record reaches the read, re-raise its recorded failure
code. Invalid invocation, identity, or context is
`benchmark_contract_error`, never a successful empty array. The reader makes no provider call and
writes no operation, provenance, usage or accounting record.

Use the following parametric rendered form. `<C4 block source>` is the actual Unit 6 named
`router_N_block` declaration, including its body and intent. `<guard>` is exactly `required` or
`optional`, as selected by the existing enclosing policy. `<quorum>` is the enclosing panel's count.
The text and broadcast forms retain the respective existing panel intents.

```text
panel_P:0.0:(*member_i:1.0:(<C4 block source>, router_N_member:0.0:/ensemble/router/v1/member?binding=router_N&q=($router_N_block)!'')!'$router_N_member';<guard>;expand.at_most_one=true, <other slots>)!'';quorum=<quorum>
panel_P:0.0:(*member_i:1.0:(<C4 block source>, router_N_member:0.0:/ensemble/router/v1/member?binding=router_N&q=($router_N_block)!'')!'$router_N_member';<guard>;expand.at_most_one=true, <other slots>)!*'';quorum=<quorum>
```

The guard wraps the entire Router block and member read; it is not a guard on extraction alone.
The `1.0` is the ordinary member weight in these forms; any applicable enclosing declared weight
is preserved, not divided by the expansion. No compiled consumer reads a marked `$member_i`
directly: an absent slot has no binding. Synthesis consumes the existing answered panel. The
compiled code-binding path uses the same marked slot and keeps its name and declared weight.

Member refusal follows the existing guard semantics. Required propagates the failure. Optional
collects a failed source and may omit it from the panel without a visible error there; this is not a
successful `[]` and is not an abstained C5 record. Quorum and failure keep their existing meaning.

**Pipeline.** The Router block stays in the enclosing lexical scope. The generated Gate is an E4c
panel Gate with `when={"cmp":"eq","observe":"answered","value":true}`, `then="recipe"`,
`otherwise="abstain"`, `terminal.otherwise=null`, and zero declared otherwise calls. The closed
panel shape is `{"binding":"router_N"}`; there is no `panel.kind` or new Gate schema key. Decide
the Router case using that binding grammar and the verified completed JOIN above. A Router panel
with any other comparison or branch shape is invalid. Ordinary panels keep the existing schema
and behavior. `<gate spec>` below is the same canonical Gate intent on DECIDE and JOIN.

```text
gate_G_after:0.0:/ensemble/branch/v1/after(r1:0.0:$router_N_block)!'after'
gate_G_decide:0.0:/ensemble/branch/v1/decide?gate=gate_G&q=({after: '$gate_G_after'})!'<gate spec>'
gate_G_open_then:0.0:/ensemble/branch/v1/open($gate_G_decide)!'then'
gate_G_then:0.0:$gate_G_open_then*(<then recipe using $router_N_block>)!'<then result reference>';iteration.on_error=fail
gate_G:0.0:/ensemble/branch/v1/join?binding=gate_G&q=({decision: '$gate_G_decide', then: '$gate_G_then'})!'<gate spec>'
```

Use the ordinary `gate_G_block` wrapper ending in `!'$gate_G'`. The Gate input is `$router_N_block`, so
`r1` is its only Router edge; retain other required E4c AFTER edges if present. Answered opens
`then` once and passes the exact Router answer, including empty text. An abstention sets `observed=false`, `passed=false`, `wanted=null`
and `branch=null`: no downstream stage opens, and Gate JOIN copies the Router's reason `R` rather
than the word branch's `gate_not_met`. A failed Router fails the block dependency before the Gate
or later stages run. For a Router terminal in an already-taken Gate branch, use the same verified
C5 lookup for the spec's terminal binding and copy its outcome and reason. A missing Router terminal
record is a contract error, never the ordinary Model answered fallback. The opposite branch does
not open. Existing combine-in-Pipeline behavior is unchanged.

**Result and ownership.** Keep `screamingface.gate-decision.v1` and the existing PanelLink. Link the
Router panel as `{"operation_id":"op_router_N","branch":null}`; the one linked Router operation
retains its C5. No new evidence copy or report field. The SDK report-reader/view leaf, before
placement writer release, owns rendering `decided by · router · <label>` for a verified linked
Router operation, with the same escaped operation label and a missing-evidence indication when the
link cannot be resolved. The current view assumes combine and shows `combine · ... · no evidence`;
that is not the accepted Router presentation. This requires retained C15 Router operation/read-back
support. The SDK form of the Router decision call is the key `decision` of a generated Gate node, closed
in C15 (A Router decision of a generated Gate) with its decode and recompile rules. Do not turn the
Router into a combine or a fabricated Fusion in that IR. A Router node as the `panel` of a Gate stays
refused, and `_decode_gate` keeps requiring a Fusion panel. No UI code is part of it.

These are parametric placement forms, not the full C4 output. E7, after the approved and landed
Unit 6 C4 block and positive/failing rendered fixtures, pins fully composed byte goldens and the
shared fixture as part of its first consumer. Verify the exact C19 runtime/consumer artifacts and
the applicable Unit 6 C5/C10/C12/C15 prerequisites before claiming E7 or enabling placement. A form
that cannot meet a C18 rule stops Unit 7; resolve it through overview §7.

### Placement refusals

The design admits a Router wherever its position accepts a Model, with no Router-specific placement
refusal, and makes SDK placement preflight a supported-authoring guarantee
(`client/router-recipes.md:267-274`, `:286-288`, `:395`; `engine/router-execution.md:203-210`). The
refusals below are therefore temporary: each holds until the leaf named for it lands with its own
amendment and tests. None is an Engine admission rule, and this subsection changes no C1, C12, C15
or C19 rule. File:line in this subsection is at `63662ce36`.

**Supported after the first leaf.** A Router is the whole Recipe, as in Unit 6, or a member written
directly in the `sf.Fanout` of a root block. A root block is a chain that is unnamed, has
`optional=False` and holds nothing but that one closed block, as `sf.Fusion` builds it
(`_surface/fusion.py:33-64`) and as `sf.Pipeline([block])` flattens to it
(`_surface/chain.py:341-363`); such a chain lowers to the block's node (`_surface/lowering.py:444-456`).
That Router has `select="one"` and no prepared definition. No member holds a source or is a
skip-Gate member, and the block is closed by one `sf.Synthesize` with no `sf.Judge` or narrow step,
so it lowers to a root `FusionNode` whose synthesizer is the writer model or Recipe
(`_surface/lowering.py:109-110`, `:170-176`). A Router member is always required
(`_surface/router.py:162`). Every other placement is refused below. An ordinary `sf.Fanout` keeps
its source and skip-Gate members (`fusion.py:423-447`), and every existing member, signal and block
rule keeps its message, such as `prompt=` with a non-Model member (`_surface/fanout.py:99-115`) and
`signals=` before `sf.Synthesize` (`_surface/lowering.py:72`).

**When.** Each row of the first table is raised while the Recipe is written, at the first of these
points the value reaches:

1. A position row, when the position's constructor checks the value, as `_recipe`
   (`recipe.py:102-135`) and `sf.Gate` (`_surface/gate.py:307-310`) do today.
2. The member rows, in table order, when `sf.Fanout` checks its members (`fusion.py:423-447`),
   after its existing per-member checks.
3. The block row, at the `>>` that closes the block (`_Block`, `_surface/chain.py:122-153`), before
   the block is lowered. A skip-Gate member is already refused by its member row, so the implicit
   `sf.Concat` of a skip-Gate block (`_surface/lowering.py:104-108`) is never built for a Router
   member.
4. The chain row, each time a `sf.Pipeline` is built, by `sf.Pipeline(...)` or by a `>>`, after the
   existing chain rules (`Pipeline.__init__`, `_surface/chain.py:256-277`). A block after a stage is
   refused at the `>>` or `sf.Pipeline(...)` that places it, open or closed, not when it closes.

A value that an existing rule refuses first keeps that refusal. The sync, async and chat paths
therefore make no request: no Benchmark read, no `/v1/operators` read
(`_evaluation/runner.py:205-211`, `:392-398`), no capability read, mint, `POST /runs`, root
`GET /?q=`, chat send or endpoint handoff.

**Placeholders.** `{position}` is the label the position already passes to `_recipe`, as
`source_refused` uses it (`_surface/source_positions.py:31-38`): `Pipeline stage` (`_recipe` at
`_surface/chain.py:349`, for a stage the chain does not flatten: a route, a Router, a recipe or a
named `sf.Pipeline`), `sf.Synthesize model` (`_surface/synthesize.py:38`), `the writer`
(`fusion.py:420`), `sf.WithBudget recipe` (`_surface/budget.py:80`), `CorrectiveLoop member`,
`CorrectiveLoop judge`, `SelfCorrective model` (`corrective.py:129`, `:59`, `:100`), `sf.Gate then=`
and `sf.Gate otherwise=` (`_surface/gate.py:307-310`), `sf.Fanout member` (`fusion.py:429`), and the
new label `sf.Cascade tier`, checked in `_checked_tier` (`_surface/cascade.py:187`) for every tier,
so a last tier is no longer refused as a Gate branch. The chain row reports `Pipeline stage` as
well. `{i}` is the one-based member position, as in the member messages (`fusion.py:436-447`).
`{step}` is the class name of the first of the block's judge, narrow steps and terminal that is not
`sf.Synthesize`, as in `_check_source_members` (`_surface/chain.py:188-218`). "Holds" means at any
depth, by the walk of `holds_source` (`_surface/source_positions.py:81-93`), which also reads the
steps of a chain.

| Placement | Error | Exact message | Lifted by |
|---|---|---|---|
| A Router, or a Recipe that holds one, at `{position}`; at `sf.Fanout member`, only a Recipe that holds one | `TypeError` | `{position} cannot hold a sf.Router: in this version a sf.Router runs only at the root or as a member of the root sf.Fusion` | For a Router itself, the leaf of that position: last stage, Gate branch, Cascade or Fusion synthesizer. `sf.WithBudget recipe`: the budget leaf, for a Router and for a Recipe that holds one. A Recipe that holds one at any other position, and every other position: a later nested placement leaf. New message: see below the table |
| A Router member with a prepared definition (`_surface/router.py:166`) | `ValueError` | `sf.Fanout member {i} cannot be a sf.Router with a prepared definition: in this version a prepared sf.Router runs only at the root` | A later leaf that prepares and sends a member's definition. The prepared-in-Fusion read-back leaf reads such a stored Candidate (C15 rule 4b) and does not lift this refusal |
| A Router member with `select="all"` | `ValueError` | `sf.Fanout member {i} cannot be a sf.Router with select="all": in this version a sf.Router member selects one candidate` | The later subset-member leaf. This row is for members: a Router before another Pipeline stage takes either `select` from the Pipeline stage leaf |
| A member that holds a source, in a `sf.Fanout` with a Router member; `{i}` is the first such member | `ValueError` | `sf.Fanout member {i} cannot hold a sf.DataSource or a sf.Model with context=: in this version a sf.Fanout with a sf.Router member reads no source` | The later leaf that pins a source beside a Router member |
| A skip-Gate member (`is_skip_member`, `_surface/gate.py:225-228`) in a `sf.Fanout` with a Router member; `{i}` is the first such member | `ValueError` | `sf.Fanout member {i} cannot be a skip-Gate member beside a sf.Router member: in this version a sf.Fanout with a sf.Router member has no skip member` | The later leaf that pins skip members beside a Router member (C18 Fusion member, skip-member floor) |
| A block whose `sf.Fanout` has a Router member, closed by anything but one `sf.Synthesize`: a reducer such as `sf.Vote`, `sf.Judge`, a narrow step or a `sf.Gate`; `{i}` is the first Router member | `ValueError` | `a sf.Fanout block with a sf.Router member (member {i}) is closed only by sf.Synthesize, not sf.{step}: in this version only sf.Synthesize reads a sf.Router member` | The Cascade leaf, only for the Vote that a Router tier generates. An authored block: a later placement leaf for that step |
| A `sf.Pipeline`, including one a `>>` builds, that holds a Router and is named, has `optional=True` (as `sf.Fusion(optional=True)` builds, `_surface/fusion.py:63-64`), or holds anything besides one block, open or closed, whose `sf.Fanout` is its first item: a stage before that block (`sf.Model(...) >> sf.Fanout([router, ...])`, refused at that `>>`), a stage after the closed block, or a second block | `TypeError` | `Pipeline stage cannot hold a sf.Router: in this version a sf.Router runs only at the root or as a member of the root sf.Fusion` | A chain, named or not, whose stages include a Router itself: the Pipeline stage leaf when no Router is last, the last-stage leaf when one is. Until the last-stage leaf, a chain that ends in a Router stays refused. A chain with `optional=True`, and a chain that holds a Router member or a Router writer beside another stage, stay refused until a later leaf |

The message of the first and the last row says where a Router runs, so it is true only until the
Pipeline stage leaf. That leaf replaces it once, for every position that is still refused, with
`{position} cannot hold a sf.Router: this placement is not supported in this version`. The later leaves
lift positions and do not change this text again. The error type and the time of the refusal stay.

These refusals stay, with their current messages:

| Path | Error | Exact message | Lifted by |
|---|---|---|---|
| Capability: a Recipe with a Router anywhere but its root requires `router-placement-v1` (C12). Raised after compile and before Model listing, mint or `POST /runs` (`_evaluation/runner.py:219`, `:403`) | `EngineCapabilityError`, code `engine_capability_missing`, permanent, `details.missing` | `this SF Engine does not support {ids}`, hint `Use an SF Engine whose fleet advertises these capabilities.` (`_engine/capabilities.py:117-125`) | Separately qualified fleet activation (C12) |
| Chat: a Recipe with a Router anywhere but its root, a root Fusion member and a `decision` included, on both entries of `model_source` (`_inference/request.py:62-79`), which every chat call uses. URL4 text goes through `url4_text` (`:81-100`). An authored Recipe goes through `_recipe_source` (`:135-149`), which does not call the check today; the first leaf adds it there, before `recipes_need_operators` and the compile (`:145-149`). The first leaf also extends `_router_below_root` (`_evaluation/capability_requirements.py:130-163`) so its metadata rule still finds a Router node below the root once the decoders accept a direct root Fusion member; its executable rule stays the fallback. Both entries refuse before any operator read, capability read, chat send or endpoint handoff | `PlanningError`, code `recipe_not_supported`, permanent | `The chat route cannot run a sf.Router below the root of a recipe: a sf.Router runs only at the root`, hint `Use the sf.Router as the whole recipe.` (`_evaluation/capability_requirements.py:110-127`) | A later amendment that pins chat placement |
| Rebuild: a decoded Candidate that holds a Router node anywhere, under `decision` too. The check reads the root kind only today (`_surface/rebuild.py:119-122`); the first leaf extends it to every node. Decode, replay and report read-back are readers and are not refused | `ValueError` | `URL4 Candidate has a recipe this SDK version cannot rebuild` (`_surface/rebuild.py:79`) | The C15 render consumer and the prepared-in-Fusion read-back leaf |
| Prepared read-back: a stored Candidate whose Router definition rows are not exactly its prepared ADMIT bindings; one with a Router below the root and two prepared ADMITs of one binding, or a prepared ADMIT that is not the ADMIT of an accepted Router position; or one that has a row under a root that takes none. The roots that take rows are a Router, a Fusion with a direct Router member or a Router synthesizer, and a `pipeline` with an accepted `decision` or an accepted Router at its end. A root Gate takes none, a `sf.Cascade` included, whichever branch or tier holds the Router (`_router_rules`, `url4.py`; `rows_name_routers`, `_evaluation/router_decision.py`) | `ValueError` | `URL4 Candidate has an invalid Router definition` (`_evaluation/router_topology.py:64`) | Stays. The matching rows of a root that takes them are read, beside inline Routers or not (C15 rules 4, 4b and 4g). This is read-back only: authoring a prepared Router below the root stays refused |
| Recipe metadata: a Router node anywhere but the root, such as a direct member of the root Fusion, a node below a member, a Gate panel, a Pipeline stage, a branch or a loop node. `_decode_node` refuses it by its binding check, or by its kind lookup for a forged binding (`_evaluation/topology.py:726`, `:1202-1207`, `:736-737`), in the reader both URL4 decoders use (`_topology_from_expression`, `:518`), before `_decode_gate`'s Fusion-panel check (`:1101-1104`), which stays Fusion-only | `ValueError` | `URL4 Candidate has invalid Recipe topology metadata` | A direct root Fusion member: the first leaf, after it pins that node's decode rules in C15 before writer code, accepting only the supported shape above. The `decision` of a generated Gate: the Pipeline stage leaf. The end of a Pipeline, a Gate branch, a Router tier and a Fusion synthesizer: the leaf that C15 names for each. A Router as the `panel` of a Gate, and a loop node, stay refused |

The C1 rule that a Router's candidate is a Model, never another Router, is a design rule, not a
placement refusal; it keeps its message.

## C19 — url4 at-most-one source (url4 leaf, before Unit 7)

C18 needs a Fusion member slot that contributes nothing, and no failure, when its Router abstained,
and contributes `member_i: answer` when it answered. No url4 form does both today:

- A plain source contributes one position, its `$name` binding and the packed entry `name: value`
  (`_gather`, `packages/url4/src/url4/dag/nodes/_shared.py:214-238`). It contributes nothing only by
  failing under `;optional`, which is a failure (`SourceFailure`,
  `packages/url4/src/url4/dag/node.py:60`).
- An `;expand` source contributes nothing for an empty collection, with no failure: an empty body is
  zero elements (`packages/url4/src/url4/dag/semantics/collection.py:57`). Its elements pack bare in
  the text panel, and its name binds the whole array (`_gather_expanded`,
  `packages/url4/src/url4/dag/nodes/_shared.py:241-251`). They are named `name[j]` in the broadcast
  collection (`packages/url4/src/url4/dag/nodes/broadcast_result.py:51`) and in a code binding,
  which divides the weight among them
  (`packages/url4/src/url4/dag/semantics/code_binding.py:72-94`).
  An answered member would lose its `member_i` label. Those are rules of the url4 language spec
  (§5.3.12.4-6).

The change defines one package extension through Spec B's existing extensible `exec-key=value` form;
it changes no grammar production. Its exact wire spelling is `expand.at_most_one=true`. It refines
the existing expansion and does not replace it: the marked source keeps `;expand`, and the mark bounds
that expansion to zero or one element and gives the one element its source's name. Spec C's unknown-key
fallback supplies old-reader degradation. This file pins the public extension behavior, wire and
compatibility Unit 7 relies on; renaming it after release would be a wire migration.

Form:

- The only accepted mark is exactly `expand.at_most_one=true`, appearing once. Another value or a
  duplicate is refused. It is an execution key, not a new flag or expression parameter.
- The mark is valid only on a named source with `;expand` and exactly one of `;required` or
  `;optional`, which the renderer writes with the `*` prefix
  (`packages/url4/src/url4/core/render.py:285`). A mark without `;expand`, with an `;expand` that
  carries a value (`;expand=false`; the grammar reads `;expand` by its key alone, so on an
  unmarked source it still expands, as before), without a guard, with both guards, with a guard
  that carries a value (`;optional=false`; the runtime reads a guard by its key alone), or on a
  source with no valid name (an identifier other than `src`, §4.3) is refused at parse, and
  `url4.src` and the renderer refuse the same forms
  (`packages/url4/src/url4/core/builders.py:142`). A tree built in code skips the parser, so one
  walk checks every source in it (`check_tree`,
  `packages/url4/src/url4/core/at_most_one.py:175-198`). An unnamed expansion calls its elements
  `src[i]` (`packages/url4/src/url4/dag/semantics/code_binding.py:72-94`), so an unnamed marked
  source would have no name to give its element.
- Some url4 stays raw text that a run parses later: an iteration's body, intent and reducer, a
  relative call's context, a Form-3 `processor=` expression and, on the text path, a deferred
  group. The entry check (`check_target`,
  `packages/url4/src/url4/dag/_at_most_one_texts.py:34-45`) parses each such text as the run will
  and adds its trees to the walk; a row's body and intent are read apart (`:120-128`), and a
  reducer's own `;` chain is checked for the mark before its source side (`:131-137`).
  `compile_expression` calls it before lowering (`packages/url4/src/url4/dag/_lowering.py:608-613`).
  `run` reads the run text and its processor with it before its run-start file phase, and never
  swallows its error (`packages/url4/src/url4/dag/_run_files.py:323-340`); a Form-3 processor is
  read this way before the resolve-time grammar reads it, so one too deep to read is refused, not
  a crash (`_processor_scan`, `:216-227`). `run(tree)` and `run(text)` thus enforce the C19
  marked-source and reserved-param constraints in every text they parse, before any fetch or
  call.
- Among one group's members a C19 error outranks any other, at every depth, so a member that
  breaks another rule never hides it (`checked_members`,
  `packages/url4/src/url4/core/at_most_one.py:124-149`); without one the first error is raised, as
  before. A member that breaks another rule in its own chain or intent is not read further: the
  check is not a full validator, and any other parse error keeps its base behavior. A text too
  deep for the eager parser cannot be read: one that names the mark is refused, FAIL CLOSED, a
  well-formed mark included (`refuse_too_deep`, `:152-172`), as the remote-call precheck refuses
  such a text (`packages/url4/src/url4/dag/_remote_walk.py:229-234`); any other keeps its base
  behavior. The public eager readers refuse it the same way: `parse`, `parse_value`, `build` and
  `classify_intent`, and so the client front door, which builds the text itself for a node target
  or protocol params, each call `refuse_too_deep` in an `except RecursionError` of its own frame
  and re-raise. So does every other reader of a text given as an intent: the builders' intent and
  reducer (`_rewrite_reducer_iteration` and `_intent_node`,
  `packages/url4/src/url4/core/builders.py:286-294`, `:320-338`), and so the client helpers that
  build through them; `is_named_job` (`packages/url4/src/url4/core/intent.py:195-204`), for a
  named job `render` checks and a code name `Url4Node.code` mounts; and `render` reading a
  structured intent back (`_render_intent`, `packages/url4/src/url4/core/render.py:229-233`).
  The parser re-enters none of them while it reads, so the refusal runs once the stack has
  unwound and adds no frame to a read: an unmarked text near the limit reads as deep as at base,
  and every internal reader keeps its base behavior.
- An intent is natural language first: one that only looks like url4 and fails to parse stays
  prose, and a `/` intent that fails stays a code pointer. One that fails on a C19 rule parsed
  as url4 up to a broken mark, so it is refused, never read as prose, a code pointer or a
  reference: the grammar's intent fallbacks and the intent classifier re-raise it
  (`raise_if_c19`, `packages/url4/src/url4/core/at_most_one.py:58-67`; `classify_intent`,
  `packages/url4/src/url4/core/intent.py:110-133`). A malformed mark in a group's, a row's or a
  Form-3 processor's intent thus never reaches a model as a prompt.
- A relative call's context that fails on a C19 rule is refused, never read as prose; a context
  with a segment that is not a source for another reason stays prose and ships verbatim, the mark
  in it included (`read_source_list`, `packages/url4/src/url4/dag/_at_most_one_texts.py:48-75`).
  The entry check reads each segment as lowering does (`_slot_from_text`,
  `packages/url4/src/url4/dag/_lowering.py:381`): a group the text path defers is a source
  whatever its sources hold, read here for a C19 error only (`_context_member`,
  `packages/url4/src/url4/dag/_at_most_one_texts.py:105-117`); any other error in it is met when
  it runs, as before. Whether a context holds a holdings ref is read with no C19 refusal
  (`holds_holdings_ref`, `packages/url4/src/url4/dag/source_scan.py:258-281`): it is a question
  about the context's structure, so an `@` in quoted text or a URL never makes a context with a
  broken mark the receiver's. That reading parses each segment in order, so a segment too deep
  for it is refused when the context names the mark, FAIL CLOSED, unless a holdings ref comes
  first (`_receiver_owned`, `packages/url4/src/url4/dag/_at_most_one_texts.py:78-91`); any
  other keeps its base error. A node answers each such refusal with HTTP 400, where a deep text
  once escaped as an HTTP 500.
  Three contexts are the receiver's to parse, and the caller forwards each byte for byte: a remote
  call's (C6; the caller never lowers it, `packages/url4/src/url4/dag/_lowering.py:189-204`), a
  relative reducer's (it ships to its route with the rows as the intent,
  `packages/url4/src/url4/dag/nodes/reduce.py:44-51`) and one that holds a holdings ref (spec
  §5.6.3.1/.2). A receiving node of this version refuses a malformed mark at its own entry; an
  older one ignores the key (Spec C §10.2), and readers-first rollout keeps a writer from sending
  the mark to one. Only a relative call's own context, in its sugar or its canonical relative
  form, is resolved caller-side (`packages/url4/tests/spec/test_abnf_call_context.py`).
- The C19 entry guarantee covers public text and core parse-tree inputs. A custom lowering
  registry is trusted executable code and a pre-built `Graph` or `DagNode` a trusted internal
  representation: neither is scanned for C19.
- The mark is a generic execution key, outside the closed `coord.` set, so every reader at or after
  `455166b0d` accepts it (`validate_exec_annotations`,
  `packages/url4/src/url4/core/_annotations.py:143-159`). It joins neither the §8.1.3 exclusive key
  set nor its prefixes, so every reader splits a `;` chain at the same key (`classify_boundary`,
  `:238-252`).
- The mark is never an expression parameter. The param validator (`validate_param`,
  `packages/url4/src/url4/core/_annotations.py:180-183`) refuses it, and every reader of expression
  params shares that validator: the `;` chain, a group or iteration envelope, the canonical call
  form `/p?k=v&q=(a)!'i'`, both render paths (with `check=False` too) and a node's HTTP query. A
  node thus refuses over HTTP what it refuses in text (`OME-507`), with HTTP 400 like any other
  invalid param. Two readers skip that validator and refuse the mark themselves
  (`refuse_mark_as_param`): the inner tail of a reduce over iteration, which keeps only its
  `iteration.*` directives (`packages/url4/src/url4/core/_iteration_envelope.py:64-66`), and the
  tree walk above, for the params of every expression, relative call and remote call in a tree, an
  inline collection's included.
- On an expression-valued source the mark follows a source-level key: a sugar-form chain that puts
  the mark before every source-level key, or carries none, would make it an expression parameter,
  and is refused. The builder and renderer path matches it: `url4.src` writes `;required` or
  `;optional` before extension keys and the mark right after that guard (`exec_annotations`,
  `packages/url4/src/url4/core/_builder_exec.py:31-34`;
  `packages/url4/src/url4/core/builders.py:178-180`; `with_mark`,
  `packages/url4/src/url4/core/at_most_one.py:84-94`), an SDK member slot always carries one of them
  (`_evaluation/candidate.py:523-531`), and the renderer already refuses any other order
  (`_guard_annotation_boundary`, `packages/url4/src/url4/core/render.py:307-323`).

New reader:

- The marked source's value is parsed as a collection, as `;expand` parses it: an empty body is zero
  elements, and a JSON string element is its raw text
  (`packages/url4/src/url4/dag/semantics/collection.py:377`).
- Zero elements: no position, no `$name` binding, no text-panel entry and no broadcast part.
  `quorum` does not count it in either panel (`_check_quorum`,
  `packages/url4/src/url4/dag/nodes/_shared.py:254-258`; the broadcast gate,
  `packages/url4/src/url4/dag/_wiring.py:218`). It is not a failure: nothing is recorded as one, and
  `;optional` and `;required` do not apply.
- One element: exactly what a plain source holding that element contributes, in every consumer that
  names expansion elements. One position, `$name` bound to the raw element, `name: element` in the
  text panel, `source_name: name` (never `name[0]`) in the broadcast collection, `name` in a code
  binding, and the declared weight undivided.
- Two or more elements fail the source with `x.expansion_too_many`, a new
  `ErrorCode.EXPANSION_TOO_MANY` raised as a `CollectionError` (`at_most_one_payload`,
  `packages/url4/src/url4/dag/nodes/_at_most_one.py:22-26`, which `ExpandNode` calls), as
  `expansion_not_iterable` is (`packages/url4/src/url4/dag/nodes/iteration.py:49-56`). It is
  permanent, the `Url4Error` default (`packages/url4/src/url4/core/errors.py:117`): the same value
  always holds the same count. A node therefore answers it with HTTP 422 (`status_for_code`,
  `packages/url4/src/url4/peer/_http.py:125-141`). The `x.` prefix marks a package code outside the
  language spec, as `x.attachments_too_many` does (`packages/url4/src/url4/core/errors.py:97`). A
  value that is not a collection keeps the expansion's own failure, `expansion_not_iterable`
  (`packages/url4/src/url4/dag/nodes/iteration.py:49-56`). The guard wraps the expansion
  (`packages/url4/src/url4/dag/_descriptor.py:54-64`), so `;required` and `;optional` apply to
  either failure as to any other.
- Unmarked and `;expand` sources keep their behavior and rendered bytes, and every prior url4 test
  runs unchanged. Exception for text beyond the eager parser's recursion depth: if the unreadable
  text contains the literal reserved-key substring `expand.at_most_one`, the reader refuses it
  fail-closed even when a successful parse might have classified that occurrence as quoted text or
  prose. Text without that substring keeps its base behavior: a `RecursionError` where base raised
  one, a lazy compile where base compiled lazily.
- `url4.src` gains one keyword, `at_most_one: bool = False`
  (`packages/url4/src/url4/core/builders.py:142-196`). `src(value, name=..., required=...,
  expand=True, at_most_one=True)` writes `expand.at_most_one=true` right after `;required` or
  `;optional`, whichever argument gave the guard (`with_mark`,
  `packages/url4/src/url4/core/at_most_one.py:84-94`), and the renderer writes it. `src` applies the
  form rules above to its final annotations whatever their origin and refuses a broken form with
  `ValueError`, as it refuses a bad name or weight. The same mark passed through `annotations=` is
  checked the same way, and the keyword plus that annotation is a duplicate. The SDK writes the mark
  through the builders it uses today (`_evaluation/candidate.py:14`, `:523-531`).

Older reader. url4 Spec C §10.2.1 tells a node to ignore an unknown annotation key silently
(`kevin-mcdonough/docs/adrs/URL4-Spec-C.md:108-125` in the design repo at `3e903bd`). The reader at
`455166b0d` keeps the mark and lowers the source by its expansion alone
(`packages/url4/src/url4/core/grammar.py:230-260`,
`packages/url4/src/url4/dag/_descriptor.py:33-60`,
`packages/url4/src/url4/dag/attachment_sources.py:66-77`). Because the mark rides on `;expand`, that
reader loses the label and the bound, never the absence:

- Zero elements: no source. `quorum` counts one source fewer, and the SDK writes quorum `"all"` as
  the member count (`_evaluation/candidate.py:534`), so an abstained Router is never read as an
  answer and no synthesis reads it.
- One element: one source, packed bare in the text panel and named `name[0]` in the broadcast
  collection; `$name` binds the one-element array.
- Two or more elements: as many sources, with no failure.
- A raw chain with the mark before every source-level key: the mark becomes an expression parameter,
  and the expansion still applies.

A mark without `;expand` would give that reader one source holding `[]`, packed as `name: []` and
counted by `quorum`: an abstention read as an answer. That is why the mark requires `;expand`. The
exact label and the bound hold only on the new reader.

A pre-D7 worker lacks the member route, even if it has the C19 reader. In the local named-block
control with an answered Router and a ready ordinary sibling, `;required` ended in
`endpoint_not_found` only after Router and sibling effects; `;optional` returned the sibling alone,
silently dropping the Router's answer. Both the current C19 reader without the member route and
the archived pre-C19 reader showed this. In the optional Cascade tier form, the absence can make
an answered tier look unanswered and open the next tier. A later member/decision refusal and the
C19 mark provide no pre-I/O fence. A C12 admission/fleet fence is required for activation; the SDK
writes the mark only after the `router-placement-v1` check. Withdrawing the capability, fencing
raw/racing admissions, and draining accepted work under compatible readers are C12/Unit 9 duties.

Readers first:

1. The url4 leaf lands the package extension contract, parser validation, lowering, both panels, code
   binding, builder and renderer, and ships on the url4 release lane. On an expression-valued source,
   its canonical form places `expand.at_most_one=true` after `;required` or `;optional`, so old and new
   readers choose the same source boundary.
2. The Engine reads the in-repo url4 (`apps/screamingface-engine/pyproject.toml:142`), and the SDK
   wheel vendors url4 from the same tree at build time
   (`packages/screamingface/scripts/runtime_build_hook.py:36-44`), so an Engine bundled with an SDK
   reads what that SDK writes.
3. An Engine advertises `router-placement-v1` only under the C12 fleet rules: every worker that
   can take a current or queued run has this reader and C18. The SDK writes the mark, or any Router
   below the Recipe root, only after that check.

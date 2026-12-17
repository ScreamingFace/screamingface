# Fusion naming guide

Every fusion entry on the leaderboard gets one display name, built from its recipe. This
applies to every submitter's entries, not only the OpenMined team's. The name says which models
run and how their answers are combined. Everything else about the entry (exact model IDs,
tiers, sizes, snapshots, prompts, effort, temperature, rounds, gate settings and the name the
submitter used) is kept with the entry and shown in its details. Where it is stored is decided
in `OME-2145`.

The display name is only a label. It never replaces the entry's `spec_id`, which stays its
identity: ranking, history and links do not change.

Author: Kevin McDonough (guide of 2026-12-07, discussed in #scream-sota). It includes Kevin's
answers of 2026-12-07 and a supplement for pipelines, routes and loops.
Tracked in `OME-2144`.

| File | What it holds |
| --- | --- |
| `README.md` | These rules |
| `abbreviation-table.csv` | One row per model ID: its code, version, tier, size, snapshot and release date. The naming code reads this file. |
| `name-registry.csv` | One row per exact lineup on prod with its name, plus rows for rejected lineups and for entries still pending. It seeds the scoreboard's name registry (`OME-2145`). Columns are described under "The registry". |

**How it changes.** This directory is the source of truth. Each of these lands through a
GitHub PR, with Irina and Kevin as reviewers: a rule change, a new model code, a new method
word, a descriptor, and a new registry name. What is merged here is approved; there is no
separate approval state. Codes never change once merged, and a name on `main` is never
renumbered.

## Words used here

| Word | Meaning |
| --- | --- |
| Recipe | How the entry is built: which models run, in which role, and how their answers are combined. Stored with every score. |
| Slot | A place for a model that writes an answer or a draft of one: a panelist, the synthesizer, a route branch, a pipeline stage or a loop member. A model that only chooses, scores or coaches (a route's selector, a `Rank` scorer, a loop's coach, a judge) is not a slot: it is a detail. |
| Panel | The models that each answer the question. |
| Aggregator | What combines or narrows the panel's answers: a synthesizer model, `Vote` or `Pick`, and in a sub-fusion also `Rank`. |
| Sub-fusion | A panel with its own aggregator, used inside a bigger recipe. Written in parentheses. |
| Prefix | Everything in a name before ` V`, e.g. `PanelSynth FaArAs-Op`. |

## Name structure

`<Method> <Panel>-<Synth> V<N> (<descriptor>)`

| Part | Holds | Example |
| --- | --- | --- |
| Method | How the answers are combined | `PanelSynth` |
| Panel | Panelist codes in provider order, no separator | `FaArAs` |
| Synth | The aggregator: a synthesizer code, or a word such as `Vote` | `Op` |
| Version | Rises when a member moves to a newer model version | `V2` |
| Descriptor | Optional and rare; see "Descriptors" | `(Flash)` |

`PanelSynth FaArAs-Op V2` is Fable 5.2, Gemini 4 Argon and GPT-6 Astra as panelists, with
Opus 5.5 as the synthesizer.

## What changes the name

A name lists only the models that write an answer or a draft of one. Two things change it: the
recipe's shape (the method, which slot each model sits in, and the nesting) and the identity of
those models (which model families, as codes, and which version of each, as the V). Nothing
else does. A model that only chooses, scores or coaches is a detail: it returns a choice, a
score or hints, never answer text.

| Difference between two entries | Same name? | Where it is recorded |
| --- | --- | --- |
| A different method or structure, e.g. a vote instead of a synthesizer | No | Name |
| A different model in any slot | No, different codes | Name |
| A newer version of a model, e.g. Fable 5.1 → 5.2 | No, next V | Name |
| A different tier, e.g. GPT-6 Astra → GPT-6 Astra Pro | Yes | Details |
| A different size, e.g. Qwen3.8 27B → 2.4T-A95B | Yes | Details |
| A different snapshot, e.g. DeepSeek V4 Pro 0423 → 0813 | Yes | Details |
| Different prompts (panel or synthesizer) | Yes | Details |
| Different effort, temperature, rounds or gate settings, including what decides a route's branch (agreement, a confidence score, an answer being given, a keyword rule) | Yes | Details |
| A different model that only chooses, scores or coaches (route selector, `Rank` scorer, loop coach, judge) | Yes | Details |

So several entries on one board can share a name. Each stays its own row, ranked on its own
score. Readers tell them apart by opening the entry's details.

### Descriptors

A descriptor such as `(Flash)` or `(Budget)` is rare. It is added only when the whole entry is
built for one purpose, for example every model in it is a Flash model, or it is a budget
lineup. The naming code never adds one. A person proposes it in a PR, and Irina and Kevin decide
case by case. No entry carries one yet.

## Abbreviations

- **Name part.** Use the model name where one exists (Argon `Ar`, Astra `As`, Opus `Op`),
  otherwise the family name (Fable `Fa`, Gemini `Ge`, GPT `Gp`, Qwen `Qw`). Take its first two
  letters. Which word is the name part is a judgment call, so it is decided in the PR that adds
  the code. `abbreviation-table.csv` is the authority.
- **Not in the code:** tiers (e.g. Pro, Flash, Lite, Mini, Max, Prime, Lightning, Plus, Tiny,
  Instruct, Large, including preview status such as `Flash Preview`), sizes (27B, 2.4T-A95B)
  and snapshot dates (0813, 2512). They are the `tier`, `size` and `snapshot` columns of
  `abbreviation-table.csv` and go to the entry's details.
- **Clashes.** A code already in the table keeps its letters. A newly added name part
  whose two letters are taken uses its first letter plus its next unused consonant. When two
  name parts added together clash, the one first seen on prod keeps the two letters. Ministral
  is `Mn` because Mistral holds `Mi`; Sol is `Sl` because Sonnet holds `So`; Neon is `Nn`
  because Nemotron holds `Ne`.
- **Order.** Panelists sort by the provider's name as OpenRouter spells it (`anthropic`,
  `google`, `microsoft`, `nvidia`, `openai` and so on), then by code, then by version, then by
  model ID (so Ministral 14B comes before Ministral 3B in the recipe).
- **Repeats.** The same model ID used twice is written twice (`OpOp`). The same model ID used
  three or more times is written `<N>x`, e.g. `5xGe`. Different model IDs are written one by
  one, even with the same code: Ministral 3B + 14B is `MnMn`, and Fable 5.1 + 5.2 is `FaFa`.

The codes in use are in `abbreviation-table.csv`. `code_first_seen` is the first submission
that used the code: among the team's composed entries for the codes in Kevin's 2026-12-07 table,
among all composed prod entries for the codes added with this guide. It is a record, not a rule input; clashes follow the rule above.

## Versions

- V counts version sets within one prefix, across all boards. Vs are given in the order
  version sets first appear (in submission order by `submitted_at`, UTC, so each entry
  is named as it arrives and no name on `main` changes): the first set
  is V1. A later set takes the next V only if it is newer than the current highest V by the
  `version` column (next point); a submission date never makes a set newer. Otherwise it waits
  (see "Known gap"). Names on `main` are never renumbered. This is Kevin's rule: his "V1 is the
  oldest set" holds because an older set that arrives later is flagged, not renumbered.
- A new set is compared with the highest existing V of its prefix, slot by slot, by the
  `version` column of the table: as numbers, part by part (`5.10` is newer than `5.9`). The
  set takes the next V when at least one member is newer and none is older.
- Equal versions are the same version. Two models with the same `version` that differ in tier,
  size or snapshot do not change the V; the difference goes to the details. The
  `release_date` column is information only.
- **Known gap.** A version set that has no V yet in its prefix and is older than the highest
  V has no rule yet, and neither does one that is newer in one slot and older in another. A set
  that already has a V reuses it whenever it is submitted, so a rerun of a V1 lineup after V2
  exists is V1. The naming code
  marks it "name pending" and we decide when the first one appears. Kevin's guide calls this
  a submission issue: flag it and don't renumber. None exists on prod (checked 2026-12-11).

## Methods

| Method | What combines the answers | Example |
| --- | --- | --- |
| `PanelSynth` | A synthesizer model writes the final answer | `PanelSynth OpArAs-Ar V1` |
| `PanelVote` | Majority vote, no model; the synth slot is dropped | `PanelVote 3xGe V1` |
| `PanelPick` | A rule picks one answer, no model | `PanelPick SoGeGp V1` |

A `vote` or `pick` that calls models (a fallback writer or judge, or repeated samples of a
member) has no rule yet and makes the entry "name pending". None is on prod.

### Nesting

The method names the outermost layer. Any panelist or synthesizer slot can hold a sub-fusion in
parentheses, written `<panel>-<aggregator>`; the aggregator is a code, `Vote`, `Pick` or
`Rank`. `Rank` scores the panel's answers, with a model or with a number such as `cost_usd`,
and keeps the best few for the next stage, so it must be followed by another pipeline stage. A
`Rank` or `Filter` placed before a step's main reducer (vote, pick or rank) is not recorded in
the recipe, so it is a detail; one scored by a judge adds a model call to that reducer, which
makes the entry "name pending".

A synthesizer that is itself a sub-fusion covers draft-then-review chains too: `Mn-(Mn-Mn)` is
Ministral drafting, then Ministral reviewing with Ministral writing the answer.
Single models come first, then sub-fusions sorted by their written text, character by
character in Unicode code point order (`(3x…` before `(So…`), and by their model IDs when the text is the same. One V covers every model at every level:
`PanelSynth Ge-(So-Gp) V1`, `PanelSynth (3xGe-Ge)(SoGeGp-Ge)(SoGeGp-Vote)-Ge V1`.

### Supplement: pipelines, routes and loops

Kevin's 2026-12-07 guide named `Route` as provisional, with one example. The other shapes here
were not in it, and the Route rules below are new. Counts are entries on prod on 2026-12-11;
nearly all come from outside submitters.

Two wrappers add nothing to a name and are dropped at every level, not only the outermost: a
pipeline with one stage, and a "vote" over one member that calls no model (no fallback writer,
judge or samples). Such a vote over one member is a confidence
or fallback check on that member, not agreement between members, so it is named as the member.
The member is usually one model: `Route De|Op V1` is DeepSeek V4.1 Flash, with Opus 5.5
answering when DeepSeek's check fails. It can also be a whole route: `Route Gl|As V1` is a vote
over one route. An entry that is one model after this unwrapping is a single-model entry and
gets no fusion name.

| Shape | Entries | Name | Reads as |
| --- | --- | --- | --- |
| A pipeline with one stage | 53 composed entries (8 more wrap a single model) | Name the stage, e.g. `PanelSynth FaHyAs-Ca V1` | The wrapper adds nothing. 21 of these are routes or pending entries and are counted in those rows too. |
| Panel, then a model | 8 | `Pipeline (HaGe-Rank)>Ge V1` | Stages joined by `>`. `Rank` keeps the panel's best answers for the next stage, as scored by a model; like `Vote` and `Pick` it is an aggregator (see "Nesting"). The scoring model never writes the answer, so it is a detail. |
| Route (provisional) | 26 | `Route (DeGp-Vote)\|Op V1`, `Route (HyAs-Ca)\|Abstain V1` | A gate sends each question down one of two branches: `then` when its condition holds, `otherwise` when it does not. They are written in that order, separated by `\|`. A branch that is `step` is the gate's panel answering, written as the panel; the recipe always records both branches. So a voting panel first means "use the panel when it agrees". A panel that neither branch uses only feeds the condition, and a branch that is a second step over the panel's members (stored as a fusion over them) reuses it; neither shape has a rule yet, and each makes the entry "name pending". `Abstain` names a branch that gives no answer; any other empty branch (e.g. `fail_closed`) has no rule yet and makes the entry "name pending". A selector model that decides which branch a question takes never writes the answer, so it is a detail. A voting panel that abstains when its members disagree compiles to one vote call with no gate in the recipe, so it is named `PanelVote` and its condition is a detail. |
| Corrective loop | 4 | `Loop DeMn V1` | The members draft answers and the benchmark checks each draft. A coach model guides revisions and picks among drafts that pass; it never writes an answer, so it is a detail. |
| Self-corrective loop | 5 | `Loop Mn V1` | One model drafts, the benchmark checks, and the model revises its own answer |
| Judge aggregator | 17 | Proposed: `PanelJudge 5xGe V1`; nested `(HaGe-Judge)` | A model picks one answer and passes it on unchanged; the picking model is a detail. In 9 entries it is the last step; in 8 it sits inside a sub-fusion. "Name pending" until the method word is approved. |

A shape nested deeper than these names read well (a gate inside a gate, or a gate inside a
panel) gets "name pending". On 2026-12-11 that is 1 entry. Whether a person may write such a
name by hand is an open point.

## Naming process

The same steps name a new entry and translate an existing one. Work from the recipe, never from
the submitted name, which can be wrong.

1. Drop the wrappers that add nothing, at every level (see the supplement), then set the
   method from the outermost layer.
2. Look up each model in `abbreviation-table.csv`. A model's ID is the route its `binding`
   resolves to in the url4 expression, not the node's `name`. Bindings can sit in nested
   inner expressions (a gate's `gate_N_block`, a loop's `loop_candidate`, quoted
   sub-expressions), so search the candidate and every nested expression; binding names are
   unique across them (no collisions on prod, checked 2026-12-11); the provider used for ordering
   is the ID's second path segment (`openrouter/<provider>/…`). A model ID outside `openrouter/`
   has no provider rule yet and makes the entry "name pending". A model with no row makes the
   entry "name pending" until a PR adds it.
3. Order the panel, apply repeats and the multiplier, and nest sub-fusions.
4. Look up the prefix in the registry on `main` and in the open naming PR (below). A set with
   the same versions reuses the name, whatever the tiers, sizes, snapshots or prompts. A newer
   version set takes the next V. A new prefix starts at V1. A lineup with a rejected row is not
   named again.
5. Record the entry's details: exact model IDs, tiers, sizes, snapshots, prompts, effort,
   temperature, rounds, gate settings and the submitted name.
6. Add the registry row to the open naming PR, or open one if there is none. There is at most
   one naming PR at a time, so two entries named before it merges see each other's rows. A
   lineup already in that PR reuses its row.

A root `router` recipe is not a `Route` and has no rule yet. Route, Pipeline and Loop are
named only as the outermost layer, after the wrappers above are
dropped. A route branch or pipeline stage is a model or a sub-fusion, a corrective loop's members
follow the panel rules, and a self-corrective loop's member is one model. Any other nesting, and
any shape, aggregator or branch not named in this guide, makes the entry "name pending".

"Name pending" never blocks a score. The entry shows under its submitted name until the name is
settled.

## The registry

`name-registry.csv` is built from a prod pull of every submitter's entries (2026-12-11). Single
model entries, and wrappers around a single model (a one-stage pipeline or a vote over one
model), are not composed and are left out.

| Column | Holds |
| --- | --- |
| `display_name` | The name. Empty for a `pending` row (an entry with no rule yet) and for a rejected lineup. |
| `method` | The method word |
| `recipe` | The lineup with exact model IDs, in name order (format below). For named and rejected rows this is the key: one row per recipe. Empty for `pending` rows. |
| `first_submitted` | First submission date of this lineup on prod |
| `entries`, `boards` | How many prod entries, and on how many boards, use the lineup, counted on 2026-12-11. A snapshot for review; the seeder ignores them. |
| `submitters` | `team`, `external` or `both` |
| `note` | For a renamed lineup, its earlier name. For a `pending` row, the reason and the entry (`board/spec_id`). For a rejected lineup, `rejected:` and the reason. |

Several rows can share a `display_name`: lineups that differ only in tier, size, snapshot, or
a model that only chooses, scores or coaches.
A `pending` row stands for one entry, not a lineup, so the same lineup can have several pending
rows; it is never served as a name. Every named row is served.

**Review of a naming PR.** Kevin and Irina review it like any PR. An entry shows under its
submitted name until the PR merges. For a name they reject:

- the row stays, with an empty `display_name`, its recipe and `rejected:` plus the reason in
  `note`, so the lineup is not proposed again and its entries keep their submitted names;
- later Vs of the same prefix in that PR move down to close the gap (none of them is served
  yet; merged Vs never change);
- a rejected code turns every row in the PR that uses it into a `pending` row with the reason.

A rejected lineup can be named later only by a PR that removes its row and adds the name.

**Recipe format.** `fusion[<panel> -> <aggregator>]`, where the panel is model IDs and
sub-fusions joined by ` + `, and the aggregator is a model ID, a sub-fusion, `vote`, `pick` or
`rank(<scoring model>)` (a `Rank` with no model in its `signals`, scored by a number such as
`cost_usd`, is "name pending"). `pipeline[<stage> > <stage>]`, `route[<branch> | <branch>]`
with `abstain` for an empty branch and `; selector <model>` when a selector model picks the branch,
`loop[<members>; coach <model>]` and `loop[<model>]`; loop members are joined by ` + ` in
panel order, and several selectors or `rank` scorers by ` + ` in the order the recipe records them. Models that only choose, score or coach
are in the recipe even though they are not in the name, so every row is one exact lineup. Models and sub-fusions are in
the same order as in the name, so two entries with the same models in a different order have
the same recipe.

## Examples

| Submitted name (board) | Display name | Recipe |
| --- | --- | --- |
| `fable_plus_gpt` (DRACO 3-Pass) | `PanelSynth FaGp-Op V1` | Fable 5 + GPT-5.5 → Opus 4.8 |
| `trio_argon_synth` (47 boards) | `PanelSynth OpArAs-Ar V1` | Opus 5.5 + Argon + Astra → Argon |
| `astra6+fable52+argon4_opus55-synth` (MMMU MC) | `PanelSynth FaArAs-Op V2` | Fable 5.2 + Argon + Astra → Opus 5.5; V1 used Fable 5.1 |
| `astra6pro+fable52+argon4_argon4-synth` (MMMU MC) | `PanelSynth FaArAs-Ar V2` | Fable 5.2 + Argon + Astra Pro → Argon; the tier is a detail |
| `aug_2026_trio` (HealthBench) | `PanelSynth OpKiSl-Op V1` | Opus 5 + Kimi K3 + GPT-5.6 Sol → Opus 5 |
| `gemini-3-flash-preview+…` (LSAT-AR) | `PanelSynth 5xGe-Ge V1` | 5× Gemini 3 Flash → Gemini 3 Flash |
| `phi-4+ministral-3b-2512+ministral-14b-2512` (LSAT-AR) | `PanelSynth PhMnMn-(MnMn-Mn) V1` | Phi-4 + Ministral 3B + 14B → a Ministral 3B + 14B sub-fusion |
| `panel_2026q3_opus55_synth` (FrontierScience) | `PanelSynth FaAsGr-As V1` | Fable 5.1 + Astra + Grok 4.7 → Astra; the submitted name says Opus |
| `agreement_cascade_deepseek_gemini` (BBH) | `Route (DeGe-Vote)\|Op V1` | DeepSeek V4 Flash + Gemini 3 Flash vote; Opus 5.5 answers when they disagree |

## Open points

Each open point that asks for a decision is settled in this guide's review PR: its answer is
written into the rules above and the point is removed before the PR merges. Points marked
"decide when one appears" or "a later PR" stay as known limits.

- **Proposed codes:** `Ha` Haiku, `Os` gpt-oss, `Ca` Carbon, `Hy` Hydrogen, `Lu` Luna, `Nn`
  Neon, `Li` Ling. `Os` treats "oss" as a model name, like Sol and Luna; with `Gp` it would join
  the GPT version order, which an open-weights model does not belong to. gpt-oss has no version
  in its name, so its version is `1`.
- **The supplement:** the method words `Pipeline` and `Loop`, making `Route` final, the aggregator `Rank`,
  the stage separator `>`, the branch name `Abstain`, dropping wrappers at every level, naming
  a vote over one member as the member, and keeping every model that only chooses or coaches
  (selector, `Rank` scorer, loop coach, judge) out of the name.
- **Judge aggregator:** 17 entries, all from outside submitters, wait for a method word.
  Proposed: `PanelJudge 5xGe V1` where it is the last step (9 entries), and `Judge` as the
  aggregator inside a sub-fusion, e.g. `(HaGe-Judge)` (8 entries). The alternative is to reuse
  `Pick`, which would then cover a rule or a model picking.
- **Hand-written names:** whether a person may write the name of an entry too tangled for the
  rules, approved in a PR like any other. The one case is Kevin's Route example
  `Route Gl|(NePh-Gl) V1`, which also broke the order rule (Phi is `microsoft`, before
  `nvidia`). Its entry (`inspect-pubmedqa/cure_pubmedqa_glm_primary`) nests gates four deep, so
  it is "name pending"; with a yes it would be `Route Gl|(PhNe-Gl) V1`. That name leaves out
  four `fail_closed` branches and a one-member pick, which the rules would otherwise have to
  name.
- **One code covers a family's tiers**, so Flash and Pro lineups share one V order. Kevin's
  names already do this: `PanelSynth DeQwGl-Gl V1` is DeepSeek V4 Pro + Qwen3.8 2.4T +
  GLM 5.3, and V2 is DeepSeek V4.1 Flash + Qwen3.8 27B + GLM 5.3 Flash. The same can happen
  with `Ge`, `Gp`, `Qw`, `Ki` and `As`. Proposed: keep it; a descriptor or separate codes are the
  alternatives.
- **Repeats of near-identical models.** Repeats count identical model IDs, as Kevin's guide
  says. So two Gemini 3.5 Flash and one Gemini 3.5 Flash Lite are `GeGeGe`, not `3xGe`, even
  though tier is a detail elsewhere. A run of repeats followed by another model with the same
  code (`3xGe` then `Ge`) would print as `3xGeGe`, which reads like 3 × `GeGe`. No prod entry
  has either case; decide when one appears. Repeats also mean a newer version is not always
  the next V: upgrading one member of `PanelVote 3xGe V1` gives `GeGeGe`, a new prefix that
  starts at V1. None on prod.
- **Routes whose branches name the same models** differ only in prompts and settings, so the name shows the
  same lineup twice: `Route (FaNnAsQw-Nn)|(FaNnAsQw-Nn) V1`, `Route (HyAs-Nn)|(HyAs-Nn) V1`.
  Correct under the rules, but a reader learns little from it.
- **Route conditions are details.** Two routes over the same models get the same name whether a
  vote, a confidence score, an answer being given or a keyword rule picks the branch. Correct
  under the rules; a condition word could be added if readers need it.
- **Glossary:** `CONTEXT.md` defines a Fusion as members followed by one synthesizer, while
  `PanelVote`, `PanelPick`, `Route` and `Loop` names cover shapes without one. This guide adds
  "Fusion Display Name" there for any composed Candidate (a Fusion, a Pipeline, a Corrective
  Loop or a routed Recipe), so the glossary's narrower Fusion and the names' wider use differ.
- **Lacey's naming conventions:** Kevin plans to merge this guide with Lacey's marketing model
  naming document; that merge lands as a later PR to this file.
- **Release dates** are OpenRouter's listing dates (`created` in its public models API, read on
  2026-12-11). Ling 3.0 Tiny (`inclusionai/ling-3.0-tiny`) is used on prod through an
  OpenRouter route but is not in OpenRouter's public model list, so it has no date and its
  `model_name` comes from the model ID.

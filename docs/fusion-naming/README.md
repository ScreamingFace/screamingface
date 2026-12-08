# Fusion naming guide

Every fusion entry on the leaderboard gets one display name, built from its recipe. The name
says which models run and how their answers are combined. Everything else about the entry
(exact model IDs, tiers, sizes, snapshots, prompts, effort, temperature, gate settings and the
name the submitter used) is kept in the entry's metadata and shown in its details.

Author: Kevin McDonough (guide of 2026-12-07, approved in #scream-sota by Irina). Kevin's
answers of 2026-12-07 and the engineering supplement for pipelines and loops are folded in
below. Tracked in `OME-2144`.

| File | What it holds |
| --- | --- |
| `README.md` | These rules |
| `abbreviation-table.csv` | One row per model ID: its code, version, tier, size, snapshot and release date. The naming code reads this file. |
| `name-registry.csv` | The approved names, one row per exact lineup. It seeds the scoreboard's name registry (`OME-2145`). |

**How it changes.** This directory is the source of truth. A change to a rule, a new model
code, a new method word or a tier label lands through a GitHub PR, with Irina and Kevin as
reviewers. Codes never change once merged.

## Name structure

`<Method> <Panel>-<Synth> V<N> (<label>)`

| Part | Holds | Example |
| --- | --- | --- |
| Method | How the answers are combined | `PanelSynth` |
| Panel | Panelist codes in provider order, no separator | `FaArAs` |
| Synth | Synthesizer code (PanelSynth only) | `Op` |
| Version | Rises when a member moves to a newer model version | `V2` |
| Label | Optional and rare; see "Tier labels" | `(Flash)` |

`PanelSynth FaArAs-Op V2` is Fable 5.2, Gemini 4 Argon and GPT-6 Astra as panelists, with
Opus 5.5 as the synthesizer.

## What changes the name

Only model identity changes the name: which model families run (the codes) and which version
of each (the V). Nothing else does.

| Difference between two entries | Same name? | Where it is recorded |
| --- | --- | --- |
| A different model in any slot | No, different codes | Name |
| A newer version of a model, e.g. Fable 5.1 → 5.2 | No, next V | Name |
| A different tier, e.g. GPT-6 Astra → GPT-6 Astra Pro | Yes | Metadata |
| A different size, e.g. Qwen3.8 27B → 2.4T-A95B | Yes | Metadata |
| A different snapshot, e.g. DeepSeek V4 Pro 0423 → 0813 | Yes | Metadata |
| Different prompts (panel or synthesizer) | Yes | Metadata |
| Different effort, temperature, rounds or gate settings | Yes | Metadata |

So several entries on one board can share a name. Each stays its own row, ranked on its own
score, and its details show what differs.

### Tier labels

A label such as `(Pro)` or `(Flash)` is added only case by case, when two entries would
otherwise share a name and the tier difference matters for what the entry is for. Example:
three Gemini 3.5 Pro panelists with a Pro synthesizer, next to the same lineup on Flash, would
be `PanelSynth 3xGe-Ge V1 (Pro)` and `PanelSynth 3xGe-Ge V1 (Flash)`. The naming code never
adds a label on its own. It marks the entry "name pending", and the label is decided in a PR.

## Abbreviations

- **Name part.** Use the model name where one exists (Argon `Ar`, Astra `As`, Opus `Op`, Sol
  `Sl`), otherwise the family name (Gemini `Ge`, GPT `Gp`, Qwen `Qw`). Take its first two
  letters.
- **Not in the code:** tiers (Pro, Flash, Lite, Mini, Max, Prime, Lightning), sizes (27B,
  2.4T-A95B), snapshot dates (0813, 2512) and preview status. They are columns of
  `abbreviation-table.csv` and go to the entry's metadata.
- **Clashes.** A new name part whose two letters are taken uses its first letter plus its next
  unused consonant. Ministral is `Mn` because Mistral holds `Mi`; Sol is `Sl` because Sonnet
  holds `So`; Neon is `Nn` because Nemotron holds `Ne`. "New" means first seen in the table
  later (`code_first_seen`). Existing codes never change.
- **Order.** Panelists sort by OpenRouter provider slug, then code, then version.
- **Repeats.** A model used twice is written twice (`OpOp`). Three or more identical models
  use `<N>x`, e.g. `5xGe`. Different versions of one family are different models: `FaFa` is
  Fable 5.1 + 5.2.

The codes in use are in `abbreviation-table.csv`. Rows with `code_status = proposed` are new
in the PR that adds them and become `approved` when it merges.

## Versions

- V counts version sets within one prefix (method plus codes), across all boards. V1 is the
  oldest set of model versions.
- A set takes the next V when at least one member is newer and none is older. Versions compare
  by the `version` column of the table, as numbers part by part (`5.10` is newer than `5.9`).
  The `release_date` column breaks ties and orders models that share a version string.
- **Known gap.** An entry whose models are older than an existing V of the same prefix has no
  rule yet, and neither does a set that is newer in one slot and older in another. No such
  entry exists on prod (checked 2026-12-07). The naming code marks it "name pending" and we
  decide when the first one appears.

## Methods

| Method | What combines the answers | Example |
| --- | --- | --- |
| `PanelSynth` | A synthesizer model writes the final answer | `PanelSynth OpArAs-Ar V1` |
| `PanelVote` | Majority vote, no model; the synth slot is dropped | `PanelVote 3xGe V1` |
| `PanelPick` | A rule picks one answer, no model | `PanelPick SoGeGp V1` |
| `Route` | A gate sends each question down one branch; branches are separated by `\|` | `Route Gl\|(NePh-Gl) V1` |

### Nesting

The method names the outermost layer. Any panelist or synthesizer slot can hold a sub-fusion in
parentheses, written `<panel>-<aggregator>`; the aggregator is a code, `Vote`, `Pick` or `Rank`.
Single models come first, then sub-fusions in alphabetical order. One V covers every model at
every level: `PanelSynth Ge-(So-Gp) V1`, `PanelSynth (3xGe-Ge)(SoGeGp-Ge)(SoGeGp-Vote)-Ge V1`.

### Supplement: pipelines, cascades and loops (proposed, 2026-12-08)

These shapes are on the leaderboard but were not in the 2026-12-07 guide. Counts are entries
on prod on 2026-12-07; all but one come from outside submitters.

| Shape | Entries | Name | Reads as |
| --- | --- | --- | --- |
| A pipeline with one stage | 40 | Name the stage, e.g. `PanelSynth AsFaAr-Op V1` | The wrapper adds nothing |
| Panel, then a model | 7 | `Pipeline (GeHa-Rank)>Ge V1` | Stages joined by `>`; `Rank` is an aggregator like `Vote` and `Pick` |
| Cascade: a panel votes, a model answers when it disagrees | 17 | `Route (DeGp-Vote)\|Op V1` | A Route whose first branch is a voting panel |
| Rule-based routing | 6 | `Route (AsHy-Ca)\|Abstain V1` | As `Route` above; `Abstain` names a branch that gives no answer |
| Corrective loop | 3 | `Loop DeMn-Gp V1` | Members, then the judge in the synthesizer slot |
| Self-corrective | 5 | `Loop Op V1` | One model revising its own answer |
| Judge reducer | 2 | To decide | Depends on what the judge recipe holds |

A shape nested deeper than these names read well (for example a gate inside a gate inside a
gate) gets "name pending".

## Naming process

The same steps name a new entry and translate an existing one. Work from the recipe, never from
the submitted name, which can be wrong.

1. Set the method from the outermost layer.
2. Look up each model in `abbreviation-table.csv`. A model with no row makes the entry "name
   pending" until a PR adds it.
3. Order the panel, apply repeats and the multiplier, and nest sub-fusions.
4. Look up the prefix in the registry. Identical model IDs reuse the name; a newer version set
   takes the next V; a tier, size, snapshot or prompt difference keeps the name; a new prefix
   starts at V1.
5. Record the entry's metadata: exact model IDs, tiers, sizes, snapshots, prompts, effort,
   gate settings and the submitted name.
6. Add the registry row.

"Name pending" never blocks a score. The entry shows under its submitted name until the name is
settled.

## Examples

| Submitted name (board) | Display name | Recipe |
| --- | --- | --- |
| `fable_plus_gpt` (DRACO 3-Pass) | `PanelSynth FaGp-Op V1` | Fable 5 + GPT-5.5 → Opus 4.8 |
| `trio_argon_synth` (46 boards) | `PanelSynth OpArAs-Ar V1` | Opus 5.5 + Argon + Astra → Argon |
| `astra6+fable52+argon4_opus55-synth` (MMMU MC) | `PanelSynth FaArAs-Op V2` | Fable 5.2 + Argon + Astra → Opus 5.5; V1 used Fable 5.1 |
| `astra6pro+fable52+argon4_argon4-synth` (MMMU MC) | `PanelSynth FaArAs-Ar V2` | Fable 5.2 + Argon + Astra Pro → Argon; the tier is metadata |
| `aug_2026_trio` (HealthBench) | `PanelSynth OpKiSl-Op V1` | Opus 5 + Kimi K3 + GPT-5.6 Sol → Opus 5 |
| `gemini-3-flash-preview+…` (LSAT-AR) | `PanelSynth 5xGe-Ge V1` | 5× Gemini 3 Flash → Gemini 3 Flash |
| `phi-4+ministral-3b-2512+ministral-14b-2512` (LSAT-AR) | `PanelSynth PhMnMn-(MnMn-Mn) V1` | Phi-4 + Ministral 3B + 14B → a Ministral 3B + 14B sub-fusion |
| `panel_2026q3_opus55_synth` (FrontierScience) | `PanelSynth FaAsGr-As V1` | Fable 5.1 + Astra + Grok 4.7 → Astra; the submitted name says Opus |

## Open points for this PR's review

- **Proposed codes:** `Ha` Haiku, `Os` gpt-oss, `Ca` Carbon, `Hy` Hydrogen, `Lu` Luna, `Nn`
  Neon, `Li` Ling. `Os` treats "oss" as a model name, like Sol and Luna; with `Gp` it would join
  the GPT version order, which an open-weights model does not belong to.
- **The supplement:** the method words `Pipeline` and `Loop`, the aggregator `Rank`, the stage
  separator `>` and the branch name `Abstain`.
- **Glossary:** `CONTEXT.md` defines a Fusion as members followed by one synthesizer, while
  `PanelVote`, `PanelPick`, `Route` and `Loop` names cover shapes without one. This PR adds
  "Fusion Display Name" there and says it names every composed Candidate shown as a fusion on
  the leaderboard.
- **Lacey's naming conventions:** Kevin plans to merge this guide with Lacey's marketing model
  naming document; that merge lands as a later PR to this file.
- **Release dates** are OpenRouter's listing dates (`created` in its public models API, read on
  2026-12-08). Ling 3.0 Tiny is not on OpenRouter and has none.

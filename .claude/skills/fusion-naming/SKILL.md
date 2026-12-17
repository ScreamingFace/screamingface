---
description: Fusion display names on the ScreamingFace leaderboard — how a fusion entry is named (`PanelSynth OpArAs-Ar V1`), with a supplement for pipelines, routes and loops, the model code table, versions, and when a name is pending. Use whenever naming, renaming, backfilling or reviewing the name of a composed leaderboard entry; adding a model code; submitting fusions (e.g. SOTA runs); or touching the scoreboard's display-name or name-registry code.
user_invocable: true
---

# Fusion naming

The rules live in **`docs/fusion-naming/README.md`**. Read it before naming anything; this skill
only points there and lists the mistakes that are easy to make.

| File | Use it for |
| --- | --- |
| `docs/fusion-naming/README.md` | The rules: structure, codes, versions, methods, supplement, open points |
| `docs/fusion-naming/abbreviation-table.csv` | Model ID → code, version, tier, size, snapshot, release date |
| `docs/fusion-naming/name-registry.csv` | Every lineup on prod with its name. A row with no name and no recipe is a pending entry; a row with a recipe and no name is a rejected lineup |

## Rules that are easy to get wrong

- **Name from the recipe, never from the submitted name.** Submitted names are often wrong
  (one says Opus where the recipe synthesizes with Astra).
- **Only the recipe's shape and the models' identity change the name.** Shape is the method,
  the slots and the nesting; identity is the codes and the V. A name lists only models that
  write an answer or a draft of one: a selector, `Rank` scorer, loop coach or judge is a detail, like
  tier, size, snapshot, prompts, effort and temperature. Two entries on one board can share a name;
  they stay two rows.
- **The display name never replaces `spec_id`.** Ranking is keyed on `(spec_id,
  benchmark_revision)`, and `spec_id` is part of every history URL.
- **Versions compare by the `version` column only.** Same version, different tier, size or
  snapshot: same V. `release_date` is information only.
- **Never invent a code or a descriptor.** A model missing from the table, a version set with no V yet that is older
  than the highest V or newer in one slot and older in another (a set that has a V reuses it), a `judge` aggregator, or a
  shape the guide does not cover makes the entry "name pending". The code never adds a
  descriptor such as `(Flash)`; a person proposes it. The fix is a GitHub PR to `docs/fusion-naming/`, reviewed by Irina and Kevin.
- **What is merged is approved.** Every named row is served; there is no separate approval
  state. New names collect in one open naming PR, and V numbers count rows on `main` and in
  that PR. A rejected lineup stays as a row with no name and `rejected:` plus the reason, so it
  is not proposed again; later Vs in the PR move down to close the gap.
- **Codes never change once merged, and names on `main` are never renumbered.** A new code
  follows the clash rule in the README: a code already in the table keeps its letters.

## Where the code lives

- Display name and registry storage: `OME-2145` (scoreboard).
- Naming on submit and the operator command that reruns it: `OME-2140`.
- Backfill of existing prod entries: `OME-2121`.

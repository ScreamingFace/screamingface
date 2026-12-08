---
description: Fusion display names on the ScreamingFace leaderboard — how a fusion, pipeline, cascade or loop entry is named (`PanelSynth OpArAs-Ar V1`), the model code table, versions, and when a name is pending. Use whenever naming, renaming, backfilling or reviewing the name of a composed leaderboard entry; adding a model code; submitting fusions (e.g. SOTA runs); or touching the scoreboard's display-name or name-registry code.
user_invocable: true
---

# Fusion naming

The rules live in **`docs/fusion-naming/README.md`**. Read it before naming anything; this skill
only points there and lists the mistakes that are easy to make.

| File | Use it for |
| --- | --- |
| `docs/fusion-naming/README.md` | The rules: structure, codes, versions, methods, supplement, open points |
| `docs/fusion-naming/abbreviation-table.csv` | Model ID → code, version, tier, size, snapshot, release date |
| `docs/fusion-naming/name-registry.csv` | Approved names, one row per exact lineup |

## Rules that are easy to get wrong

- **Name from the recipe, never from the submitted name.** Submitted names are often wrong
  (one says Opus where the recipe synthesizes with Astra).
- **Only model identity changes the name.** Tier, size, snapshot, prompts, effort and
  temperature go to metadata. Two entries on one board can share a name; they stay two rows.
- **The display name never replaces `spec_id`.** `spec_id` is the ranking key and part of every
  history URL.
- **Never invent a code or a tier label.** A model missing from the table, a tier clash, a model
  set older than an existing V, or a shape the guide does not cover makes the entry "name
  pending". The fix is a GitHub PR to `docs/fusion-naming/`, reviewed by Irina and Kevin.
- **Codes never change once merged.** A new code follows the clash rule in the README.

## Where the code lives

- Display name and registry storage: `OME-2145` (scoreboard).
- Naming on submit and the operator command that reruns it: `OME-2140`.
- Backfill of existing prod entries: `OME-2121`.

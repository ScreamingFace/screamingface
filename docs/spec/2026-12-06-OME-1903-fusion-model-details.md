# OME-1903 — Fusion model visibility

## Problem
The ranked table shows providers, not model names. A fusion name may be arbitrary, so it is not evidence of which models were declared.

## Approved behavior
- Add a compact model summary beneath a fusion's submission name, with an explicit keyboard/touch expansion for all declared routes.
- Use the selected score's stored models, never parse a display name or guess from provider names.
- Label the data as declared models; distinct model count is not member count, role, topology or verified execution evidence.
- Keep provider and weight information, ranking, scores, author credit, dates and Run menu.
- Missing model evidence must be marked unavailable rather than guessed. Do not fetch one score detail per row in the shipped page.
- Repeated routes are displayed once in stable order; provider-qualified route values remain available.
- Match server-rendered/no-JavaScript behavior and enhanced table behavior.

## Evidence
The ranked route already loads FrontierMemberModels for each exact source_id in its transaction. The public ScoreSchema exposes models when reported. RankedLeaderboardEntry currently omits them under an older payload-minimization decision; this feature would add an optional, bounded projection on the ranked response.

## Scope
Scoreboard only. No new model identity system, diagram, model-card pages, historical backfill or changes to SDK/model classification. Row compaction remains OME-1920 and is not included.

## Independent delivery — 11 December
The user confirmed that abbreviation work is proceeding separately. Keep this feature independent of OME-2144/OME-2145: existing submission names remain unchanged, and the disclosure shows full declared model routes. The current naming project does not block this work.

## Approved placement — 21 December
The user approved implementation of the current-style mock: a compact native disclosure beneath the fusion name, labelled with the distinct declared model count. Opening it reveals full provider-qualified routes without a separate declaration disclaimer. Missing information gets an explicit non-interactive unavailable label. Solo, unknown and external rows gain no disclosure. No new dependencies, migrations, model naming or role inference.

## Wire contract
An optional `declared_models` list is added only to public ranked fusion rows with usable declarations. It reuses the exact source score's already-read model list, deduplicating identical routes in order. Other responses retain their existing fields. The UI supports an older server that omits the field.

## Display cleanup approved — 21 December
Hide a leading `openrouter/` in the visible route label, keeping the model publisher. Expose the exact full route in the label's native hover title. Count and deduplicate by the full stored route, before display formatting; other provider prefixes are unchanged. This supersedes displaying the full routing prefix inline.

## Note removal approved — 21 December
Remove the separate “Declared by the submitter; not verified execution.” paragraph. Keep “declared models” in the disclosure label and preserve all route data and hover titles.

---
status: draft
date: 2026-11-18
ledger: docs/work/2026-11-18-hubspot-submission-sync.md
epic: OME-1504
---

# HubSpot submission sync

## Problem

The program team tracks people working toward a leaderboard result on the 😱 SOTA deal
pipeline in HubSpot. Today someone moves those cards by hand, and only for grantees. Anyone
else who submits is invisible to them. The scoreboard already knows each submitter's verified
email, which boards they submitted to, and whether a result is on the Pareto frontier.

## Goal

Within minutes of a new submission from an outside submitter, HubSpot shows that person as a
contact with a card on the 😱 SOTA pipeline, in the stage that matches how far they have got.
A HubSpot outage delays this and never fails or slows a submission.

## Non-goals

- Imports from other leaderboards (deferred to next quarter's planning).
- Co-authors and lab principal investigators: one card per submitter.
- Private boards (decision 5): left out until Irina decides.
- Moving a card backwards when a result is later beaten.
- Cards in Dropped out (Filip, 2026-11-18): the job neither moves them nor writes their
  fields, even when the person submits again. Moving a card into or out of Dropped out is the
  team's call.
- Sending email to anyone.

## Facts this design rests on

- In production `submitted_by` is the `X-User-Email` Envoy stamps after verifying a
  Cloudflare Access JWT (`auth_mode: cloudflare_headers`, infra `values/prod.yaml`). The client
  cannot name itself.
- Prod on 2026-11-18: 11 identities, all emails; 3 on `openmined.org`; 8 external with 52
  (board, recipe) pairs; nothing on a private board (ledger, Evidence).
- Frontier membership is `compute_pareto_frontier_ids` over `leaderboard_pareto_inputs` at the
  board's registered revision; a board without a registered revision has no frontier
  (`routes/leaderboard.py`, the D12 gate).
- Re-grades (#1896, OME-1909) add rows that link to their source with `regraded_from_id`.
- The scoreboard namespace denies egress by default; each allowed destination is a
  NetworkPolicy in the infra repo (`kubernetes/apps/sf-scoreboard/base/netpol.yaml`).
- Secrets reach pods from Azure Key Vault through ExternalSecrets (`base/secrets.yaml`).
- HubSpot, read with the sync key on 2026-11-18 (schema and counts only): scopes
  `crm.objects.{contacts,deals}.{read,write}`, `crm.schemas.{contacts,deals}.read`. The key sees
  48,764 contacts and 587 deals, 35 of them on 😱 SOTA (pipeline `941434182`).
- Bennett restructured the pipeline on 2026-11-19 (read back the same day). Stages by display
  order: Onboarding `1450673809` (0), Engaged `1489861179` (1), Submission 1 `1450673810` (2),
  Submission 2 `1450673811` (3), Submission 3 `1450673812` (4), Project completed `1493808525`
  (5), Publication `1493807640` (7), Dropped out `1450673814` (8). The SOTA stage is gone;
  Project completed, Publication and Dropped out are set by hand.
- Deal fields: 😱 Leaderboard entry = `sf_leaderboard_url` (string); 😱 Submissions =
  `sf_submission_count` (number); 😱 SOTA achieved = `sf_sota_achieved` (bool); 😱 SOTA entry =
  `sf_sota_entry` (string, the leaderboard link). Contact field: 😱 Last Active Date =
  `sf_last_active_date` (date). Bennett confirmed the sync may write it (2026-11-19).
- The Client labels every run with one `candidate_kind` (`model`, `fusion`, `pipeline`,
  `corrective_loop`, `self_corrective`, `gate`; `_evaluation/model.py:402`) in the submission's
  `metadata`, and with a `_sf_recipe` note in its url4. Rule B reads neither (see the SOTA flag
  below): since 2026-12-01 it counts the model calls in the run's own url4.

## Behaviour

### Which scores are eligible

A score is sent when all of these hold:

1. Its board is public.
2. It is not a re-grade (`regraded_from_id` is null, once that column exists).
3. `submitted_by` is an email: one `@`, a non-empty local part and a non-empty domain,
   split with `str.rpartition`, no regular expression.
4. The domain is not `openmined.org`, and the full address is not on the configured
   internal list (`SCOREBOARD_HUBSPOT_INTERNAL_EMAILS`).

Every other score gets a sync row marked `skipped` with the reason, so it is never
re-examined and the reason is auditable.

### What the card shows

For one submitter:

- **Submission count** = the number of distinct (board, `spec_id`) pairs among their eligible
  scores. A rerun of the same recipe on the same board adds nothing.
- **Target stage:** Submission 1, 2 or 3 for a count of 1, 2, or 3 and more.
- **Forward only:** a card in Onboarding, Engaged or an earlier Submission stage moves to the
  target if the target is later. A card in Project completed, Publication or Dropped out is
  never moved (those are set by hand).
- **SOTA flag (rule B, Filip, 2026-11-20, "for starters"):** a submission qualifies when
  1. it is a fusion: its url4 makes two or more model calls (Irina, 2026-11-19: only a
     fusion, not a solo model; Filip and Irina, 2026-11-26: one model sampled several times
     and combined, "self fusion", is a fusion too);
  2. the board, at its registered revision, has at least one solo reference: an entry whose
     url4 makes exactly one model call, or an imported single-model baseline;
  3. its score is strictly higher than every solo reference on that board.

  The job parses the stored `url4_expression` with the `url4` package (PyPI range `>=1.4.1,<2`, locked at 1.4.1) and counts
  the model calls in the Candidate: every call whose route is not a ScreamingFace operator
  (`/ensemble/...`) or grading (`/benchmarks/...`), including calls inside branch bodies and
  inside sub-programs written into an operator's instruction (a corrective loop's member) or a
  call's input. A call's input is read as code, as url4 runs it: every call in it counts, in
  any form, however many. Only those places are opened: a model call's prompt and any data text
  never are. A file reference (`/blob/sha256/<hex>`, or the same under `url4://<node>`) is
  fetched, not called, and counts as no call. A program is a group with an intent, `(...)!'...'`, or one `route(input)!'prompt'`
  call, and it makes at least one call, so a prompt or value such as `/no_think` is never a
  call. A branch body this parser cannot read makes the run unreadable, and so does any
  iteration whose rows do not come from an operator (a gate's open branch, a loop's next
  round), since its body runs once per row. A url4 that names
  `candidate` other than exactly once is unreadable. The
  `_sf_recipe` note and `metadata.candidate_kind` are never read: they are labels, and nothing
  ties them to what the run executes (Dmitry, #2074 review, 2026-11-30). A call counts in both
  url4 forms, `route(input)!'prompt'` and a bare `route?q=...`. A run whose url4 cannot be
  read, that makes no model call, or that calls a route the count cannot place (an absolute URL,
  a remote url4 node) is neither a fusion nor a solo reference. **Fail closed:** a verdict waits only while
  learning what a ranked run with unreadable calls was could show the fusion qualified at the
  time. With a readable solo it beats, a run scoring at least as high could be the solo it fails
  to beat (a flag is never cleared). With no readable solo, a run scoring lower could be the
  solo it beats; if none scored lower, it did not qualify either way and is decided False. A
  fusion that loses to a readable solo is decided False. A score of 0 is a real score. A run
  whose own calls cannot be read is judged as if it were a fusion: if it could not qualify even
  then, it is decided False; otherwise it waits. Reading a url4 never stops a sync run: any
  error while parsing or counting makes that run unreadable. The job logs the board id with
  the count of unreadable runs (reviews of #2074, 2026-12-01 and -02). A routed run (a gate over two or more models) counts as a
  fusion, though each Case runs one branch.
  Checked on prod 2026-12-02: all 668 public board entries read; the same four people
  qualify as with the note; the runs where note and count differ make one model call.

  **Known limits** (third review of #2074, 2026-12-02; none reachable from a run the current
  Client compiles): url4's fan-out reduce (a weighted group with a text intent) calls the
  Engine's default model without a visible route, so it is not counted; `/route-answer` and
  `/classify` count as one model call each. The url4 and the score are both the submitter's
  own, unverified at ingest: the count stops honest mislabelling, not a submitter who writes a
  url4 to win the flag. The scoreboard parses with url4 1.4.1 (PyPI) while the Client and
  Engine use 2.0: a form 1.4.1 cannot read makes a run unreadable, which withholds flags until
  the pin moves (the verdict waits, below), so move the pin when url4 2.x reaches PyPI.

  Decided when the job first processes the submission, and recorded in the sync row. A
  verdict an unreadable run blocks is recorded as undecided, with a snapshot of what the job
  saw (`sota_snapshot`: the fusion's score, the best readable solo, and each unreadable run with
  its score). Every later run decides it again against that snapshot, reading only those runs'
  calls with the current parser, never the board as it is by then: a run submitted afterwards
  can neither award nor take back the flag. A run deleted before it could be read, scoring at
  least as high, closes the verdict as False. Each retry saves its learned classifications even
  while the verdict waits: learned solo scores join the best solo reference, known fusions
  leave the unreadable set, and the candidate's known shape is retained. Deleting a classified
  rival later cannot erase that evidence. Each refresh reads and locks the current sync row,
  then saves either its progress or its final verdict in the same transaction, so overlapping
  retries cannot replace newer evidence with an older snapshot.
  A sent row that then qualifies is queued again,
  so the flag is written (reviews of #2074, 2026-12-02). A waiting row with no snapshot (only
  an earlier build of #2074 run for real could leave one) is logged as a warning and decided by
  hand. Rejected: deciding every such case False at once and letting an operator reset rows by
  hand (simpler, about 150 lines and a migration fewer). Kept the automatic re-check because a
  parser change (url4 2.x on PyPI) can make many runs readable at once, and resetting their
  rows one by one is the kind of manual step that gets missed. A run marks as sent only the rows it read, and only while they still carry the verdict
  it read; a decided verdict is stored by one conditional update against the row's current
  status. Either way, a run that overlaps another cannot leave a flag marked as sent that was
  never written.
  On the first qualifying submission, set `sf_sota_achieved` = true and `sf_sota_entry` to
  its public page. Set once, never cleared, never moved to a later entry. Changed 2026-11-26
  from the Client's `candidate_kind` label (Irina): it called an external submitter's two-model
  gdpval-text duo `pipeline`, so the flag missed it. `Score.models` was rejected too: it
  lists each route once, so three samples of one model plus a selector look like one call.
  Rejected after Dmitry's review: using the Client's full Recipe decoder (the Client package
  bundles the scoreboard itself, so the scoreboard cannot depend on it), a stored shape column
  filled by a separate job, and a second Recipe validator in the scoreboard; each adds a
  moving part the call count does not need.
  Rejected alternatives: top
  score alone (trivial on empty boards), the Pareto frontier (7 of 8 people on 2026-11-19).
- **😱 Last Active Date (contact):** the time of the newest eligible submission, written
  only when later than the stored value.
- **😱 Leaderboard entry:** the public page of the newest eligible submission,
  `https://leaderboard.screamingface.ai/spec.html?benchmark=<id>&spec=<spec_id>`.
- **😱 Submissions:** the submission count (type to confirm, Open questions).

### Matching in HubSpot (Bennett's rules)

1. **Contact:** look up by email (`idProperty=email`). Create it only if none exists, with
   `email` and the name "Unknown" (decision of 2026-11-18; Stephen's identity provider will
   replace it later).
2. **Card:** read the contact's associated deals and keep those in the SOTA pipeline.
   - none: create one in the stage computed above and associate it with the contact;
   - one in Dropped out: change nothing; the rows are `skipped` with reason `dropped_out`;
   - one in Project completed or Publication: keep the stage, still update the fields;
   - one in any other stage: update it;
   - more than one: change nothing and mark the row `failed` with reason `ambiguous_card`, so
     a person picks the right card.
3. **Never overwrite a hand-typed value.** Before writing a property, read its history. Write
   only when the property is empty or its latest value came from this integration (its
   history entry's source is this app's integration). Otherwise leave it and log
   `kept_manual_value`.
   A parsed history timestamp without a timezone cannot establish the latest write: fail that
   contact with `hubspot_bad_response` and backoff, then continue with the next contact.
4. The job writes only: on the card, the stage, 😱 Leaderboard entry, 😱 Submissions, and
   (once the rule exists) 😱 SOTA achieved and 😱 SOTA entry; on the contact, 😱 Last Active
   Date and, on create only, the name. Pipeline and stages are configured by HubSpot id,
   never matched by label.

## Design

### Sync table

New model `HubSpotSyncRecord` (table `hubspot_sync`), one row per score:

| Field | Meaning |
|---|---|
| `score` | FK to `scores`, unique, `ON DELETE CASCADE` |
| `status` | `pending`, `sent`, `skipped`, `failed` |
| `reason` | skip or failure reason, bounded text |
| `on_frontier` | frontier membership recorded the first time the job processes the score |
| `attempts`, `next_attempt_at` | retry with exponential backoff, capped |
| `created_at`, `updated_at` | audit |

It stores no email: the address stays on `scores`, so a purge of a score removes the sync row
with it. Recording `on_frontier` once makes a retry send the same stage a first attempt
would have.

Delete paths that count deleted rows (`delete_scores`, `retire_benchmark`,
`purge_private_benchmark`) must keep their exact counts. On SQLite a cascade counts toward
the delete (found in OME-1708), so they delete sync rows first in the same transaction. Each
gets a test.

### The job

`python -m scoreboard.hubspot_sync`, a Kubernetes CronJob every 5 minutes,
`concurrencyPolicy: Forbid`:

1. Insert a `pending` row for every score that has none (`scores` left join `hubspot_sync`),
   applying the eligibility rules; ineligible scores become `skipped` at once.
2. Group due `pending` and `failed` rows by submitter, so one person is one HubSpot update per
   run, however many new scores they have.
3. Per submitter: compute count, stage and entry URL from all their eligible scores, apply the
   matching rules, mark that submitter's due rows `sent`. On a HubSpot error, mark them
   `failed` with the next attempt time and move to the next submitter.
   A retry is reported only if the conditional update marks at least one row. If another run
   handles or changes every selected row before the update, do not log a scheduled retry or
   count a failed submitter. The same count rule applies to `ambiguous_card`; if some rows
   remain eligible, mark those rows and count the person once.
4. Stop early on HubSpot's 429 and leave the rest for the next run.

WHY a CronJob and not a task in the web server: the HubSpot key then exists only in the job's
pod, never in the pod that serves public traffic, and a stuck HubSpot call cannot hold a web
worker. The table is the queue, so the submit path does not change at all.

### Ports and adapters

- `scoreboard/crm/port.py`: a `CrmSink` protocol with `find_contact`, `create_contact`,
  `sota_cards`, `create_card`, `update_card`, and property history reads.
- `scoreboard/crm/hubspot.py`: the HubSpot adapter over `httpx` (CRM v3 objects, v4
  associations).
- `scoreboard/crm/dry_run.py`: logs each decision and writes nothing; used when no key is set.
- The job takes the sink from a factory chosen by settings; the core logic never imports the
  adapter.

### Settings

| Variable | Default | Meaning |
|---|---|---|
| `SCOREBOARD_HUBSPOT_TOKEN` | unset | private app token; unset means dry run |
| `SCOREBOARD_HUBSPOT_PIPELINE_ID` | unset | the 😱 SOTA pipeline |
| `SCOREBOARD_HUBSPOT_STAGE_IDS` | unset | ordered stage ids the job may move between: Onboarding, Engaged, Submission 1, 2, 3 |
| `SCOREBOARD_HUBSPOT_INTERNAL_EMAILS` | empty | extra addresses to skip |
| `SCOREBOARD_PUBLIC_BASE_URL` | `https://leaderboard.screamingface.ai` | for the entry URL |

The token is a secret and is never logged; the settings repr masks it.

### Infra (OpenMined/infrastructure, separate PR)

1. Key Vault record `sf-scoreboard-prod-hubspot-token` in `kv-openmined-prod-eastus`, the
   vault the prod `azure-kv` ClusterSecretStore reads. Nobody holds standing write access;
   the owner writes it with `scripts/ops/write-vault-record.sh kv-openmined-prod-eastus
   sf-scoreboard-prod-hubspot-token` (hidden prompt, break-glass grant, write, revoke;
   `docs/runbooks/secret-rotation.md`). The value comes from 1Password (screamingface-infra,
   "HubSpot: ScreamingFace Leaderboard sync"), so it never passes through a chat or a repo.
2. An ExternalSecret `scoreboard-hubspot` in `kubernetes/apps/sf-scoreboard`.
3. A NetworkPolicy allowing the job's pods egress on TCP 443 to HubSpot's API.
4. The chart's new CronJob enabled in `values/prod.yaml`, with the pipeline and stage ids.

Dev and staging run without a token, so they stay dry.

## History

The first run would see every existing score. Recommendation: send the 8 external
submitters' history once, with frontier membership as it is on that day (the submit-time value
is not recoverable), after a dry run whose decisions Irina or Bennett check.

## Test plan

Unit, against a fake `CrmSink`:

- eligibility: public board, re-grade, non-email, `openmined.org`, configured internal address,
  mixed case domain;
- count: reruns on one board count once; the same recipe on two boards counts twice;
- stage: 1, 2, 3, 4 pairs; never moves a card backwards; never moves a card out of Project
  completed, Publication or Dropped out;
- Last Active Date: set on create, moved only forward in time;
- matching: no contact, contact with no card, one card, two cards (`ambiguous_card`);
- hand-typed value kept; integration-written value updated;
- a HubSpot error marks rows `failed` with backoff; a retry sends the recorded stage; 429
  stops the run;
- dry run writes nothing to HubSpot and leaves rows `pending`.

Adapter, against `httpx.MockTransport`: request shapes for lookup, create, associate, update,
history; token never in logs.

Storage: migration test for `hubspot_sync`; `delete_scores`, `retire_benchmark` and
`purge_private_benchmark` keep exact counts with sync rows present.

Manual, before enabling prod: one run against a dummy contact and card, checked in HubSpot and
deleted after (Bennett's rule).

## Acceptance

- A new external submission appears in HubSpot within one CronJob period after the job is on.
- An internal submission, a rerun and a re-grade change nothing in HubSpot.
- With HubSpot unreachable, submissions succeed and the job catches up when it returns.
- No hand-typed property value is changed.

## Accepted risks (Filip, 2026-11-23, after review of #1981)

1. **A duplicate SOTA card is possible and not reliably detected.** HubSpot documents creating a
   deal with its contact association in one request, but promises neither that both commit
   together nor that the association reads back at once. If a create's response is lost and the
   retry (at least 5 minutes later) does not see the card, a second card is created and the
   retry marks the person's rows `sent`. The duplicate surfaces only when that person submits
   again (the run then finds two cards, writes nothing, and marks `ambiguous_card` for someone
   to merge) or in a HubSpot audit. A first card whose association was never saved is invisible
   to the sync entirely. (Corrected 2026-11-23 from "the next run finds two cards", per
   Dmitry's approval of #1981.) Operations watch for duplicates on the 😱 SOTA board; the first
   one seen reopens the stable-identity question below.
   Rejected fixes: a unique integration-owned deal property (needs a schema change by the
   program team, a backfill onto existing cards, and about half a day of code) and a
   `create_unknown` state (parks rows until a person resolves them). Revisit if a duplicate is
   ever seen. Two runs at the same moment can also both create a card; the job's docstring and
   the chart values say not to run it by hand while the CronJob is on.
2. **A board made private during a person's HubSpot calls can still be sent.** Visibility is
   re-checked right before each person's writes; the remaining window is those calls, a few
   seconds, and the board was public when checked. Rejected fix: holding benchmark row locks
   across HubSpot calls, which would make visibility changes wait on HubSpot.

## Open questions

1. **HubSpot names and ids:** answered (Facts).
1a. **One system-owned date:** decided (Bennett, 2026-11-19): the sync writes the contact's
   `sf_last_active_date` on a submission. It was empty on all contacts on 2026-11-18.
2. **Name "Unknown":** decided (Filip, 2026-11-18): `firstname` = "Unknown", `lastname` empty,
   only on create. Names need not be unique in HubSpot; no contact was named "Unknown" before.
3. **New card name:** the 35 existing SOTA cards are named after the person (`<first> <last>`
   on 32). Decided (Filip, 2026-11-19): consistent with them, a new card takes the contact's
   `<first> <last>`, or the email when the contact has no name.
4. **History:** decided (Filip, 2026-11-18): send it once after a dry run. A read-only dry
   run on 2026-11-19 (8 people, 52 pairs) would create 1 contact and 2 cards and move 6 cards
   that all sit in Submission 1 today; none had the sync's fields filled.
4a. **What qualifies for SOTA (asked Irina, 2026-11-19):** on the Pareto frontier rule, 7 of 8
   people reach SOTA, mostly through the cheapest run or the only entry on a board; only one
   holds a top score against other submitters. Irina (2026-11-19): SOTA is not a stage but a
   flag, reached at least once, and only with a fusion, not a solo model; she is still
   working out which results deserve it. Bennett replaced the stage with the two fields the
   same day. Decided (Filip, 2026-11-20): rule B, a fusion that beats every solo model on its
   board (What the card shows). A fusion of one model repeated counts only if it beats that
   model run solo, so it needs no special case. (Superseded 2026-12-01: solo and fusion are
   counted from the url4, not read from `candidate_kind`.) The CSV sent to Irina is not kept
   in the repo (it lists emails).
5. **Integration source check:** confirm HubSpot's property history marks writes by this
   private app distinctly from UI edits, on the dummy record.

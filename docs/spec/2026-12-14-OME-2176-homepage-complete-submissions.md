# OME-2176 — Complete runs in Latest submissions

The user authorized implementing OME-2176 on 14 December 2026. A one-case run on
a ten-case benchmark currently occupies a Latest submissions slot despite being
excluded from that benchmark's ranking. This is explicitly encoded in the old
homepage test and is the behavior this bug fix changes.

## Behavior

Before selecting the four newest readable fusions, omit a run whose total_questions
is below its applicable known case_count. Use the registered benchmark's count for
the current revision (or an unversioned benchmark, matching ranking). For another
revision, use its BenchmarkRevision case count. With no known size, preserve the
existing permissive behavior; do not infer a missing historical size from today's
exam. No new verification claim is made.

An evaluation that attempted all cases can have failed grades, incomplete response
capture or incomplete pricing. Those statuses do not prove the run was unfinished
and do not exclude it. The reported run has no identifier in the ticket, so the
reproduction uses controlled fixtures rather than claiming to identify that run.

Preserve historical and superseded complete submissions, exact-row current rank,
historical New best, public totals, and the final privacy check. Scope is the Latest
submissions list, not changing the totals' existing definition or score storage.

## Constraints

- No schema, migration, dependency, response-field or front-end layout change.
- Add one bounded column to the existing activity read via a revision join; no
  per-board queries and no metadata reads for known-incomplete rows.
- Do not change ranking eligibility or make capture/cost status a proxy for it.
- A page with only known-incomplete fusions uses the existing empty activity state.
- Server-embedded homepage data and GET /v1/homepage must agree.

## Verification

Regression cases cover count boundaries, more than 64 skipped rows, four-result
refill, historical/current/unknown sizes, failed grading, null/partial/unavailable
costs and capture, privacy, totals, constant query count and bootstrap parity.
Use desktop/mobile, light/dark preview of mixed fixtures before PR publication.

# OME-2071 — Homepage activity

## Approved behaviour

Owner confirmed on 3 December: visible search joined to Has scores; existing public
handles; distinct credited authors across public submissions; retain card descriptions.
Add four site totals and the four newest readable fusion submissions under the hero.
Keep catalogue paging, session filter preference, fusion-first ordering and descriptions.

## Read contract

Add GET /v1/homepage with benchmarks (existing summaries), a separate best_holders map,
totals and latest_submissions. The existing summary and SDK endpoints remain unchanged.
No cache, schema change, new dependency or per-benchmark request fan-out.

Read compact projections in one existing read_snapshot transaction. Recheck public
visibility outside that snapshot, last, before constructing all public output. Remove
private board contributions from totals, rows and holders too. Never return raw metadata,
recipes, author lists or email domains. Use SubmittedBy for public serialization.

Totals: stored public community submissions, distinct credited identities (existing
legacy submitter fallback), scored benchmarks under the summary's existing eligibility,
and latest public submission timestamp. Imported external results are not submissions.
Deduplicate author identities using the existing canonical identity function before masking.

Latest: chronological submission events, classified by the existing candidate_kind
function, not provider count. Keep only readable finite scores. Four rows, deterministic
id tie-break. Score is rendered to four decimals; UTC time has a full timestamp tooltip.
Reproduction cost follows the same decoder and cost helper as the detailed board.

Rank refers to the exact submission on the linked current board: its first 50 community
candidates before decoding, then its first 50 displayed rows after merging eligible imports.
Superseded, archived, incomplete or out-of-window runs have null rank (shown as an em dash),
never another run's rank. Imported results can displace an otherwise eligible candidate
beyond the displayed window. Unreadable candidates do not refill the initial window.
Retained non-finite numeric community rows count using the board's existing displayed
null-as-zero ordering and stable ties; they remain excluded from readable recent activity.
Malformed score/provider fields remain omitted from homepage ranks.
New best means a complete, current-revision result strictly exceeded earlier readable
scores in its revision. Tied scores and simultaneous equal scores do not claim a new best;
when no previous result exists the first eligible score establishes the record. This
historical label may coexist with a lower current rank. No cross-revision score comparison.

Card holder follows the existing summary's selected top row, including a solo model when
it holds the best score. An unreadable selected candidate has no holder. Names use spec_id
as the existing portal does; no new naming field. The best_holders map is separate so the
existing benchmark-summary wire contract is unchanged.

## Failure and layout

The new activity block has loading, empty and error states. Catalogue failure remains
explicit. All text enters DOM through textContent. Tables scroll within their container
on phones. Existing SFDS tokens and marketing register, both themes. Visible search
replaces the old disclosure intentionally, with an approved test-contract update.

Benchmark links open the current board. Submission revisions may be unregistered, so
passing them as a revision selector could turn an otherwise valid link into a 404.

## Integration dependency and review corrections

Stack this change on OME-2074 / PR #2235 (readable initial HTML). The homepage route
reads the same `/v1/homepage` response once, uses its benchmark summaries for initial
cards and no-script discovery, and embeds it for catalogue and activity enhancement.
No second browser read is needed; the standalone summary endpoint stays unchanged.

Current rank includes eligible displayed external results under the existing comparison
policy and current board scope. Community rows precede imported ties. Read imported
scores in one bulk query for the at-most-four recent boards; retain the final public
visibility check. Historical “New best” and submission/author totals remain based on
community submissions. No new import eligibility or public API fields are introduced.

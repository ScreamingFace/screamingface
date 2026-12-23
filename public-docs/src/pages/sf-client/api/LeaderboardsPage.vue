<script setup lang="ts">
import { RouterLink } from 'vue-router'
import DocLayout from '@/components/layout/DocLayout.vue'
import NbCell from '@/components/nb/NbCell.vue'
import NbTextOut from '@/components/nb/NbTextOut.vue'
import Note from '@/components/ui/Note.vue'
import {
  sfClientReferenceNavigation as navigation,
  sfClientVersion as version,
} from '@/navigation/sf-client'

const listRun = `import screamingface as sf

client = sf.Client()
[(b.id, b.display_name) for b in client.leaderboards.list()][:3]`
const listRunOut = `[('air_bench', 'AIR-Bench 2024'), ('arc_agi_2', 'ARC-AGI-2'), ('bbh', 'BIG-Bench Hard (BBH)')]`

const submit = `# Without limit=, this is a paid run over every case of the benchmark.
report = client.evaluate(recipe, benchmark="ifeval")
score = client.leaderboards.submit(
    report.candidates.only,
    authors=["alice@example.com", "bob@example.org"],
    authors_metadata={"alice@example.com": {"full_name": "Alice Smith"}},
    paper_metadata={"title": "Our ensemble", "url": "https://arxiv.org/abs/2601.00001"},
)`

const reproduce = `replay = client.evaluate(score_id=score.id)
result = replay.candidates.only
if result.reproduction is not None:
    print(result.reproduction.outcome, result.reproduction.reason, result.reproduction.recorded)`
</script>

<template>
  <DocLayout
    title="Leaderboards"
    description="The public board: what it holds, and what a submission records."
    :navigation="navigation"
    :version="version"
  >
    <p>
      A leaderboard is the public ranking for one benchmark. This page covers
      <code>Leaderboard</code> itself, alongside <code>LeaderboardInfo</code> for a board's
      identity, <code>LeaderboardEntry</code> for a ranked row, <code>LeaderboardBaseline</code> for
      a published number to measure against, and <code>LeaderboardScore</code> for the full record a
      submission creates. <code>ScoreMetadataEvent</code> is one row of a score's edit log, and
      <code>Reproduction</code> is the verdict attached to a replayed <code>CandidateResult</code>.
    </p>

    <Note>
      Leaderboard values come from a separate service set by <code>scoreboard_url</code> on a
      <RouterLink to="/sf-client/api/clients">Client</RouterLink>. The SDK creates
      <code>Reproduction</code> by comparing a replayed result with the published score. A local
      Scoreboard accepts <code>submit()</code> and <code>get_score()</code>; <code>edit()</code> and
      <code>metadata_events()</code> need the identity of a signed-in submitter and raise
      <code>LeaderboardError</code> (HTTP 401) without it.
    </Note>

    <div class="not-prose">
      <NbCell :count="1" :code="listRun"><NbTextOut :text="listRunOut" /></NbCell>
    </div>

    <h2>Leaderboard</h2>

    <p>
      One board, returned by <code>client.leaderboards.get(benchmark_id, top=50)</code>. It holds
      the ranking and the published numbers side by side, so a submitted result can be read against
      what the literature reports.
    </p>

    <table>
      <thead>
        <tr>
          <th>Name</th>
          <th>Type</th>
          <th>Meaning</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td><code>benchmark</code></td>
          <td><code>LeaderboardInfo</code></td>
          <td>Which board this is.</td>
        </tr>
        <tr>
          <td><code>entries</code></td>
          <td><code>tuple[LeaderboardEntry, ...]</code></td>
          <td>The ranking, capped by the <code>top</code> argument.</td>
        </tr>
        <tr>
          <td><code>baselines</code></td>
          <td><code>tuple[LeaderboardBaseline, ...]</code></td>
          <td>Published results imported for comparison, not submitted through the Client.</td>
        </tr>
      </tbody>
    </table>

    <h2>LeaderboardInfo</h2>

    <p>A board's identity, and what <code>list()</code> returns.</p>

    <table>
      <thead>
        <tr>
          <th>Name</th>
          <th>Type</th>
          <th>Meaning</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td><code>id</code></td>
          <td><code>str</code></td>
          <td>The benchmark id this board ranks, including its variant.</td>
        </tr>
        <tr>
          <td><code>display_name</code></td>
          <td><code>str</code></td>
          <td>The board's name.</td>
        </tr>
        <tr>
          <td><code>description</code></td>
          <td><code>str&nbsp;|&nbsp;None</code></td>
          <td>What it measures.</td>
        </tr>
        <tr>
          <td><code>dataset_url</code></td>
          <td><code>str&nbsp;|&nbsp;None</code></td>
          <td>Where the underlying dataset lives.</td>
        </tr>
        <tr>
          <td><code>created_at</code></td>
          <td><code>datetime</code></td>
          <td>When the board was created.</td>
        </tr>
      </tbody>
    </table>

    <h2>LeaderboardEntry</h2>

    <p>
      One ranked row. Every entry carries the url4 that produced it, so any position on the board
      can be re-executed rather than taken on trust.
    </p>

    <table>
      <thead>
        <tr>
          <th>Name</th>
          <th>Type</th>
          <th>Meaning</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td><code>rank</code></td>
          <td><code>int</code></td>
          <td>Position on the board.</td>
        </tr>
        <tr>
          <td><code>spec_id</code></td>
          <td><code>str</code></td>
          <td>Identifies the candidate that produced the result.</td>
        </tr>
        <tr>
          <td><code>score</code></td>
          <td><code>float</code></td>
          <td>
            The benchmark-native score it is ranked by: exactly what the benchmark's grading
            produced, fractional or negative included.
          </td>
        </tr>
        <tr>
          <td><code>total_questions</code></td>
          <td><code>int</code></td>
          <td>How many cases the result covered.</td>
        </tr>
        <tr>
          <td><code>ran_with_providers</code></td>
          <td><code>tuple[str, ...]</code></td>
          <td>Which providers served the run.</td>
        </tr>
        <tr>
          <td><code>url4</code></td>
          <td><code>Url4</code></td>
          <td>
            The expression that produced it. Pass it to
            <RouterLink to="/sf-client/api/clients">evaluate()</RouterLink> for a fresh run that may
            incur provider costs. To replay the captured answers, use
            <code>evaluate(pinned_cache=...)</code> or <code>evaluate(score_id=...)</code>.
          </td>
        </tr>
        <tr>
          <td><code>submitted_at</code> · <code>submitted_by</code></td>
          <td><code>datetime</code> / <code>str&nbsp;|&nbsp;None</code></td>
          <td>When it was published, and by whom where that is recorded.</td>
        </tr>
        <tr>
          <td><code>authors</code></td>
          <td><code>tuple[str, ...]&nbsp;|&nbsp;None</code></td>
          <td>
            The ordered public credit line. Email domains are normally omitted; full addresses
            distinguish authors whose local parts collide.
          </td>
        </tr>
        <tr>
          <td><code>run_cost_usd</code></td>
          <td><code>Decimal&nbsp;|&nbsp;None</code></td>
          <td>
            What reproducing the run costs, in US dollars, as the Scoreboard serves it. A complete
            cost includes the cache savings; <code>None</code> when the run reported no cost.
          </td>
        </tr>
        <tr>
          <td><code>verified_by_screamingface</code></td>
          <td><code>bool</code></td>
          <td>Whether ScreamingFace re-ran the entry and confirmed the score.</td>
        </tr>
      </tbody>
    </table>

    <h2>LeaderboardBaseline</h2>

    <p>
      A published result imported for comparison. Baselines are not submissions and carry no url4,
      because nobody ran them through this Client.
    </p>

    <table>
      <thead>
        <tr>
          <th>Name</th>
          <th>Type</th>
          <th>Meaning</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td><code>model_name</code></td>
          <td><code>str</code></td>
          <td>What the published number is for.</td>
        </tr>
        <tr>
          <td><code>score</code></td>
          <td><code>float</code></td>
          <td>The reported score.</td>
        </tr>
        <tr>
          <td><code>source</code> · <code>source_url</code></td>
          <td><code>str</code> / <code>str&nbsp;|&nbsp;None</code></td>
          <td>Where the number was published.</td>
        </tr>
        <tr>
          <td><code>benchmark_id</code></td>
          <td><code>str</code></td>
          <td>Which board it belongs to.</td>
        </tr>
        <tr>
          <td><code>id</code> · <code>imported_at</code> · <code>metadata</code></td>
          <td><code>UUID</code> / <code>datetime</code> / <code>Mapping&nbsp;|&nbsp;None</code></td>
          <td>Identity, when it was imported, and anything else recorded with it.</td>
        </tr>
      </tbody>
    </table>

    <h2>LeaderboardScore</h2>

    <p>
      The stored record a submission creates, returned by both <code>submit()</code> and
      <code>get_score(score_id)</code>. It keeps more than the board shows: where an entry has a
      rank and a score, a score has the full provenance of the run behind it.
    </p>

    <div class="not-prose">
      <NbCell :count="2" :code="submit" />
    </div>

    <p>
      <code
        >submit(candidate_result, *, authors=None, paper_url=None, authors_metadata=None,
        paper_metadata=None)</code
      >
      uses the leaderboard's default credit line when you omit <code>authors</code>. If you supply
      <code>authors</code> to <code>submit()</code> or <code>edit()</code>, the list must contain
      at least one entry and at most ten distinct full email addresses, ignoring case. The Client
      sends exactly the entries you supply, preserving spelling, order, and duplicates. The entire
      list, including duplicates, must fit in 4096 bytes of compact UTF-8 JSON.
      <code>paper_url</code> is an
      <code>http</code> or <code>https</code> link of at most 2048 characters, with a host, no
      whitespace or control characters, and no user info.
    </p>

    <p>
      <code
        >edit(score_id, *, authors=..., paper_url=..., authors_metadata=...,
        paper_metadata=...)</code
      >
      changes those fields of a score you submitted and returns the updated
      <code>LeaderboardScore</code>. An argument you leave out stays as it is, and you must pass at
      least one. <code>paper_url=None</code> removes the link. <code>authors</code> cannot be
      cleared: <code>authors=None</code> raises <code>ValueError</code>.
      <code>metadata_events(score_id)</code>
      returns the score's edit log, newest first, as a tuple of
      <code>ScoreMetadataEvent</code> values. Only the submitter can call either one. The
      <RouterLink to="/sf-client/guides/leaderboards">Leaderboards guide</RouterLink> shows them in
      use.
    </p>

    <table>
      <thead>
        <tr>
          <th>Name</th>
          <th>Type</th>
          <th>Meaning</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td><code>id</code> · <code>version</code></td>
          <td><code>UUID</code> / <code>int</code></td>
          <td>Identifies the stored score, and which revision of it this is.</td>
        </tr>
        <tr>
          <td><code>benchmark_id</code> · <code>spec_id</code></td>
          <td><code>str</code></td>
          <td>What was evaluated, and against which board.</td>
        </tr>
        <tr>
          <td><code>score</code></td>
          <td><code>float</code></td>
          <td>The benchmark-native score, exactly as submitted.</td>
        </tr>
        <tr>
          <td><code>total_questions</code> · <code>correct_questions</code></td>
          <td><code>int</code> / <code>int&nbsp;|&nbsp;None</code></td>
          <td>
            How many cases ran, and, only for binary-graded benchmarks, how many were correct.
          </td>
        </tr>
        <tr>
          <td><code>url4</code></td>
          <td><code>Url4</code></td>
          <td>The expression that produced the score.</td>
        </tr>
        <tr>
          <td><code>ran_with_providers</code></td>
          <td><code>tuple[str, ...]</code></td>
          <td>Which providers served the run.</td>
        </tr>
        <tr>
          <td><code>ran_at_local</code></td>
          <td><code>datetime&nbsp;|&nbsp;None</code></td>
          <td>When it ran on the submitter's machine.</td>
        </tr>
        <tr>
          <td>
            <code>client_name</code> · <code>client_version</code> · <code>client_platform</code>
          </td>
          <td><code>str&nbsp;|&nbsp;None</code></td>
          <td>What submitted it, which matters when results disagree.</td>
        </tr>
        <tr>
          <td><code>submitted_at</code> · <code>submitted_by</code></td>
          <td><code>datetime</code> / <code>str&nbsp;|&nbsp;None</code></td>
          <td>When it was published, and by whom.</td>
        </tr>
        <tr>
          <td><code>authors</code></td>
          <td><code>tuple[str, ...]&nbsp;|&nbsp;None</code></td>
          <td>
            The ordered public credit line, using local parts unless full addresses are needed to
            distinguish authors. This is separate from <code>submitted_by</code>, which records who
            sent the result.
          </td>
        </tr>
        <tr>
          <td><code>verified_by_screamingface</code></td>
          <td><code>bool</code></td>
          <td>Whether ScreamingFace re-ran it and confirmed the score.</td>
        </tr>
        <tr>
          <td><code>metadata</code></td>
          <td><code>Mapping&nbsp;|&nbsp;None</code></td>
          <td>Anything else recorded with the submission.</td>
        </tr>
        <tr>
          <td><code>paper_url</code></td>
          <td><code>str&nbsp;|&nbsp;None</code></td>
          <td>The link to the paper that reports the result, when one was set.</td>
        </tr>
        <tr>
          <td><code>authors_metadata</code></td>
          <td><code>Mapping[str, Mapping[str, object]]&nbsp;|&nbsp;None</code></td>
          <td>
            Immutable metadata for each author, keyed by their public author identifier. Usually the
            email's local part; full addresses disambiguate matching local parts. Submit and edit
            use full email addresses instead.
          </td>
        </tr>
        <tr>
          <td><code>paper_metadata</code></td>
          <td><code>Mapping[str, object]&nbsp;|&nbsp;None</code></td>
          <td>
            Immutable paper metadata, with <code>url</code> filled from <code>paper_url</code>.
            <code>None</code> when no object is stored; <code>{}</code> is an empty object.
          </td>
        </tr>
        <tr>
          <td><code>metadata_updated_at</code></td>
          <td><code>datetime&nbsp;|&nbsp;None</code></td>
          <td>
            When the authors, paper link or metadata last changed. <code>None</code> if never. The
            portal shows it as "Metadata edited &lt;date&gt;" next to the paper link.
          </td>
        </tr>
        <tr>
          <td><code>scoreboard_url</code></td>
          <td><code>str&nbsp;|&nbsp;None</code></td>
          <td>The Scoreboard that stored the score.</td>
        </tr>
        <tr>
          <td><code>ranking_notice</code></td>
          <td><code>LeaderboardRankingNotice&nbsp;|&nbsp;None</code></td>
          <td>Why the score does not enter the ranking. <code>None</code> when it does.</td>
        </tr>
        <tr>
          <td><code>reproduction_count</code> · <code>last_reproduced_at</code></td>
          <td><code>int</code> / <code>datetime&nbsp;|&nbsp;None</code></td>
          <td>
            How many exact reproductions the board stored for the score, and when the latest one
            ran. <code>last_reproduced_at</code> is <code>None</code> when the count is 0.
          </td>
        </tr>
        <tr>
          <td><code>pinned_cache</code></td>
          <td><code>str&nbsp;|&nbsp;None</code></td>
          <td>
            The id of the pinned cache that the run made. <code>None</code> when the run was not
            captured.
          </td>
        </tr>
        <tr>
          <td><code>capture_status</code></td>
          <td><code>"complete"&nbsp;|&nbsp;"partial"&nbsp;|&nbsp;None</code></td>
          <td>
            Whether the pinned cache holds the whole run. <code>"partial"</code> scores cannot be
            replayed. A local capture is always <code>"partial"</code>. <code>None</code> means
            unknown.
          </td>
        </tr>
        <tr>
          <td><code>case_digest</code></td>
          <td><code>str&nbsp;|&nbsp;None</code></td>
          <td>
            A digest of the graded cases of the run: 64 lowercase hex characters. It is set only
            with a <code>capture_status</code>. <code>LeaderboardEntry</code> rows do not carry it.
          </td>
        </tr>
        <tr>
          <td><code>answer_seed</code> · <code>benchmark_revision</code></td>
          <td><code>int&nbsp;|&nbsp;None</code> / <code>str&nbsp;|&nbsp;None</code></td>
          <td>The answer seed of the run and the revision of the benchmark it ran on.</td>
        </tr>
      </tbody>
    </table>

    <p>Boards that predate a field leave it absent, and it reads as <code>None</code>.</p>

    <h2>LeaderboardRankingNotice</h2>

    <p>
      <code>LeaderboardScore.ranking_notice</code> explains why a successfully published score will
      not enter the current ranking, and is <code>None</code> when it will. A
      <code>LeaderboardRankingNotice</code> has a <code>code</code>, always
      <code>"benchmark_revision_mismatch"</code>, the <code>submitted_benchmark_revision</code> and
      the <code>registered_benchmark_revision</code>
      of the board.
    </p>

    <h2>ScoreMetadataEvent</h2>

    <p>
      One row of a score's edit log, returned by <code>metadata_events(score_id)</code>. Each change
      to the authors, paper link or metadata writes one row. The log can hold author emails that
      were removed on purpose, so it is not public: only the submitter and the board's operators can
      read it.
    </p>

    <table>
      <thead>
        <tr>
          <th>Name</th>
          <th>Type</th>
          <th>Meaning</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td><code>id</code></td>
          <td><code>UUID</code></td>
          <td>Identifies the log row.</td>
        </tr>
        <tr>
          <td><code>edited_by</code> · <code>edited_at</code></td>
          <td><code>str</code> / <code>datetime</code></td>
          <td>Who made the change, and when.</td>
        </tr>
        <tr>
          <td><code>source</code></td>
          <td><code>"patch"&nbsp;|&nbsp;"resubmit"</code></td>
          <td>
            <code>"patch"</code> for an <code>edit()</code> call, <code>"resubmit"</code> for a
            resubmission that changed the fields.
          </td>
        </tr>
        <tr>
          <td><code>old_authors</code> · <code>new_authors</code></td>
          <td><code>tuple[str, ...]&nbsp;|&nbsp;None</code></td>
          <td>The credit line before and after.</td>
        </tr>
        <tr>
          <td><code>old_paper_url</code> · <code>new_paper_url</code></td>
          <td><code>str&nbsp;|&nbsp;None</code></td>
          <td>The paper link before and after. <code>None</code> means no link.</td>
        </tr>
      </tbody>
    </table>

    <h2>Reproduction</h2>

    <p>
      The verdict on <code>report.candidates.only.reproduction</code> after
      <code>client.evaluate(pinned_cache=…)</code> or <code>client.evaluate(score_id=…)</code>. The
      same calls work with <code>AsyncClient</code> (awaited) and module-level
      <code>sf.evaluate</code>. A partial replay or a capture without a public score has
      <code>reproduction=None</code>. A partial or unknown published capture, or an Engine that does
      not acknowledge replay, raises <code>ReproductionError</code>; its
      <code>.reproduction</code> carries the verdict. The
      <RouterLink to="/learn/caching">caching page</RouterLink> explains how a pinned cache is made
      and replayed.
    </p>

    <div class="not-prose">
      <NbCell :count="3" :code="reproduce" />
    </div>

    <table>
      <thead>
        <tr>
          <th>Name</th>
          <th>Type</th>
          <th>Meaning</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td><code>outcome</code></td>
          <td>
            <code>sf.ReproductionOutcome</code>, one of <code>"exact"</code>,
            <code>"failed"</code> or <code>"not_reproducible"</code>
          </td>
          <td>
            <code>"exact"</code>: the replay gave the stored score and case count on the same
            benchmark revision, and the same case digest when the score has one.
            <code>"failed"</code>: it ran, or tried to, and did not match.
            <code>"not_reproducible"</code>: the score has no complete pinned cache, so no run
            started; this outcome is carried by <code>ReproductionError</code>.
          </td>
        </tr>
        <tr>
          <td><code>reason</code></td>
          <td><code>str&nbsp;|&nbsp;None</code></td>
          <td>
            Why the outcome is not exact. <code>None</code> when it is exact. See the table below.
          </td>
        </tr>
        <tr>
          <td><code>missed_cases</code></td>
          <td><code>tuple[int&nbsp;|&nbsp;str, ...]</code></td>
          <td>
            The ids of cases the pinned cache could not answer. Filled only when
            <code>reason</code> is <code>"frozen_copy_miss"</code>.
          </td>
        </tr>
        <tr>
          <td><code>recorded</code></td>
          <td><code>bool</code></td>
          <td>Whether the board stored this exact reproduction.</td>
        </tr>
        <tr>
          <td><code>record_error</code></td>
          <td><code>str&nbsp;|&nbsp;None</code></td>
          <td>
            Why an exact replay could not be recorded. The outcome stays <code>"exact"</code>.
          </td>
        </tr>
      </tbody>
    </table>

    <p>
      The Client checks a replay in this order and reports the first problem. A score that is not
      reproducible starts no run, so its reason comes before any replay. A missing or unavailable
      copy is checked before a failed run, because a run that missed the copy has nothing to
      compare.
    </p>

    <table>
      <thead>
        <tr>
          <th><code>outcome</code></th>
          <th><code>reason</code></th>
          <th>Meaning</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td><code>not_reproducible</code></td>
          <td><code>partial</code></td>
          <td>
            The score is <code>capture_status="partial"</code>. A local capture also gets this
            reason: the board does not store the partial reasons, so the reason is never
            <code>local</code>. No run starts.
          </td>
        </tr>
        <tr>
          <td><code>not_reproducible</code></td>
          <td><code>unknown</code></td>
          <td>
            The score has no <code>capture_status</code>, no <code>pinned_cache</code> or no
            benchmark revision. No run starts.
          </td>
        </tr>
        <tr>
          <td><code>failed</code></td>
          <td><code>replay_unsupported</code></td>
          <td>
            The Engine did not confirm replay mode. When the Engine did not echo the replay at the
            start, the Client stopped the run. If the stop failed, an
            <code>EvaluationWarning</code> says the run may still be running and spending. An Engine
            can also confirm the start and then finish a run whose summary does not name the copy.
            That run is already over and may have called providers. The Client does not report it as
            a replay.
          </td>
        </tr>
        <tr>
          <td><code>failed</code></td>
          <td><code>frozen_copy_miss</code></td>
          <td>
            The copy had no answer for some calls. <code>missed_cases</code> lists their cases. The
            replay bought nothing.
          </td>
        </tr>
        <tr>
          <td><code>failed</code></td>
          <td><code>frozen_copy_unavailable</code></td>
          <td>
            The copy is unknown or not sealed, or the gateway has no pinned caches (an older
            gateway), or the gateway did not serve a model call or a web-tool lookup of the replay.
            The cases fail, and the run finishes.
          </td>
        </tr>
        <tr>
          <td><code>failed</code></td>
          <td><code>run_failed</code></td>
          <td>The replayed run itself failed, and the cause is not a missing copy.</td>
        </tr>
        <tr>
          <td><code>failed</code></td>
          <td><code>benchmark_revision_changed</code></td>
          <td>
            The benchmark is now a different revision, so the numbers cannot be compared. A changed
            benchmark can also show as <code>frozen_copy_miss</code>, which is checked first.
          </td>
        </tr>
        <tr>
          <td><code>failed</code></td>
          <td><code>score_differs</code></td>
          <td>The score or the case count is not the stored one. The comparison is exact.</td>
        </tr>
        <tr>
          <td><code>failed</code></td>
          <td><code>cases_differ</code></td>
          <td>
            The score and the case count match, the score has a <code>case_digest</code>, and the
            replay's digest is not the stored one.
          </td>
        </tr>
      </tbody>
    </table>

    <p>
      Only an <code>"exact"</code> full replay is recorded, and only when
      <code>record_reproduction=True</code> (the default). A failed record never changes the
      outcome.
    </p>

    <p>
      Pass <code>score_id</code> as a <code>UUID</code> or string, not a
      <code>LeaderboardScore</code>. Bad argument types raise <code>TypeError</code>; conflicting
      ids, recipes or seeds raise <code>ValueError</code>. The Client reads the published score
      first, and that read raises
      <RouterLink to="/sf-client/api/errors"><code>LeaderboardError</code></RouterLink> if it fails.
      <code>replay_unsupported</code> becomes <code>ReproductionError</code>; other
      <code>ExecutionError</code> instances propagate. When the Client cannot stop a run that the
      Engine did not confirm as a replay, it emits an <code>EvaluationWarning</code>. The
      <RouterLink to="/learn/caching">caching page</RouterLink> explains what makes a score
      <code>"partial"</code>.
    </p>

    <p>
      A leaderboard call that cannot be completed safely raises
      <RouterLink to="/sf-client/api/errors">LeaderboardError</RouterLink>.
    </p>
  </DocLayout>
</template>

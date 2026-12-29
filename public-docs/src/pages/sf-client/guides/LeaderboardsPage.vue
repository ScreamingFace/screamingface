<script setup lang="ts">
import { RouterLink } from 'vue-router'
import DocLayout from '@/components/layout/DocLayout.vue'
import NbCell from '@/components/nb/NbCell.vue'
import NbTextOut from '@/components/nb/NbTextOut.vue'
import {
  sfClientNavigation as navigation,
  sfClientVersion as version,
} from '@/navigation/sf-client'

const listing = `import screamingface as sf

sf.configure(
    engine_url="https://fusion.screamingface.ai",
    scoreboard_url="https://leaderboard.screamingface.ai",
)
boards = sf.leaderboards.list()
len(boards), [b.id for b in boards][:6]`
const listingOut = `(91, ['air_bench', 'arc_agi_2', 'bbh', 'contracteval', 'draco', 'draco-3pass'])`

const getOne = `board = sf.leaderboards.get("draco-3pass", top=5)
board`
const getOneOut = `Leaderboard('draco-3pass', entries=5, baselines=0)`

const rows = `[(e.rank, e.score, e.verified_by_screamingface) for e in board.entries]`
const rowsOut = `[(1, 0.6869, True), (2, 0.6526, True), (3, 0.642, True), (4, 0.6192, True), (5, 0.6092, True)]`

const configure = `sf.configure(
    engine_url="http://127.0.0.1:9108",
    scoreboard_url="http://127.0.0.1:9106",
)`

const publish = `# Use the hosted stack, and capture the run so others can replay it.
sf.configure(
    engine_url="https://fusion.screamingface.ai",
    scoreboard_url="https://leaderboard.screamingface.ai",
)
# candidate is the Model, Fusion or Pipeline you want to evaluate.
# Without limit=, this is a paid run over every case of the benchmark.
report = sf.evaluate(candidate, benchmark="ifeval", capture=True)

# publish one candidate
score = sf.leaderboards.submit(
    report.candidates.only,
    authors=["alice@example.com", "bob@example.org"],
    authors_metadata={
        "alice@example.com": {"full_name": "Alice Smith", "institution": "University A"},
    },
    paper_metadata={
        "title": "Our ensemble",
        "url": "https://arxiv.org/abs/2601.00001",
        "citation": "Alice Smith and Bob Jones. Our ensemble.",
    },
)

# or publish every candidate in the report
[sf.leaderboards.submit(c) for c in report.candidates]`

const localPublish = `sf.configure(
    engine_url="http://127.0.0.1:9108",
    scoreboard_url="http://127.0.0.1:9106",
)
model = sf.Model("openrouter/deepseek/deepseek-v4-flash")
report = sf.evaluate(model, benchmark="medxpert", limit=2, capture=True)

result = report.candidates.only
score = sf.leaderboards.submit(result, authors=["alice@example.com"])
result.capture_status, score.verified_by_screamingface`
const localPublishOut = `('partial', True)`

const fetchScore = `score = sf.leaderboards.get_score(score.id)
score.score, score.authors, score.verified_by_screamingface`
const fetchScoreOut = `(0.0, ('alice',), True)`

const editScore = `score = sf.leaderboards.edit(
    score.id,
    authors=["alice@example.com", "carol@example.org"],
    authors_metadata={
        "alice@example.com": {"full_name": "Alice Smith", "institution": "University A"},
        "carol@example.org": {"full_name": "Carol Jones"},
    },
    paper_metadata={"title": "Our ensemble", "url": "https://arxiv.org/abs/2601.00001"},
)
score.paper_url, score.metadata_updated_at

# remove the paper link; leave authors as they are
sf.leaderboards.edit(score.id, paper_url=None)

# clear the author metadata; leave the credit line unchanged
sf.leaderboards.edit(score.id, authors_metadata=None)`

const editLog = `for event in sf.leaderboards.metadata_events(score.id):
    print(event.edited_at, event.source, event.old_paper_url, "->", event.new_paper_url)`

const remix = `plan = score.url4.to_python()   # Model / Fanout / Synthesize / Pipeline, free
sf.evaluate(score.url4)        # a new paid run; omit benchmark= and limit=`

const reproduce = `import screamingface as sf

# Select the hosted services for a public production leaderboard submission.
sf.configure(
    engine_url="https://fusion.screamingface.ai",
    scoreboard_url="https://leaderboard.screamingface.ai",
)

# Use the pinned cache id from a complete, public leaderboard submission.
replay = sf.evaluate(pinned_cache="<pinned-cache-id>")
result = replay.candidates.only
if result.reproduction is not None:
    print(result.reproduction.outcome, result.reproduction.reason)

# replay without recording it on the board
sf.evaluate(pinned_cache="<pinned-cache-id>", record_reproduction=False)`

const localReplay = `sf.evaluate(score_id=score.id)`
const localReplayOut = `ReproductionError: Score <score-id> cannot be replayed: its capture is partial`

const privateReplay = `# A private score is readable only by its submitter; log in when prompted.
replay = sf.evaluate(score_id="<score-id>")`

const partialReplay = `# Inspect the first case of a published run that has more than one case.
partial = sf.evaluate(pinned_cache="<pinned-cache-id>", limit=1)
partial.candidates.only.reproduction  # None: no verdict, never recorded`

const unsubmittedReplay = `# captured is the CandidateResult from your original, unsubmitted run.
# Use the same engine/gateway that holds its pinned cache.
replay = sf.evaluate(
    pinned_cache=captured.pinned_cache,
    url4=captured.url4,
    answer_seed=captured.answer_seed,
)
replay.candidates.only.reproduction  # None: no published score to compare`
</script>

<template>
  <DocLayout
    title="Leaderboards"
    description="Browse ranked results, publish a CandidateResult, and pull the url4 back out."
    :navigation="navigation"
    :version="version"
  >
    <p>
      A leaderboard is one benchmark's public ranking on the ScreamingFace Leaderboard. The Client
      reads and writes it through <code>sf.leaderboards</code>. Discovery and reads are free: they hit
      the leaderboard, not a model, and they do not need a provider connection.
    </p>

    <p>
      Each ranked row keeps the exact
      <RouterLink to="/sf-client/guides/reproduce-and-share"><code>url4</code></RouterLink>
      that produced the score, so anyone can fork or re-run the recipe. The leaderboard also stores
      <code>verified_by_screamingface</code>, a property of the engine that ran the submission. It is
      separate from who submitted the row. A run on the hosted engine is verified. A submission from
      a run on any other engine stays unverified on the public leaderboard until the hosted engine
      also runs it.
    </p>

    <p>
      The public portal is
      <a href="https://leaderboard.screamingface.ai" target="_blank" rel="noopener"
        >leaderboard.screamingface.ai</a
      >, which is also the Client's default leaderboard,
      <code>https://leaderboard.screamingface.ai</code>. <code>sf.leaderboards.submit()</code>
      publishes there, crediting the author emails you pass, unless you first point
      <code>scoreboard_url</code> at your own instance. Do that before your first submission when you
      run the local stack.
    </p>

    <h2>What you can do with it</h2>

    <ul>
      <li>List the benchmarks registered as leaderboards.</li>
      <li>Fetch one board's ranked entries and any imported single-model baselines.</li>
      <li>Publish an evaluated <code>CandidateResult</code> as a new score.</li>
      <li>Add author and paper metadata when you publish, and edit it later.</li>
      <li>Look up one published score by id and reuse its <code>url4</code>.</li>
      <li>
        Replay a published score from its pinned cache at no provider cost, and record that it still
        holds.
      </li>
    </ul>

    <h2>Main APIs</h2>

    <table>
      <thead>
        <tr>
          <th>API</th>
          <th>What it does</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td><code>sf.leaderboards.list()</code></td>
          <td>
            Lists every benchmark registered with the configured leaderboard as
            <code>LeaderboardInfo</code> values.
          </td>
        </tr>
        <tr>
          <td><code>sf.leaderboards.get(id, *, top=50)</code></td>
          <td>
            Fetches one <code>Leaderboard</code>: the board's identity, its best-per-spec ranked
            <code>entries</code>, and imported <code>baselines</code>. <code>top</code> caps how many
            entries come back (the service clamps values above 200).
          </td>
        </tr>
        <tr>
          <td>
            <code
              >sf.leaderboards.submit(candidate_result, *, authors=None, paper_url=None,
              authors_metadata=None, paper_metadata=None)</code
            >
          </td>
          <td>
            Publishes one evaluated <code>CandidateResult</code>. The Client derives the benchmark
            id, spec id, url4, the benchmark-native score, the providers, and the idempotency key from
            that result. If you supply an author list, the Client sends it in order, including
            duplicates. The board credits each distinct email address once, ignoring case, in the
            order it first appears. An optional
            <code>paper_url</code> links the paper, and the metadata objects add details about the
            authors and the paper. A result from a <code>cases=</code> run raises
            <code>ValueError</code>, because a leaderboard takes full runs only.
          </td>
        </tr>
        <tr>
          <td><code>sf.leaderboards.get_score(score_id)</code></td>
          <td>Loads one public <code>LeaderboardScore</code> by UUID (or its string form).</td>
        </tr>
        <tr>
          <td>
            <code
              >sf.leaderboards.edit(score_id, *, authors=..., paper_url=..., authors_metadata=...,
              paper_metadata=...)</code
            >
          </td>
          <td>
            Changes the authors, paper link, or metadata of a score you submitted, and returns the
            updated <code>LeaderboardScore</code>. Only the submitter can do this.
          </td>
        </tr>
        <tr>
          <td><code>sf.leaderboards.metadata_events(score_id)</code></td>
          <td>
            Reads the edit log of a score you submitted, newest first, as
            <code>ScoreMetadataEvent</code> values. Only the submitter can read it.
          </td>
        </tr>
        <tr>
          <td><code>sf.evaluate(pinned_cache=...) · sf.evaluate(score_id=...)</code></td>
          <td>
            Replays a published run and returns a <code>Report</code>. Its single
            <code>CandidateResult.reproduction</code> holds the verdict. Pass
            <code>record_reproduction=False</code> to skip recording an exact replay.
          </td>
        </tr>
        <tr>
          <td>
            <code>LeaderboardEntry</code> · <code>LeaderboardScore</code> ·
            <code>LeaderboardBaseline</code> · <code>ScoreMetadataEvent</code>
          </td>
          <td>
            The public value types: a ranked row, a persisted submission, an imported single-model
            line to beat, and one row of a score's edit log.
          </td>
        </tr>
      </tbody>
    </table>

    <p>
      Ranking is best-per-spec: for each <code>spec_id</code> the leaderboard keeps the highest
      score and breaks ties by newest <code>submitted_at</code>. The table is then ordered by score,
      highest first. Baselines are imported separately and sit beside community entries. They are not
      the same as a submitted score.
    </p>

    <h2>How to</h2>

    <h3>1 · See which boards exist</h3>

    <div class="not-prose">
      <NbCell :count="1" :code="listing"><NbTextOut :text="listingOut" /></NbCell>
    </div>

    <p>
      These ids are leaderboard registrations. They can overlap the engine's
      <RouterLink to="/sf-client/guides/benchmarks">benchmark</RouterLink> catalog, but they are not
      the same list. A board has to be registered before you can publish to it. This read goes against
      the public leaderboard, so the sample configures the hosted services first. A local leaderboard
      lists only the boards registered on it: <code>medxpert</code>.
    </p>

    <h3>2 · Read one board</h3>

    <div class="not-prose">
      <NbCell :count="2" :code="getOne"><NbTextOut :text="getOneOut" /></NbCell>
    </div>

    <div class="not-prose">
      <NbCell :count="3" :code="rows"><NbTextOut :text="rowsOut" /></NbCell>
    </div>

    <p>
      Each entry carries <code>score</code>, <code>total_questions</code>, the providers used, who
      submitted it when that is known, its separate <code>authors</code> credit line, the
      <code>verified_by_screamingface</code> flag, and the <code>url4</code> expression. Public author
      values normally omit email domains; full addresses are kept to distinguish authors whose local
      parts collide. Notebook displays render the board as an interactive widget, but the fields above
      are what each entry holds.
    </p>

    <p>
      On this board every row is verified. Treat <code>verified_by_screamingface=True</code> as the
      trust signal, not the presence of a row on its own.
    </p>

    <h3>3 · Point the Client at a leaderboard</h3>

    <p>
      With no configuration and no local stack running, leaderboard calls use the default hosted
      ScreamingFace Leaderboard. When <code>screamingface up</code> is running, the module-level
      functions connect to that stack. A non-default <code>engine_url</code> requires
      <code>scoreboard_url</code> in <code>sf.configure()</code>; without it the call raises
      <code>ValueError</code>. For local development, point both the engine and the leaderboard at the
      stack <code>screamingface up</code> starts:
    </p>

    <div class="not-prose">
      <NbCell :count="4" :code="configure" />
    </div>

    <p>
      Local writes are open. On the public leaderboard, <code>list</code> and <code>get</code> are
      public, while <code>get_score</code>, <code>submit</code>, <code>edit</code> and
      <code>metadata_events</code> need a Cloudflare Access login. The OpenMined team grants that
      access, so reach out to them.
    </p>

    <h3>4 · Publish a result</h3>

    <p>
      <code>submit</code> takes the evaluated <code>CandidateResult</code> directly, so you never
      re-enter the score. Pass <code>report.candidates.only</code> for a single candidate, or iterate
      over <code>report.candidates</code> to publish every candidate in the report.
    </p>

    <p>Two optional arguments add credit and context:</p>

    <ul>
      <li>
        Omit <code>authors</code> on submission to use the leaderboard's default credit line. When
        you supply a list to <code>submit</code> or <code>edit</code>, include at least one full
        email address. You can credit up to ten distinct addresses, counting addresses that differ
        only in case once. The Client sends exactly the addresses you list, with their original
        spelling, order, and duplicates. Every entry counts toward the 4096-byte limit for the list
        encoded as compact UTF-8 JSON. Authorship grants credit only. Ownership and access to a
        private submission are separate.
      </li>
      <li>
        <code>paper_url="https://…"</code>: the paper that reports the result. An <code>http</code> or
        <code>https</code> link of at most 2,048 characters, with a host and no whitespace, control
        characters, or user info. The Client checks the shape before any HTTP. The leaderboard does
        not verify that the link resolves or that the authors wrote the paper. If you have no paper
        yet, leave it out and add the link later with <code>edit</code>.
      </li>
    </ul>

    <h4>Author and paper metadata</h4>

    <p>Two more arguments attach structured detail:</p>

    <ul>
      <li>
        <code>authors_metadata</code>: maps each credited author's full email address to a flat
        object. Known keys: <code>full_name</code> and <code>institution</code>.
      </li>
      <li>
        <code>paper_metadata</code>: one flat object. Known keys: <code>title</code>,
        <code>url</code> and <code>citation</code>.
      </li>
    </ul>

    <p>
      Those five key names are reserved in either object. They require text and follow the limits
      below, even when used outside their usual author or paper context. Any other key is stored and
      returned but not shown by the portal, and its value may be text, a finite number, or a boolean.
      Nested objects, lists, and null values are not accepted.
    </p>

    <p>
      Each <code>authors_metadata</code> key must match a credited author, ignoring case, and removing
      an author removes their metadata. The portal reads an author's metadata by the published
      identifier: normally the email's local part, with the full address kept when two authors share a
      local part. Keep the original full addresses when sending edits, because public keys are not edit
      keys.
    </p>
    <table>
      <thead>
        <tr>
          <th>Field</th>
          <th>Limit</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td>Paper object or one author's object</td>
          <td>20 keys; key names are 1 to 64 characters</td>
        </tr>
        <tr>
          <td><code>authors_metadata</code></td>
          <td>At most 10 authors</td>
        </tr>
        <tr>
          <td><code>full_name</code>, <code>institution</code></td>
          <td>200 characters each</td>
        </tr>
        <tr>
          <td><code>title</code>, <code>citation</code></td>
          <td>300 and 2,000 characters</td>
        </tr>
        <tr>
          <td><code>url</code></td>
          <td>2,048 characters; the same rules as <code>paper_url</code></td>
        </tr>
        <tr>
          <td>Other text values</td>
          <td>500 characters each</td>
        </tr>
        <tr>
          <td>Each top-level metadata field</td>
          <td>64 KiB as stored JSON, including escaped text</td>
        </tr>
      </tbody>
    </table>
    <p>
      The SDK checks object shapes; the board checks bounds, author matching, and link rules. Keys and
      text must be valid Unicode with no NUL character. <code>paper_metadata.url</code> and
      <code>paper_url</code> are the same link, so if you supply both, they must agree.
    </p>

    <div class="not-prose">
      <NbCell :count="5" :code="publish" />
    </div>

    <p>
      Capture is off by default. With <code>capture=True</code> the Engine stores every model and
      web-tool result of the run in a pinned cache, so others can replay it. A run without a capture
      has no <code>pinned_cache</code>. Read <code>capture_status</code> on the result before you
      publish, since a partial or missing capture cannot be reproduced.
      <RouterLink to="/learn/caching">Reproducing a submission</RouterLink> explains why.
    </p>

    <h4>Publish from a local engine</h4>

    <p>
      A run on a local engine always has <code>capture_status == "partial"</code>, because its
      pinned cache never leaves the local gateway. A local leaderboard accepts the submission and
      marks it <code>verified_by_screamingface=True</code>, since the local engine ran it. A run with
      <code>limit=</code> is a partial submission: <code>submit</code> emits an
      <code>EvaluationWarning</code>, and the board does not rank it.
    </p>

    <div class="not-prose">
      <NbCell :count="6" :code="localPublish"><NbTextOut :text="localPublishOut" /></NbCell>
    </div>

    <p>
      The Client posts <code>score</code>, <code>total_questions</code>, the compiled
      <code>url4_expression</code>, the provider names, the required <code>run_cost_usd</code>, the
      optional authors, the optional paper link, and client metadata. When the run has them, it also
      posts the run's pinned cache id, its <code>capture_status</code>, and its answer seed. Those are
      what <code>sf.evaluate(score_id=...)</code> needs later. Direct submissions require a non-null
      run cost: a genuine fully cached run sends zero, while imported and historical rows may still
      display an unknown cost. The <code>Idempotency-Key</code> header is the candidate's
      <code>run_id</code>, so a retry of the same run reuses the original score instead of inserting a
      duplicate. A resubmission by the same submitter can correct its author list or its paper link.
      If another correction wins the same race, the Client reports a retryable conflict, so retry the
      submission.
    </p>

    <p>
      The score is benchmark-native: the Client submits <code>CandidateResult.score</code> exactly as
      the benchmark's own grading produced it (fractional for DRACO's weighted rubrics, negative for
      HealthBench worst-30). It never derives a replacement from case grades, normalizes, or bounds the
      score. The only universal requirements are that a score exists and is a finite number. Unscored
      or non-finite results are rejected before HTTP.
    </p>

    <h3>5 · Fetch a published score</h3>

    <p>
      Pass the id that <code>submit</code> returned, or any public score id. This sample is a real
      score read back from a local leaderboard:
    </p>

    <div class="not-prose">
      <NbCell :count="7" :code="fetchScore"><NbTextOut :text="fetchScoreOut" /></NbCell>
    </div>

    <p>
      <code>verified_by_screamingface</code> depends on the engine that ran the submission. This
      sample is read back from a local leaderboard, where the local engine verified it. On the public
      leaderboard, a submission from a run on another engine stays <code>False</code> until the hosted
      engine also runs it. Read that field before you trust a number you did not produce yourself.
    </p>

    <h3>6 · Edit what you submitted</h3>

    <p>
      You can change the authors, paper link, and metadata of a score after you publish it. Only the
      verified submitter can do this; another caller gets a
      <RouterLink to="/sf-client/api/errors"><code>LeaderboardError</code></RouterLink
      >. Each argument you leave out stays as it is, and you must pass at least one.
    </p>

    <div class="not-prose">
      <NbCell :count="8" :code="editScore" />
    </div>

    <p>
      A local leaderboard has no identity header, so <code>edit</code> and
      <code>metadata_events</code> fail there with HTTP 401 (<code>Missing X-User-Email</code>).
    </p>

    <p>
      A new <code>authors</code> list replaces the old one exactly, following the same rules as on
      <code>submit</code>. You cannot clear it. To go back to the default credit line, pass the
      submitter's own address. <code>paper_url=None</code> removes the paper link. An edit that changes
      nothing writes no log entry.
    </p>

    <p>
      For either metadata field, omission preserves it, <code>None</code> clears it, and an object
      replaces it in full. <code>{}</code> is an empty replacement. This includes the paper link:
      replacing <code>paper_metadata</code> without a <code>url</code> clears
      <code>paper_url</code>. Include the existing URL if you only want to change the title. A
      submit or resubmit omits metadata set to <code>None</code>; use <code>edit</code> to clear it.
    </p>

    <p>
      Every change goes into an edit log, and a resubmission that changes these fields writes to it
      too. The log holds the old and new values, so it can hold author emails that you removed on
      purpose. For that reason it is not public: only the submitter and the board's operators can read
      it. The newest entry comes first.
    </p>

    <div class="not-prose">
      <NbCell :count="9" :code="editLog" />
    </div>

    <h3>7 · Remix a score</h3>

    <p>
      To change the recipe, remix it. <code>url4.to_python()</code> is local and free. Passing the
      same <code>url4</code> to
      <RouterLink to="/sf-client/guides/running-an-evaluation"><code>sf.evaluate</code></RouterLink>
      is a new paid run. The expression is already linked to its benchmark, so do not pass
      <code>benchmark=</code> or <code>limit=</code> again. Model output can change between runs, but
      the recipe identity does not.
    </p>

    <h3>8 · Reproduce a published run</h3>

    <p>
      Replay requires an Engine and Gateway that support pinned caches and hold the original capture.
      The example selects the hosted production services explicitly; for another deployment, change
      both URLs to that deployment's services. A capture in one deployment is not automatically
      available in another. Replaying a published run needs the hosted engine and a Cloudflare Access
      account that the OpenMined team grants.
    </p>

    <p>
      Choose Reproduce under Copy on a captured public leaderboard row to copy a snippet that uses
      <code>sf.evaluate(pinned_cache="…")</code>. Replace the placeholder below with that row's pinned
      cache id. The Client reads the original recipe and answer seed from the board, then asks the
      Engine to use only the captured answers. A missing answer in the pinned cache fails its case.
    </p>

    <p>
      Captured answers protect the replay from changes in provider responses, including model
      retirement. Replay still needs the original benchmark revision and compatible execution behavior;
      a pinned cache does not guarantee replay across Engine upgrades. The Python attribute is
      <code>pinned_cache</code>, while saved report JSON and the leaderboard wire keep the key
      <code>frozen_copy_id</code>.
    </p>

    <div class="not-prose">
      <NbCell :count="10" :code="reproduce" />
    </div>

    <p>
      The return value is a <code>Report</code>. Read its single
      <code>CandidateResult.reproduction</code>, a <code>Reproduction</code> object or
      <code>None</code>. The string verdict is on <code>.outcome</code>:
    </p>

    <table>
      <thead>
        <tr>
          <th>Result</th>
          <th>Meaning</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td><code>reproduction.outcome == "exact"</code></td>
          <td>
            The score, case count, and benchmark revision match; the case digest matches too when the
            submission has one. This checks internal consistency, not independent verification of the
            submitted answers.
          </td>
        </tr>
        <tr>
          <td><code>reproduction.outcome == "failed"</code></td>
          <td>
            <code>reason</code> says why. <code>missed_cases</code> names cases the pinned cache
            could not answer. <code>cases_differ</code> detects a digest mismatch but does not
            identify which case results differ.
          </td>
        </tr>
        <tr>
          <td><code>reproduction is None</code></td>
          <td>
            A partial replay or a capture without a public score has no verdict and is never
            recorded.
          </td>
        </tr>
      </tbody>
    </table>

    <p>
      Only exact full replays are recorded on the board. For a public score, a leaderboard login is
      requested only after the exact verdict, and only if recording needs one. The Engine may require
      its own authentication. Pass <code>record_reproduction=False</code> to skip recording. If
      recording fails, the verdict stays <code>exact</code>, <code>recorded</code> is
      <code>False</code>, and <code>record_error</code> explains why. The API exposes
      <code>reproduction_count</code> and <code>last_reproduced_at</code>, but the portal does not
      display a reproduction count.
    </p>

    <h4>Recipe and seed checks</h4>
    <p>
      You usually need only the pinned cache id. If you also pass <code>url4=</code>, it must describe
      the same parsed recipe as the published run. If you pass <code>answer_seed=</code>, it must equal
      the original seed. Omitting it, or passing <code>None</code>, uses the stored seed, and
      <code>0</code> is a real seed. A run captured without a seed replays without one. Conflicting
      values raise <code>ValueError</code> before a run starts.
    </p>
    <p>
      A replay takes no positional candidate and no <code>benchmark=</code>. It never captures, so omit
      <code>capture</code> or pass <code>False</code>. An explicit <code>capture=True</code> raises
      <code
        >TypeError: capture=True cannot be combined with a replay; a replay captures nothing</code
      >. A pinned cache id that no public score uses, with no <code>url4=</code>, raises
      <code>ValueError</code>. If both <code>score_id</code> and <code>pinned_cache</code> are supplied,
      they must identify the same capture.
    </p>

    <h4>Private scores</h4>
    <p>
      Use <code>score_id=</code> for a private score you submitted. The Client tries the public read
      first, then the authenticated read only on a 404. The private read may require a leaderboard
      login before replay. Passing a pinned cache id alone does not find a private score. The same call
      also works for a public score.
    </p>
    <div class="not-prose"><NbCell :count="11" :code="privateReplay" /></div>

    <h4>Inspect a subset</h4>
    <p>
      <code>limit=n</code> replays the first <code>n</code> cases of a published run for debugging. Use
      a positive integer strictly smaller than its published case count, or omit it for the full run. A
      subset replay is never judged or recorded. If the current Engine cannot rebuild the published
      recipe and a compatible subset, the Client raises <code>PlanningError</code> with code
      <code>partial_replay_unavailable</code> before execution. An unsubmitted capture cannot use
      <code>limit</code>.
    </p>
    <div class="not-prose"><NbCell :count="12" :code="partialReplay" /></div>

    <h4>Replay an unsubmitted capture</h4>
    <p>
      Without a public score, supply the original <code>url4</code> and the original
      <code>answer_seed</code> if it had one. Omit the seed or pass <code>None</code> when it did not.
      The replay has no published result to compare, so its <code>reproduction</code> is
      <code>None</code>. If every case misses, an <code>EvaluationWarning</code> asks you to check the
      recipe and seed. The Client never fills misses with live calls.
    </p>
    <div class="not-prose"><NbCell :count="13" :code="unsubmittedReplay" /></div>

    <h4>When replay cannot proceed</h4>
    <p>
      A partial or unknown published capture raises <code>sf.ReproductionError</code> with code
      <code>not_reproducible</code> before execution. Every submission from a local engine has a partial
      capture, so replaying it raises this error. An Engine that does not confirm replay mode raises the
      same exception with code <code>replay_unsupported</code>. Read <code>exc.reproduction</code> for
      the outcome and reason; there is no returned report. The
      <RouterLink to="/sf-client/api/errors">Errors reference</RouterLink> shows how to catch it,
      and the <RouterLink to="/sf-client/api/leaderboards">Reproduction reference</RouterLink>
      lists the verdict fields and reasons.
    </p>

    <div class="not-prose">
      <NbCell :count="14" :code="localReplay"><NbTextOut :text="localReplayOut" /></NbCell>
    </div>

    <h4>Remix the recipe</h4>
    <p>
      <code>score.url4.to_python()</code> gives you an editable recipe locally, for free.
      <code>sf.evaluate(score.url4)</code> starts a fresh evaluation that may call providers and incur
      costs. The url4 already names the benchmark, so do not pass <code>benchmark=</code> or
      <code>limit=</code> again. To replay captured answers instead, use one of the keyword forms
      above.
    </p>
    <div class="not-prose"><NbCell :count="15" :code="remix" /></div>

    <h2>What "verified" means here</h2>

    <p>
      Anyone with write access can publish a score, and the board stores the claim and the recipe.
      <code>verified_by_screamingface</code> is a property of the engine that ran the submission: a run
      on the hosted engine is verified, because that engine can validate it and replay it from its
      cache. A submission from a run on any other engine stays unverified on the public leaderboard
      until the hosted engine also runs it. Until that flag is true, treat the row as a submission, not
      a verified ranking.
    </p>

    <h2>Links</h2>

    <ul>
      <li>
        <a href="https://leaderboard.screamingface.ai" target="_blank" rel="noopener"
          >Public leaderboard portal</a
        >
      </li>
      <li>
        <a
          href="https://github.com/ScreamingFace/screamingface/blob/main/packages/screamingface/examples/00_quickstart.ipynb"
          target="_blank"
          rel="noopener"
          >Companion notebook: <code>00_quickstart.ipynb</code></a
        >, which walks list → evaluate → optional publish → run again
      </li>
      <li>
        <RouterLink to="/sf-client/guides/reproduce-and-share"
          >Reproduce &amp; share (url4)</RouterLink
        >
        for reading and rebuilding expressions
      </li>
      <li>
        <RouterLink to="/learn/caching">Caching and compute</RouterLink> for how a pinned cache is
        made, why it can be partial, and why a replay can fail
      </li>
    </ul>
  </DocLayout>
</template>

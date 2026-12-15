/* Pure ranking and SOTA decisions for the leaderboard board.
 *
 * Covers the per-benchmark submissions board: ranked rows, score bars, the
 * SOTA medal on the best reproducible result, and which boards the index
 * catalogue lists at all.
 *
 * WHY this file exists separately from benchmark.js and main.js: these functions
 * decide what the public portal *claims* — which row (if any) is presented as
 * state-of-the-art, how long each score bar reads, and which benchmarks a
 * visitor is shown. Keeping them free of the DOM makes them assertable in
 * automated tests without a browser, which the rest of the portal's rendering
 * is not.
 *
 * Loaded as a plain <script> in the browser (exposing window.SFLeaderboardLogic)
 * and via require() in tests. No build step, matching the rest of the portal.
 */
(function (root, factory) {
  "use strict";
  var api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.SFLeaderboardLogic = api;
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  // Only a reproducible entry may ever be presented as SOTA. Returns
  // null when nothing has been reproduced — the medal is then shown nowhere,
  // rather than falling back to the best self-reported score. A board that
  // badged an unverified claim would be asserting OpenMined reproduced a run it
  // never did, which is exactly what the page's own disclaimer denies.
  function isReproducible(entry) {
    return entry.verified_by_screamingface === true;
  }

  // Strict `=== true` mirrors isReproducible. This mark is a public claim about money; an
  // absent or junk value must render as "not marked" rather than guess. A truthy test
  // would mark on the string "false" across a version skew.
  function isParetoMarked(entry) {
    return !!entry && entry.on_pareto_frontier === true;
  }

  /* ---- cost -------------------------------------------------------------- */

  // `run_cost_usd` crosses the wire as a string at fixed six decimal places, never a number,
  // so its form is identical on SQLite and Postgres. Every comparison must convert first:
  // "1000.000000" < "3.500000" is TRUE in JavaScript.
  //
  // Absent cost is unknown, never zero; a null must not become the cheapest row on the board.
  function costNumber(entry) {
    if (!entry) return null;
    var raw = entry.run_cost_usd;
    if (raw === null || raw === undefined || raw === "") return null;
    var value = parseFloat(raw);
    return isFinite(value) ? value : null;
  }

  // WHY cost gets its own comparator instead of benchmark.js's generic numeric branch: that
  // branch is `(av || 0) - (bv || 0)`, which coerces a null cost to 0 and sorts an unpriced row
  // as the cheapest on the board. Unknown is neither cheap nor dear, so it sorts LAST whichever
  // way the column is pointed — the direction flip is deliberately after the null checks.
  function compareCost(a, b, dir) {
    var av = costNumber(a);
    var bv = costNumber(b);
    if (av === null && bv === null) return 0;
    if (av === null) return 1;
    if (bv === null) return -1;
    var res = av - bv;
    return dir === "desc" ? -res : res;
  }

  function _group(text) {
    var parts = text.split(".");
    parts[0] = parts[0].replace(/\B(?=(\d{3})+(?!\d))/g, ",");
    return parts.join(".");
  }

  // Full precision is stored while the UI rounds; a six-decimal figure must not
  // overflow the column. Sub-cent values keep four places rather than collapsing to "$0.00",
  // because a cache-heavy run costing fractions of a cent is not free, and free vs nearly-free
  // is the distinction this column exists to show.
  function formatCost(entry) {
    var value = costNumber(entry);
    if (value === null) return "\u2014";
    if (value === 0) return "$0.00";
    if (value >= 0.01) return "$" + _group(value.toFixed(2));
    if (value >= 0.0001) {
      // One cent has exactly one rendering. Choosing the branch on the unrounded
      // value let 0.009999 round back up to "$0.0100" while 0.010000 rendered "$0.01" — the
      // same money in two formats, which reads as mis-sorted in the ascending Cost column.
      var four = value.toFixed(4);
      if (parseFloat(four) >= 0.01) return "$" + parseFloat(four).toFixed(2);
      return "$" + four;
    }
    return "<$0.0001";
  }

  function sotaScore(entries) {
    var best = null;
    (entries || []).forEach(function (entry) {
      if (!isReproducible(entry)) return;
      if (best === null || entry.score > best) best = entry.score;
    });
    return best;
  }

  // WHY exact equality is safe on a float here: `sota` is one of the very
  // `score` values being compared, carried through unchanged — no arithmetic
  // is performed on it, so there is no rounding to drift past.
  function isSota(entry, sota) {
    if (sota === null || sota === undefined) return false;
    return isReproducible(entry) && entry.score === sota;
  }

  // WHY a copy: callers hold the fetched array as page state and re-sort it on
  // header clicks; mutating it in place would make render order depend on how
  // many times the board had already been drawn.
  function orderRows(entries) {
    return (entries || []).slice().sort(function (a, b) {
      return b.score - a.score;
    });
  }

  // Bar length normalized over the scores *on screen*, so the widest bar is
  // always full — a field of near-identical short bars carries no comparison.
  //
  // Scores are benchmark-native; some boards have negative values,
  // negative for every serious baseline — so the origin cannot be assumed to be
  // 0. The floor is min(0, lowest score on screen): a classic 0..1 board keeps
  // its absolute zero origin (bars mean what they always meant), a negative
  // board shifts the origin down to its own minimum instead of rendering
  // negative CSS widths. Clamped to [0, 100] either way; a zero/degenerate span
  // returns 0 rather than dividing.
  function barWidth(score, minScore, maxScore) {
    if (typeof score !== "number" || isNaN(score)) return 0;
    if (typeof maxScore !== "number" || isNaN(maxScore)) return 0;
    var floor = Math.min(0, typeof minScore === "number" && !isNaN(minScore) ? minScore : 0);
    var span = maxScore - floor;
    if (span <= 0) return 0;
    var pct = ((score - floor) / span) * 100;
    if (pct < 0) return 0;
    return pct > 100 ? 100 : pct;
  }

  // The catalogue's "Best reproducible" figure for one benchmark.
  //
  // Entries only, never baselines: a baseline is an imported reference number with
  // no submitter, so ranking one here would present an outside board's figure as the best
  // result on this one. Entries arrive ordered by score descending; the scan guards against a
  // future reordering.
  //
  // Returns null rather than 0 when there is nothing to report: 0 is a real score on a
  // benchmark whose scores can go negative.
  function bestEntryScore(board) {
    var entries = (board && board.entries) || [];
    var best = null;
    entries.forEach(function (entry) {
      if (!entry || typeof entry.score !== "number" || isNaN(entry.score)) return;
      if (best === null || entry.score > best) best = entry.score;
    });
    return best;
  }

  // The index catalogue lists established boards only. A private board's card is empty for
  // every anonymous visitor — the server refuses its rankings — so it reads as broken rather
  // than as a challenge.
  //
  // This is cosmetic, NOT an access control. `get_leaderboard` already refuses private
  // rankings server-side and is untouched by this. So the rule fails OPEN: only the exact
  // string "private" removes a card, and an absent or unrecognised value keeps one. Guessing
  // "hide it" would buy no privacy and could empty the public catalogue on a serialisation
  // change.
  //
  // The index lists what `visibility` makes public: a private board is a challenge, and the
  // catalogue lists established benchmarks.
  function listedBenchmarks(benchmarks) {
    if (!Array.isArray(benchmarks)) return [];
    return benchmarks.filter(function (benchmark) {
      return !benchmark || benchmark.visibility !== "private";
    });
  }

  // The curated benchmark shortlist surfaced first across the portal — the prominent tabs on
  // benchmark.html and the top rows of the index catalogue.
  //
  // WHY it lives here, not in the render code: this is editorial curation, the same kind of
  // "what the portal presents" decision as listedBenchmarks — so it belongs in the DOM-free,
  // unit-tested logic layer, assertable without a browser. renderTabStrip still draws whatever it
  // is handed; the choice of what leads is made here.
  //
  // WHY the order matters: the tabs and the catalogue render in exactly this order, so this is the
  // single source of truth for both the membership and the sequence of the shortlist.
  // "healthbench-professional" (not a bare "healthbench", which no board uses) is deliberate; the
  // worst-30 board is intentionally absent — it is being hidden from the UI, not featured.
  var FEATURED_BENCHMARK_IDS = [
    "draco-3pass",
    "contracteval",
    "frontierscience",
    "healthbench-professional",
    "ifeval",
  ];

  // Split a catalog into { featured, rest }:
  //   featured — the FEATURED_BENCHMARK_IDS that are PRESENT, in featured order (never input order)
  //   rest     — every other board, in the input's own order
  //
  // WHY it fails open: a featured id the catalog does not return is skipped, never fabricated —
  // like listedBenchmarks, so a renamed/retired board quietly drops out of the shortlist rather
  // than rendering a dead tab. Non-destructive (the caller's array is never reordered in place)
  // and guaranteed disjoint (no board in both lists).
  function partitionFeatured(benchmarks) {
    if (!Array.isArray(benchmarks)) return { featured: [], rest: [] };
    var byId = {};
    benchmarks.forEach(function (b) {
      if (b && b.id != null) byId[b.id] = b;
    });
    var featured = [];
    var featuredIds = {};
    FEATURED_BENCHMARK_IDS.forEach(function (id) {
      if (byId[id]) {
        featured.push(byId[id]);
        featuredIds[id] = true;
      }
    });
    var rest = benchmarks.filter(function (b) {
      return b && !featuredIds[b.id];
    });
    return { featured: featured, rest: rest };
  }

  // Clip a benchmark description to at most `max` characters for a catalogue card, marking any clip
  // with a trailing ellipsis. A non-string (a board that ships no description) becomes "" so the
  // card simply omits the line. Trailing whitespace is trimmed before the ellipsis so a clip that
  // lands on a space reads "word…" rather than "word …".
  function truncate(text, max) {
    if (typeof text !== "string") return "";
    if (text.length <= max) return text;
    return text.slice(0, max).trimEnd() + "…";
  }

  // What the benchmark page's description fold should look like, given two facts the page measures.
  //
  // The page shows a long description folded to three lines with a "Show more" button. `overflows`
  // is whether the text is taller than those three lines (measured while folded); `expanded` is
  // whether the reader has opened it. Worked example, the 2,515-character EnigmaEval description:
  //   on load        (overflows true,  expanded false) -> folded, button "Show more"
  //   after a click  (any,             expanded true)  -> open,   button "Show less"
  // and a one-line description (overflows false, expanded false) -> open, no button at all, so a
  // short text never carries a control that does nothing.
  //
  // `expanded` wins over `overflows` because an open text is not clamped, so the page cannot
  // measure overflow then; dropping the button there would strand the reader with no way back.
  function descriptionFoldState(overflows, expanded) {
    if (expanded) return { clamped: false, buttonHidden: false, label: "Show less", expanded: true };
    if (overflows) return { clamped: true, buttonHidden: false, label: "Show more", expanded: false };
    return { clamped: false, buttonHidden: true, label: "Show more", expanded: false };
  }

  // What the benchmark page shows in place of a long description, for a benchmark that publishes
  // an overview: one summary sentence, a strip of short facts, and one fold per topic.
  //
  // Stages, in order:
  //   1. No overview, no summary, or no usable section -> null, and the page prints the plain
  //      description exactly as before.
  //   2. Facts: the case count first, read from the benchmark itself so it always matches the
  //      revision on screen, then the facts the overview lists.
  //   3. Folds: one per section, then "Answer format" when the overview carries one, then
  //      "Sources" when the benchmark has a paper, harness, website or dataset link.
  //
  // Worked example, EnigmaEval: case_count 1161, three listed facts, five sections, an answer
  // format with 2 accepted and 3 rejected replies, and three links ->
  //   facts: Cases 1,161 + 3 more; folds: 5 sections + "Answer format" (5 examples) + "Sources"
  //   (3 links), so 7 folds.
  //
  // `safeUrl` turns a link into a clickable address or null; a link it refuses is left out, so
  // the count in a fold's hint is the number of links a reader can actually open.
  var ANSWER_FORMAT_LEAD_IN = "Answer format: ";
  var SOURCE_LINKS = [
    ["Paper", "paper_url"],
    ["Authors' harness", "harness_url"],
    ["Website", "homepage_url"],
  ];

  function isText(value) {
    return typeof value === "string" && value.trim() !== "";
  }

  function textItems(value) {
    return Array.isArray(value) ? value.filter(isText) : [];
  }

  function counted(count, one, many) {
    return count + " " + (count === 1 ? one : many);
  }

  // The answer format as a fold: its sentence without the "Answer format: " lead-in the fold's
  // title already says, then every example reply marked as counted or as scoring 0.
  function answerFormatFold(raw) {
    if (!raw || typeof raw !== "object" || !isText(raw.sentence)) return null;
    var lead = raw.sentence;
    if (lead.indexOf(ANSWER_FORMAT_LEAD_IN) === 0) {
      lead = lead.slice(ANSWER_FORMAT_LEAD_IN.length);
      lead = lead.charAt(0).toUpperCase() + lead.slice(1);
    }
    var examples = textItems(raw.accepted)
      .map(function (reply) {
        return { reply: reply, counts: true };
      })
      .concat(
        textItems(raw.rejected).map(function (reply) {
          return { reply: reply, counts: false };
        })
      );
    return {
      kind: "answer",
      title: "Answer format",
      hint: examples.length ? counted(examples.length, "example", "examples") : "no example replies",
      lead: lead,
      examples: examples,
    };
  }

  // The benchmark's outside links as a fold, or null when it has none a reader can open.
  function sourcesFold(benchmark, safeUrl) {
    var provenance = benchmark.provenance && typeof benchmark.provenance === "object" ? benchmark.provenance : {};
    var candidates = SOURCE_LINKS.map(function (pair) {
      return [pair[0], provenance[pair[1]]];
    });
    candidates.push(["Dataset", benchmark.dataset_url]);
    var links = [];
    candidates.forEach(function (pair) {
      var url = typeof safeUrl === "function" ? safeUrl(pair[1]) : null;
      if (url) links.push({ label: pair[0], url: url });
    });
    if (!links.length) return null;
    return { kind: "links", title: "Sources", hint: counted(links.length, "link", "links"), links: links };
  }

  function overviewModel(benchmark, safeUrl) {
    var raw = benchmark && benchmark.overview;
    if (!raw || typeof raw !== "object" || !isText(raw.summary)) return null;

    var folds = [];
    (Array.isArray(raw.sections) ? raw.sections : []).forEach(function (section) {
      if (!section || typeof section !== "object" || !isText(section.title)) return;
      var points = textItems(section.points);
      if (!points.length) return;
      folds.push({
        kind: "points",
        title: section.title,
        hint: counted(points.length, "point", "points"),
        points: points,
      });
    });
    if (!folds.length) return null;
    var answer = answerFormatFold(raw.answer_format);
    if (answer) folds.push(answer);
    var sources = sourcesFold(benchmark, safeUrl);
    if (sources) folds.push(sources);

    var facts = [];
    if (typeof benchmark.case_count === "number" && benchmark.case_count > 0) {
      facts.push({ label: "Cases", value: benchmark.case_count.toLocaleString("en-US") });
    }
    (Array.isArray(raw.facts) ? raw.facts : []).forEach(function (fact) {
      if (fact && typeof fact === "object" && isText(fact.label) && isText(fact.value)) {
        facts.push({ label: fact.label, value: fact.value });
      }
    });

    return {
      summary: raw.summary,
      caveat: isText(raw.caveat) ? raw.caveat : null,
      facts: facts,
      folds: folds,
      canary: isText(raw.canary) ? raw.canary : null,
    };
  }

  // Case-insensitive substring filter over a benchmark list, for the tab strip's "More benchmarks"
  // search box. Matches on display_name (falling back to id), and also on id, so a reader can type
  // either the name or the slug. An empty or whitespace-only query returns the list unchanged (a
  // copy, never the caller's array). Non-array input → [].
  function filterBenchmarks(benchmarks, query) {
    if (!Array.isArray(benchmarks)) return [];
    var q = (typeof query === "string" ? query : "").trim().toLowerCase();
    if (!q) return benchmarks.slice();
    return benchmarks.filter(function (b) {
      if (!b) return false;
      var name = String(b.display_name || b.id || "").toLowerCase();
      var id = String(b.id || "").toLowerCase();
      return name.indexOf(q) !== -1 || id.indexOf(q) !== -1;
    });
  }

  // One row's open/closed verdict, as the Backends cell shows it.
  //
  // Never a verification claim: `open` means every declared model has downloadable weights, not
  // that anyone re-ran the entry. So the tone is neutral ink, never success green, and the word
  // carries the meaning.
  //
  // Anything but the two known verdicts is "unknown", never open. A stale client or a missing
  // field must understate openness, never overstate it.
  function opennessLabel(entry) {
    var verdict = entry && entry.openness;
    if (verdict === "open") return { text: "open", tone: "open" };
    if (verdict === "closed") return {
      text: entry.is_hybrid === true ? "hybrid" : "closed", tone: "closed",
    };
    return {
      text: "\u2014",
      tone: "unknown",
      // No history in this text: `models` is optional on submissions, so a current older
      // client files unidentified entries too. Say what is missing, never why.
      title: "Models not declared, so this entry\u2019s openness is unidentified and it is not counted",
    };
  }

  // The note beside a score when a run failed on some of its Cases, or null for no note.
  //
  // A run selects `total_questions` Cases, and a Case goes ungraded when the Candidate call
  // errors or times out, or the judge gives no readable verdict. `graded_questions` is how many
  // got a grade. Example: 525 selected, 505 graded -> "505 / 525 graded", 20 failed.
  //
  // Null means "say nothing", and that covers three different rows on purpose: a fully graded
  // run, a row with no count (an older client, or a row from before the field), and a count the
  // API could not have stored. Absent never reads as "0 failed", and 0 graded is a real count.
  function gradedNote(row) {
    var total = row && row.total_questions;
    var graded = row && row.graded_questions;
    if (!_isCount(total) || !_isCount(graded) || graded >= total) return null;
    var failed = total - graded;
    return {
      text: graded.toLocaleString("en-US") + " / " + total.toLocaleString("en-US") + " graded",
      title: failed.toLocaleString("en-US") + " of " + total.toLocaleString("en-US") +
        " Cases failed and " + (failed === 1 ? "was" : "were") + " not graded",
    };
  }

  function _isCount(value) {
    return typeof value === "number" && isFinite(value) && Math.floor(value) === value && value >= 0;
  }

  // The "N% open" card, from GET /v1/leaderboard/{id}/frontier.
  //
  // Never state a percentage the API did not measure. `open_share: null` means the
  // frontier held nothing classifiable, and `frontier_available: false` means the board
  // has no registered revision, so the table makes no frontier claim either. Both return
  // null and the card stays hidden. A measured 0 is shown: that IS a closed frontier.
  //
  // The tooltip names what was set aside, so a stale model registry is visible
  // rather than reading as a genuinely closed board.
  function frontierSummary(data) {
    if (!data || !data.frontier_available) return null;
    if (typeof data.open_share !== "number") return null;
    var classified = (data.open_count || 0) + (data.closed_count || 0);
    var parts = [
      (data.open_count || 0) + " of " + classified +
        " frontier entries declare only open-weights models",
    ];
    if (data.unidentified_count) {
      parts.push(data.unidentified_count + " without model identities, not counted");
    }
    var unknown = data.unrecognised_models || [];
    if (unknown.length) {
      parts.push("unrecognised models counted as closed: " + unknown.join(", "));
    }
    return {
      text: Math.round(data.open_share * 100) + "% open",
      title: parts.join("; "),
    };
  }

  // The Pareto chart's circle/square verdict for one row: "model" draws a circle,
  // "fusion" draws a square, and anything else — missing, or a composition kind the server
  // does not recognise as one of those two — draws a circle labeled Unknown. Mislabeling an
  // unrecognized composition as a fusion is the one failure mode this ticket names explicitly;
  // collapsing it into "Single model" would be an equally unverified claim, so Unknown is its
  // own answer, never a fallback to either shape.
  function candidateKindLabel(entry) {
    var kind = entry && entry.candidate_kind;
    if (kind === "model") return "Single model";
    if (kind === "fusion") return "Fusion";
    return "Unknown";
  }

  // WHY a separate predicate rather than comparing the label: the chart's shape channel has
  // exactly three states (circle, square, triangle), and only "fusion" ever draws a square —
  // "model" draws a circle, and everything isUnknownCandidate below catches draws its own
  // triangle, never either of the other two shapes.
  function isFusionCandidate(entry) {
    return !!entry && entry.candidate_kind === "fusion";
  }

  // The complement of isFusionCandidate/"model": anything the server did not declare as exactly
  // one of the two recognised compositions. Drawn as its own triangle on the chart (never the
  // single-model circle, which would overstate confidence, and never the fusion square, which
  // this ticket names explicitly as the one mislabeling this code must not produce).
  function isUnknownCandidate(entry) {
    var kind = entry && entry.candidate_kind;
    return kind !== "model" && kind !== "fusion";
  }

  // The pinned cache a row offers for replay, or null. A row offers one only when the server
  // named it (a fully captured public run) AND the page's switch is on; anything that is not a
  // non-empty string is treated as absent, never rendered.
  function reproduceCache(entry, switchOn) {
    var value = entry && entry.pinned_cache;
    if (switchOn !== true || typeof value !== "string" || value === "") return null;
    return value;
  }

  function editSnippet(scoreId, authors, paperUrl, paperUrlUnavailable) {
    if (!/^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(scoreId)) return null;
    var credits = Array.isArray(authors) && authors.length ? authors : ["you@example.org"];
    // Public credits usually omit the domain. PATCH replaces the entire list and requires emails.
    var emails = credits.map(function (credit) {
      return /^[^@\s]+@[^@\s.]+(?:\.[^@\s.]+)+$/.test(credit) ? JSON.stringify(credit) : "...";
    });
    var authorLines = [];
    if (emails.indexOf("...") !== -1) {
      authorLines.push("    # Public credits: " + credits.map(function (credit) { return JSON.stringify(credit); }).join(", "));
      authorLines.push("    # Replace each ... with that author's full email in quotes.");
    }
    authorLines.push("    # authors=[" + emails.join(", ") + "],");
    return [
      "from screamingface import leaderboards",
      "",
      "# Uncomment and fill in the fields you want to change.",
      "leaderboards.edit(",
      '    "' + scoreId + '",',
      authorLines.join("\n"),
      paperUrlUnavailable
        ? '    # Saved paper URL unavailable.\n    # paper_url=input("New paper URL: "),'
        : "    # paper_url=" + JSON.stringify(paperUrl || "https://example.org/your-paper") + ",",
      ")",
    ].join("\n");
  }

  // The Python the Reproduce button copies. JSON.stringify quotes the id as a string literal
  // Python reads the same way, so an id can never break out of the call.
  function reproduceSnippet(pinnedCache) {
    return "import screamingface as sf\nresult = sf.evaluate(pinned_cache=" +
      JSON.stringify(pinnedCache) + ")";
  }

  // The SDK extracts the Candidate from an evaluation recipe before calling chat.
  // Keep the entire public recipe in one literal; never parse or execute it in the page.
  function runModelSnippet(expression) {
    return "# Install/update: python -m pip install --upgrade screamingface\n" +
      "# Setup: https://docs.screamingface.ai/sf-client/guides/leaderboards\n" +
      "# Uses your configured Engine and providers. Model calls may incur costs.\n" +
      "import screamingface as sf\n\n" +
      "reply = sf.chat.completions.create(\n" +
      "    model=sf.Url4(" + JSON.stringify(expression) + "),\n" +
      '    messages=[{"role": "user", "content": "What is 2 + 2?"}],  # Your question\n' +
      ")\nprint(reply.choices[0].message.content)";
  }

  return {
    reproduceCache: reproduceCache,
    editSnippet: editSnippet,
    reproduceSnippet: reproduceSnippet,
    runModelSnippet: runModelSnippet,
    isReproducible: isReproducible,
    isParetoMarked: isParetoMarked,
    costNumber: costNumber,
    compareCost: compareCost,
    formatCost: formatCost,
    bestEntryScore: bestEntryScore,
    sotaScore: sotaScore,
    isSota: isSota,
    orderRows: orderRows,
    barWidth: barWidth,
    listedBenchmarks: listedBenchmarks,
    FEATURED_BENCHMARK_IDS: FEATURED_BENCHMARK_IDS,
    partitionFeatured: partitionFeatured,
    truncate: truncate,
    descriptionFoldState: descriptionFoldState,
    overviewModel: overviewModel,
    sourcesFold: sourcesFold,
    filterBenchmarks: filterBenchmarks,
    frontierSummary: frontierSummary,
    opennessLabel: opennessLabel,
    candidateKindLabel: candidateKindLabel,
    isFusionCandidate: isFusionCandidate,
    isUnknownCandidate: isUnknownCandidate,
    gradedNote: gradedNote,
  };
});

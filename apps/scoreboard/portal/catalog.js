/* Homepage only: one compact response, then local search/filter/paging. */
(function () {
  "use strict";
  var P = window.ScorePortal;
  var L = window.SFLeaderboardLogic;
  var PAGE_SIZE = 9;
  var SCORED_PREFERENCE = "sf_catalog_has_scores";

  // Unchanged from the original inline sort: case-folded display name, then id as the
  // final tiebreaker. Extracted so the fusion-leads partition can apply it unmodified
  // within each partition rather than duplicating or altering the comparison itself.
  function alphaCompare(a, b) {
    return (a.display_name || a.id).localeCompare(b.display_name || b.id, "en", { sensitivity: "base" }) ||
      a.id.localeCompare(b.id, "en");
  }

  function init() {
    var nodes = {};
    ["status", "cards", "more", "search", "scored", "count", "controls"].forEach(function (name) {
      nodes[name] = document.getElementById("benchmark-" + name);
    });
    if (!nodes.cards) return;
    // STORY: retain the visitor's filter across refreshes in this tab session.
    nodes.scored.checked = true;
    try {
      nodes.scored.checked = window.sessionStorage.getItem(SCORED_PREFERENCE) !== "false";
    } catch (_) {
      // WHY: blocked storage must not prevent browsing with the default filter.
    }
    var activity = document.getElementById("homepage-activity") && window.SFHomepageActivity;
    var dataPath = activity ? "/v1/homepage" : "/v1/benchmarks/summary";
    if (activity) activity.loading();
    var holders = {};
    var catalog = [];
    var matches = [];
    var shown = 0;
    if (!P.hasInitialData || !P.hasInitialData(dataPath)) {
      P.showLoading(nodes.status, "Loading benchmarks…");
      nodes.cards.hidden = true;
    }
    nodes.more.hidden = true;
    nodes.controls.hidden = true;

    // search is immediately available beside Has scores.
    var searchWrap = document.getElementById("benchmark-search-wrap");
    if (searchWrap) searchWrap.hidden = false;

    function showNext() {
      var end = Math.min(shown + PAGE_SIZE, matches.length);
      for (; shown < end; shown++) {
        var b = matches[shown];
        nodes.cards.appendChild(P.benchmarkCard(b, { best: b.best_score, holder: holders[b.id] }));
      }
      nodes.more.hidden = shown >= matches.length;
      // STORY: announce progress after paging as well as filtering.
      nodes.count.textContent = "Showing " + shown + " of " + matches.length +
        " matching benchmark" + (matches.length === 1 ? "" : "s") +
        (nodes.scored.checked ? " with scores" : "");
    }

    function applyFilters() {
      var searched = L.filterBenchmarks(catalog, nodes.search.value);
      // Zero and negative values are scores; null is not zero.
      matches = nodes.scored.checked ? searched.filter(function (b) {
        return typeof b.best_score === "number" && Number.isFinite(b.best_score);
      }) : searched;
      shown = 0;
      P.clear(nodes.cards);
      nodes.cards.hidden = false;
      if (!matches.length) {
        P.showEmpty(nodes.status, searched.length ?
          "Matching benchmarks have no scores yet. Uncheck “Has scores” to see them." :
          "No benchmarks match your search.");
      } else P.setStatus(nodes.status, null);
      showNext();
    }

    nodes.more.addEventListener("click", showNext);
    nodes.search.addEventListener("input", applyFilters);
    function changeScoredFilter() {
      try {
        window.sessionStorage.setItem(SCORED_PREFERENCE, String(nodes.scored.checked));
      } catch (_) {
        // WHY: filtering still works when storage is denied or full.
      }
      applyFilters();
    }
    nodes.scored.addEventListener("change", changeScoredFilter);

    P.fetchJson(dataPath).then(function (data) {
      // No fallback to 86 detailed requests: a failed summary has an explicit error state.
      if (!data || !Array.isArray(data.benchmarks)) throw new Error("Invalid catalog response");
      if (activity) activity.render(data);
      holders = data.best_holders || {};
      // STORY: fusion-leading benchmarks surface first; the existing alpha comparator is
      // untouched and still breaks ties within each partition. A benchmark with no
      // `fusion_leads` (older fixtures, or the signal genuinely absent) sorts as "not
      // leading" rather than crashing.
      catalog = data.benchmarks.slice().sort(function (a, b) {
        var leadRank = (a.fusion_leads === true ? 0 : 1) - (b.fusion_leads === true ? 0 : 1);
        return leadRank || alphaCompare(a, b);
      });
      nodes.controls.hidden = false;
      applyFilters();
      if (!catalog.length) P.showEmpty(nodes.status, "No listed benchmarks yet.");
    }).catch(function (err) {
      if (activity) activity.error();
      nodes.controls.hidden = true;
      nodes.cards.hidden = true;
      nodes.more.hidden = true;
      P.showError(nodes.status, P.describeError(err, { generic: "Could not load benchmarks — try again later." }));
    });
  }
  P.ready(init);
})();

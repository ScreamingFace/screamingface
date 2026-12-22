/* present-only benchmark details, independent of authored overviews. */
(function (P, L) {
  "use strict";
  function text(value) {
    return typeof value === "string" && value.trim() ? value.trim() : null;
  }
  function people(value) {
    return Array.isArray(value) ? value.map(text).filter(Boolean).join(", ") || null : null;
  }
  function publishedScore(key, label, value) {
    if (!value || typeof value.score !== "number" || !Number.isFinite(value.score) ||
        value.score < 0 || value.score > 1) return null;
    var date = text(value.as_of);
    if (date && !/^\d{4}-(0[1-9]|1[0-2])$/.test(date)) date = null;
    return { key: key, label: label, value: P.formatScore(value.score),
      url: P.httpUrlOrNull(value.source_url),
      extra: [text(value.model), date && "as of " + date].filter(Boolean).join(" · ") };
  }
  function model(benchmark, hasOverview) {
    var b = benchmark || {}, p = b.provenance || {};
    var rows = [];
    function add(key, label, value) {
      if (value) rows.push({ key: key, label: label, value: value });
    }
    add("authors", "Authors", text(p.authors));
    add("contributors", "Contributors", people(p.contributors));
    add("inspect_contributors", "Inspect porters", people(p.inspect_contributors));
    add("license", "Licence", text(p.license));
    add("license_note", "Licence notes", text(p.license_note));
    var human = publishedScore("human_baseline", "Published human score", p.human_baseline);
    var frontier = publishedScore("frontier_score", "Published frontier score", p.frontier_score);
    if (human) rows.push(human);
    if (frontier) rows.push(frontier);
    // WHY: unknown is missing knowledge; future vocabulary must not imply a known verdict.
    if (b.saturation === "saturated" || b.saturation === "open") {
      add("saturation", "Saturation", b.saturation === "saturated" ? "Saturated" : "Open");
    }
    return {
      cases: !hasOverview && Number.isSafeInteger(b.case_count) && b.case_count > 0 ? b.case_count : null,
      rows: rows, sources: L.sourcesFold(b, P.httpUrlOrNull), citation: !!text(p.citation),
      warning: text(p.content_warning), hasScores: !!(human || frontier),
      hasSaturation: b.saturation === "saturated" || b.saturation === "open",
    };
  }
  function row(item) {
    var node = P.el("div", "board-details__row");
    node.setAttribute("data-benchmark-field", item.key);
    node.appendChild(P.el("dt", null, item.label));
    var value = P.el("dd");
    var score = item.url ? P.link("board-details__value", item.url, item.value)
      : P.el("span", "board-details__value", item.value);
    if (item.url) score.setAttribute("rel", "noopener noreferrer");
    value.appendChild(score);
    if (item.extra) value.appendChild(P.el("span", "board-details__extra", item.extra));
    node.appendChild(value);
    return node;
  }
  function definitionList(rows) {
    var list = P.el("dl", "board-details__list");
    rows.forEach(function (item) { list.appendChild(row(item)); });
    return list;
  }
  function createSources(overview, sources) {
    var fold = P.el("details", "board-overview__fold");
    fold.setAttribute("name", "benchmark-overview");
    fold.setAttribute("data-overview-kind", "links");
    var summary = P.el("summary");
    summary.appendChild(P.el("span", "board-overview__title", "Sources"));
    summary.appendChild(P.el("span", "board-overview__hint", sources ? sources.hint : "Details"));
    fold.appendChild(summary);
    var body = P.el("div", "board-overview__body");
    if (sources) {
      var links = P.el("ul", "board-overview__links");
      sources.links.forEach(function (source) {
        var item = P.el("li"), link = P.link(null, source.url, source.label);
        link.setAttribute("rel", "noopener noreferrer");
        item.appendChild(link); links.appendChild(item);
      });
      body.appendChild(links);
    }
    fold.appendChild(body); overview.appendChild(fold);
    return body;
  }
  function render(benchmark, overview, hasOverview) {
    // WHY: renderOverview owns clearing on every load/revision change. Cached older shells
    // without the overview host retain the existing server/citation fallback.
    if (!overview || !L || typeof L.sourcesFold !== "function") return;
    var data = model(benchmark, hasOverview);
    if (data.warning) {
      var warning = P.el("div", "board-overview__caveat board-details__warning");
      warning.appendChild(P.el("span", "board-overview__caveat-label", "Content warning · current benchmark"));
      var message = P.el("span", null, data.warning);
      message.setAttribute("data-benchmark-warning", "true");
      warning.appendChild(message);
      overview.insertBefore(warning, overview.firstChild);
      overview.hidden = false;
    }
    if (!data.cases && !data.rows.length && !data.sources && !data.citation) return;
    var body = overview.querySelector('[data-overview-kind="links"] .board-overview__body') ||
      createSources(overview, data.sources);
    var first = body.firstChild;
    if (data.cases) {
      body.insertBefore(definitionList([{ key: "case_count", label: "Cases in this revision",
        value: data.cases.toLocaleString("en-US") }]), first);
    }
    // Provenance is current metadata even when the displayed results are historical.
    if (data.rows.length || data.sources) {
      body.insertBefore(P.el("p", "board-details__scope", "Current benchmark metadata"), first);
    }
    if (data.rows.length) body.appendChild(definitionList(data.rows));
    if (data.hasScores) body.appendChild(P.el("p", "board-details__note",
      "Published reference scores may use a different evaluation setup from these submissions."));
    if (data.hasSaturation) body.appendChild(P.el("p", "board-details__note",
      "Saturation reflects the published frontier score, not leaderboard submissions."));
    overview.hidden = false;
  }
  window.SFBenchmarkDetails = { render: render };
})(window.ScorePortal, window.SFLeaderboardLogic);

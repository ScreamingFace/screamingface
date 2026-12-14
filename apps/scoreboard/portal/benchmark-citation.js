/* current benchmark bibliography, on both current and historical boards. */
(function (P) {
  "use strict";
  function citationText(benchmark) {
    var citation = benchmark && benchmark.provenance && benchmark.provenance.citation;
    // WHY: trim only to test presence. The copied bibliography must remain byte-for-byte text.
    return typeof citation === "string" && citation.trim() ? citation : null;
  }
  function panel(benchmark, citation) {
    var node = P.el("div", "board-citation");
    var toolbar = P.el("div", "board-citation__toolbar");
    // provenance is current metadata even when the displayed results are historical.
    toolbar.appendChild(P.el("span", "board-citation__label", "Current benchmark citation"));
    var button = P.createCopyButton(benchmark.display_name || benchmark.id, citation, {
      label: "Copy BibTeX", copiedLabel: "Copied", compact: true,
      ariaLabel: "Copy the current benchmark citation for " + (benchmark.display_name || benchmark.id),
    });
    button.classList.add("sm");
    toolbar.appendChild(button);
    node.appendChild(toolbar);
    var preview = P.el("details", "board-citation__preview");
    preview.appendChild(P.el("summary", null, "Preview BibTeX"));
    var pre = P.el("pre", "board-citation__text");
    pre.setAttribute("tabindex", "0");
    pre.setAttribute("aria-label", "Current benchmark citation, scrollable");
    pre.appendChild(P.el("code", null, citation));
    preview.appendChild(pre);
    node.appendChild(preview);
    return node;
  }
  function render(benchmark, overview, fallback) {
    // WHY: clear the server fallback and any old revision's panel before checking new data.
    if (fallback) { P.clear(fallback); fallback.hidden = true; }
    var previous = overview && overview.querySelector(".board-citation");
    if (previous) previous.parentNode.removeChild(previous);
    var citation = citationText(benchmark);
    if (!citation) return;
    var sources = overview && overview.querySelector('[data-overview-kind="links"] .board-overview__body');
    if (sources) {
      sources.appendChild(panel(benchmark, citation));
      return;
    }
    if (!fallback) return; // A cached shell may predate this optional feature.
    var fold = P.el("details", "board-overview__fold");
    fold.setAttribute("name", "benchmark-overview");
    var summary = P.el("summary");
    summary.appendChild(P.el("span", "board-overview__title", "Sources"));
    summary.appendChild(P.el("span", "board-overview__hint", "Citation"));
    fold.appendChild(summary);
    var body = P.el("div", "board-overview__body");
    body.appendChild(panel(benchmark, citation));
    fold.appendChild(body);
    fallback.appendChild(fold);
    fallback.hidden = false;
  }
  window.SFBenchmarkCitation = { render: render };
})(window.ScorePortal);

/* Pointer interaction for the score/cost Pareto chart: the instant tooltip and the legend
 * buttons that pick out one composition type.
 *
 * A reader comparing submissions sees what a point is the moment they point at it, and can
 * make every fusion (or every single model) stand out without hovering point by point.
 *
 * pareto-chart.js draws the SVG; this file only adds behaviour to what was drawn. The pure
 * functions are exported to Node for the portal test gate. Spec ids are community input, so
 * every value reaches the page through textContent, never innerHTML.
 */
(function (root, factory) {
  "use strict";
  if (typeof module === "object" && module.exports) {
    module.exports = factory(require("./leaderboard-logic.js"));
  } else {
    root.SFParetoChartInteraction = factory(root.SFLeaderboardLogic);
  }
})(typeof self !== "undefined" ? self : this, function (L) {
  "use strict";

  // Pixels between a marker's edge and the tooltip, so the tooltip never covers the marker.
  var TOOLTIP_GAP = 8;

  var POINT_SELECTOR = ".pareto-chart__point";

  // What the tooltip says about one point: its name, then labelled rows.
  //
  // e.g. a fusion at score 0.802 costing $15.89, not on the frontier:
  //   { name: "a+b_synth", rows: [["Type", "Fusion"], ["Score", "0.802"], ["Cost", "$15.89"],
  //     ["Pareto", "Not on the frontier"]] }
  // The highest score adds a last row ["Rank", "Highest score"].
  function tooltipRows(point, formatCost, formatScore) {
    var pareto = "Not on the frontier";
    if (point.cost === null) pareto = "Excluded, cost not reported";
    else if (point.isFrontier) pareto = "On the frontier";
    var rows = [
      ["Type", L.candidateKindLabel(point.entry)],
      ["Score", formatScore(point.score)],
      ["Cost", point.cost === null ? "Not reported" : formatCost(point.entry)],
      ["Pareto", pareto],
    ];
    if (point.isLeader) rows.push(["Rank", "Highest score"]);
    return { name: point.specId, rows: rows };
  }

  // Where the tooltip's top-left corner goes, in pixels from the host's top-left corner.
  //
  // It sits above and to the right of the marker. At the host's right edge it moves to the
  // marker's left; at the host's top edge it moves below the marker.
  // A tall tooltip may fit neither above nor below, so keep its bottom inside the host.
  // e.g. marker {left: 100, right: 110, top: 200, bottom: 210}, host 800 wide, tooltip 200x80:
  //   left = 110 + 8 = 118, top = 200 - 8 - 80 = 112.
  function tooltipPosition(marker, host, size) {
    var left = marker.right + TOOLTIP_GAP;
    if (left + size.width > host.width) left = marker.left - TOOLTIP_GAP - size.width;
    var top = marker.top - TOOLTIP_GAP - size.height;
    if (top < 0) top = marker.bottom + TOOLTIP_GAP;
    top = Math.min(top, Math.floor(host.height - size.height));
    return { left: Math.max(0, Math.round(left)), top: Math.max(0, Math.round(top)) };
  }

  // A click on the pinned type clears it; a click on any other type pins that one.
  function nextPinned(current, clicked) {
    return current === clicked ? null : clicked;
  }

  // The type the chart highlights right now: a hover preview wins over the pinned type.
  function effectiveKind(pinned, preview) {
    return preview || pinned || null;
  }

  function toArray(list) {
    return Array.prototype.slice.call(list || []);
  }

  function closestPoint(target) {
    return target && typeof target.closest === "function" ? target.closest(POINT_SELECTOR) : null;
  }

  // The one tooltip element of a figure, created on first use and reused by every redraw.
  function ensureTooltip(figure) {
    var tooltip = figure.querySelector(".pareto-chart-tooltip");
    if (tooltip) return tooltip;
    tooltip = document.createElement("div");
    tooltip.setAttribute("class", "pareto-chart-tooltip");
    // WHY aria-hidden: the chart is a visual summary and is itself aria-hidden; the table
    // below it is the accessible data source, so this must not be announced a second time.
    tooltip.setAttribute("aria-hidden", "true");
    tooltip.hidden = true;
    figure.appendChild(tooltip);
    return tooltip;
  }

  function fillTooltip(tooltip, content) {
    while (tooltip.firstChild) tooltip.removeChild(tooltip.firstChild);
    var name = document.createElement("div");
    name.setAttribute("class", "pareto-chart-tooltip__name");
    name.textContent = content.name;
    tooltip.appendChild(name);
    var list = document.createElement("dl");
    list.setAttribute("class", "pareto-chart-tooltip__rows");
    content.rows.forEach(function (row) {
      var label = document.createElement("dt");
      label.textContent = row[0];
      var value = document.createElement("dd");
      value.textContent = row[1];
      list.appendChild(label);
      list.appendChild(value);
    });
    tooltip.appendChild(list);
  }

  function placeTooltip(tooltip, group, figure) {
    var marker = group.getBoundingClientRect();
    var host = figure.getBoundingClientRect();
    // CSS top starts inside the figure's border; offsetHeight can round a tooltip down.
    var borderTop = figure.clientTop || 0;
    var height = Math.max(tooltip.offsetHeight, tooltip.getBoundingClientRect().height);
    var position = tooltipPosition(
      {
        left: marker.left - host.left,
        right: marker.right - host.left,
        top: marker.top - host.top - borderTop,
        bottom: marker.bottom - host.top - borderTop,
      },
      { width: host.width, height: host.height - borderTop },
      { width: tooltip.offsetWidth, height: height }
    );
    tooltip.style.left = position.left + "px";
    tooltip.style.top = position.top + "px";
  }

  // WHY removed: the browser shows an SVG <title> as its own tooltip after a pause of a second
  // or more. Left in place it would appear on top of the instant one. pareto-chart.js still
  // draws it, as the fallback for a page where this file did not load.
  function removeNativeTitles(svg) {
    toArray(svg.querySelectorAll(POINT_SELECTOR)).forEach(function (group) {
      var title = group.querySelector("title");
      if (title) group.removeChild(title);
    });
  }

  // Stage 1 of attach: show a point's details while the pointer is on it.
  // Must always hold: the tooltip is made visible inside the pointerover handler itself. No timer and
  // no transition sits between the pointer arriving and the details being readable.
  function bindTooltip(svg, figure, points, formatCost, formatScore) {
    var tooltip = ensureTooltip(figure);
    tooltip.hidden = true;
    removeNativeTitles(svg);

    function hide() { tooltip.hidden = true; }

    svg.addEventListener("pointerover", function (event) {
      var group = closestPoint(event.target);
      if (!group) return;
      var point = points[Number(group.getAttribute("data-index"))];
      if (!point) return;
      fillTooltip(tooltip, tooltipRows(point, formatCost, formatScore));
      // Unhidden before it is placed: a hidden element measures 0x0.
      tooltip.hidden = false;
      placeTooltip(tooltip, group, figure);
    });
    svg.addEventListener("pointerout", function (event) {
      var group = closestPoint(event.target);
      if (!group) return;
      // Moving between a point's own shapes (marker and highest-score ring) is not leaving it.
      if (event.relatedTarget && group.contains(event.relatedTarget)) return;
      hide();
    });
    svg.addEventListener("pointerleave", hide);
    svg.addEventListener("pointercancel", hide);
  }

  // Stage 2 of attach: let the legend's composition buttons pick out one type.
  //
  // The pinned type lives on the container as data-pinned-kind, so it survives a redraw (the
  // container stays, only its SVG is replaced). data-highlight-kind is what the stylesheet
  // reads to dim every other type.
  function bindLegend(section, container) {
    var buttons = toArray(section.querySelectorAll("[data-pareto-kind]"));
    // WHY: redraw replaces the SVG but keeps the container and already-bound legend.
    // Share preview state so redraw and the original listeners observe the same hover.

    function sync() {
      var pinned = container.getAttribute("data-pinned-kind");
      var kind = effectiveKind(pinned, container.getAttribute("data-preview-kind"));
      if (kind) container.setAttribute("data-highlight-kind", kind);
      else container.removeAttribute("data-highlight-kind");
      buttons.forEach(function (button) {
        var pressed = button.getAttribute("data-pareto-kind") === pinned;
        button.setAttribute("aria-pressed", pressed ? "true" : "false");
      });
    }

    buttons.forEach(function (button) {
      // A redraw calls attach again; each button is wired once.
      if (button.getAttribute("data-bound") === "true") return;
      button.setAttribute("data-bound", "true");
      var kind = button.getAttribute("data-pareto-kind");
      button.addEventListener("pointerenter", function (event) {
        // WHY mouse only: a touch fires pointerenter with the tap and no pointerleave until the
        // next tap elsewhere, so a touch preview would stay on after the tap that unpins.
        if (event && event.pointerType && event.pointerType !== "mouse") return;
        container.setAttribute("data-preview-kind", kind);
        sync();
      });
      button.addEventListener("pointerleave", function () {
        container.removeAttribute("data-preview-kind");
        sync();
      });
      button.addEventListener("click", function () {
        var pinned = nextPinned(container.getAttribute("data-pinned-kind"), kind);
        if (pinned) container.setAttribute("data-pinned-kind", pinned);
        else container.removeAttribute("data-pinned-kind");
        sync();
      });
    });
    sync();
  }

  // Add the tooltip and the legend highlight to a chart that pareto-chart.js has just drawn.
  //
  // Stages, in order: (1) bind the tooltip to the new SVG, removing the native <title>s it
  // replaces; (2) bind the legend buttons, once per page.
  //
  // Returns false and changes nothing when the page lacks the chart figure or the event API,
  // so the chart keeps its native <title> tooltip as drawn.
  //
  // options: section (the chart's <section>), container (the element holding the SVG), svg
  // (the SVG just drawn), model (from buildChartModel), formatCost, formatScore.
  function attach(options) {
    var section = options.section;
    var svg = options.svg;
    if (!section || typeof section.querySelector !== "function") return false;
    if (!svg || typeof svg.addEventListener !== "function") return false;
    var figure = section.querySelector(".pareto-chart-figure");
    if (!figure) return false;
    // The order renderChart draws in, which is the order data-index counts in.
    var points = options.model.priced.concat(options.model.unpriced);
    bindTooltip(svg, figure, points, options.formatCost, options.formatScore);
    bindLegend(section, options.container);
    return true;
  }

  return {
    tooltipRows: tooltipRows,
    tooltipPosition: tooltipPosition,
    nextPinned: nextPinned,
    effectiveKind: effectiveKind,
    attach: attach,
  };
});

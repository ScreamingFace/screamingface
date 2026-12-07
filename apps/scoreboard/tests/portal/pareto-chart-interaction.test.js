/* Tests for the Pareto chart's instant tooltip and legend highlight
 * (portal/pareto-chart-interaction.js).
 *
 * WHY these exist: the chart used to rely on the browser's own tooltip (an SVG <title>), which
 * appears only after the pointer rests for a second or more. Readers checking which points
 * were fusions waited 2-3 seconds per point. The tests below pin the two replacements: details
 * that appear in the same turn as the pointer event, and legend buttons that dim every other
 * composition type.
 */
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const L = require("../../portal/leaderboard-logic.js");
const C = require("../../portal/pareto-chart.js");
const I = require("../../portal/pareto-chart-interaction.js");

function chartEntry(spec_id, score, cost, frontier, candidate_kind) {
  const entry = { spec_id, score, run_cost_usd: cost, on_pareto_frontier: frontier };
  if (candidate_kind !== undefined) entry.candidate_kind = candidate_kind;
  return entry;
}

const formatScore = (score) => score.toFixed(3);

// --- tooltipRows: what the tooltip says ---------------------------------------------------------

function pointNamed(model, specId) {
  return model.priced.concat(model.unpriced).find((point) => point.specId === specId);
}

test("tooltipRows names the type first, so a fusion is told from a single model at a glance", () => {
  const model = C.buildChartModel([
    chartEntry("solo", 0.9, "1.000000", true, "model"),
    chartEntry("fused", 0.802, "15.888575", false, "fusion"),
  ]);

  const fused = I.tooltipRows(pointNamed(model, "fused"), L.formatCost, formatScore);
  assert.equal(fused.name, "fused");
  assert.deepEqual(fused.rows, [
    ["Type", "Fusion"],
    ["Score", "0.802"],
    ["Cost", "$15.89"],
    ["Pareto", "Not on the frontier"],
  ]);

  const solo = I.tooltipRows(pointNamed(model, "solo"), L.formatCost, formatScore);
  assert.deepEqual(solo.rows[0], ["Type", "Single model"]);
  assert.deepEqual(solo.rows[3], ["Pareto", "On the frontier"]);
});

test("tooltipRows marks the highest score, and only the highest score, with a Rank row", () => {
  const model = C.buildChartModel([
    chartEntry("best", 0.9, "1.000000", true, "model"),
    chartEntry("other", 0.5, "2.000000", false, "fusion"),
  ]);

  const best = I.tooltipRows(pointNamed(model, "best"), L.formatCost, formatScore);
  const other = I.tooltipRows(pointNamed(model, "other"), L.formatCost, formatScore);
  assert.deepEqual(best.rows[best.rows.length - 1], ["Rank", "Highest score"]);
  assert.equal(other.rows.some((row) => row[0] === "Rank"), false);
});

test("tooltipRows never invents a cost or a frontier status for a point with no cost", () => {
  // A point with no reported cost is excluded from the Pareto comparison; calling it "not on
  // the frontier" would state a comparison that never ran.
  const model = C.buildChartModel([
    chartEntry("priced", 0.9, "1.000000", true, "model"),
    chartEntry("no-cost", 0.7, null, false),
  ]);

  const rows = I.tooltipRows(pointNamed(model, "no-cost"), L.formatCost, formatScore).rows;
  assert.deepEqual(rows, [
    ["Type", "Unknown"],
    ["Score", "0.700"],
    ["Cost", "Not reported"],
    ["Pareto", "Excluded, cost not reported"],
  ]);
});

// --- tooltipPosition: the tooltip stays inside the figure --------------------------------------

const HOST = { width: 800, height: 400 };
const SIZE = { width: 200, height: 80 };

test("tooltipPosition sits above and to the right of the marker, clear of it by the gap", () => {
  const position = I.tooltipPosition({ left: 100, right: 110, top: 200, bottom: 210 }, HOST, SIZE);
  assert.deepEqual(position, { left: 118, top: 112 });
});

test("tooltipPosition moves to the marker's left when the right edge would cut it off", () => {
  // 700 + 8 + 200 = 908 is past the 800 px host, so it goes left: 690 - 8 - 200 = 482.
  const position = I.tooltipPosition({ left: 690, right: 700, top: 200, bottom: 210 }, HOST, SIZE);
  assert.equal(position.left, 482);
  assert.ok(position.left + SIZE.width <= HOST.width);
});

test("tooltipPosition moves below the marker when the top edge would cut it off", () => {
  // 30 - 8 - 80 = -58 is above the host, so it goes below: 40 + 8 = 48.
  const position = I.tooltipPosition({ left: 100, right: 110, top: 30, bottom: 40 }, HOST, SIZE);
  assert.equal(position.top, 48);
});

test("tooltipPosition never returns a negative offset on a host narrower than the tooltip", () => {
  const position = I.tooltipPosition(
    { left: 20, right: 30, top: 200, bottom: 210 },
    { width: 150, height: 400 },
    SIZE,
  );
  assert.equal(position.left, 0);
});

// --- legend state --------------------------------------------------------------------------------

test("nextPinned pins the clicked type and clears it on a second click", () => {
  assert.equal(I.nextPinned(null, "fusion"), "fusion");
  assert.equal(I.nextPinned("fusion", "fusion"), null);
  assert.equal(I.nextPinned("fusion", "model"), "model");
});

test("effectiveKind lets a hover preview win over the pinned type, then falls back to it", () => {
  assert.equal(I.effectiveKind("fusion", "model"), "model");
  assert.equal(I.effectiveKind("fusion", null), "fusion");
  assert.equal(I.effectiveKind(null, null), null);
});

// --- the wired page: a minimal DOM standing in for the browser ---------------------------------
//
// The stand-in below is NOT a browser: it implements only the calls pareto-chart.js and
// pareto-chart-interaction.js make (attributes, children, listeners that bubble, the three
// selector forms those files use). It lets these tests drive the REAL render() and attach().

function fakeNode(tag) {
  const node = {
    tag,
    attrs: {},
    children: [],
    parent: null,
    listeners: {},
    style: {},
    hidden: false,
    textContent: "",
    rect: { left: 0, right: 0, top: 0, bottom: 0, width: 0, height: 0 },
    offsetWidth: 200,
    offsetHeight: 80,
    get firstChild() { return this.children[0] || null; },
    appendChild(child) { child.parent = this; this.children.push(child); return child; },
    removeChild(child) {
      this.children.splice(this.children.indexOf(child), 1);
      child.parent = null;
      return child;
    },
    setAttribute(name, value) { this.attrs[name] = String(value); },
    getAttribute(name) { return name in this.attrs ? this.attrs[name] : null; },
    removeAttribute(name) { delete this.attrs[name]; },
    addEventListener(type, handler) {
      (this.listeners[type] = this.listeners[type] || []).push(handler);
    },
    // Runs this node's handlers, then each ancestor's, as a bubbling event does.
    dispatch(type, extra) {
      const event = Object.assign({ type, target: this }, extra || {});
      for (let at = this; at; at = at.parent) {
        (at.listeners[type] || []).forEach((handler) => handler(event));
      }
    },
    matches(selector) {
      if (selector[0] === ".") return (this.attrs.class || "").split(" ").includes(selector.slice(1));
      if (selector[0] === "[") return selector.slice(1, -1) in this.attrs;
      return this.tag === selector;
    },
    closest(selector) {
      for (let at = this; at; at = at.parent) if (at.matches(selector)) return at;
      return null;
    },
    contains(other) {
      for (let at = other; at; at = at.parent) if (at === this) return true;
      return false;
    },
    querySelectorAll(selector) {
      const found = [];
      const walk = (parent) => parent.children.forEach((child) => {
        if (child.matches(selector)) found.push(child);
        walk(child);
      });
      walk(this);
      return found;
    },
    querySelector(selector) { return this.querySelectorAll(selector)[0] || null; },
    getBoundingClientRect() { return this.rect; },
  };
  return node;
}

function withClass(tag, className) {
  const node = fakeNode(tag);
  node.setAttribute("class", className);
  return node;
}

// The chart section as benchmark.html lays it out: a figure holding the scrolling chart
// container and a caption with the three composition buttons.
function fakePage() {
  const section = fakeNode("section");
  const figure = section.appendChild(withClass("figure", "pareto-chart-figure"));
  figure.rect = { left: 0, right: 800, top: 0, bottom: 400, width: 800, height: 400 };
  const scroll = figure.appendChild(withClass("div", "pareto-chart-scroll"));
  const container = scroll.appendChild(fakeNode("div"));
  const caption = figure.appendChild(withClass("figcaption", "pareto-chart-caption"));
  const buttons = {};
  ["model", "fusion", "unknown"].forEach((kind) => {
    const button = caption.appendChild(withClass("button", "pareto-chart-key"));
    button.setAttribute("data-pareto-kind", kind);
    button.setAttribute("aria-pressed", "false");
    buttons[kind] = button;
  });
  return { section, figure, container, buttons };
}

// Both portal files call the bare identifier `document`, so the stand-in is installed on Node's
// global for the call and removed straight after, leaving nothing behind for other test files.
function withFakeDocument(fn) {
  const had = Object.prototype.hasOwnProperty.call(global, "document");
  const previous = global.document;
  global.document = {
    createElementNS: (_ns, tag) => fakeNode(tag),
    createElement: fakeNode,
  };
  try {
    return fn();
  } finally {
    if (had) global.document = previous;
    else delete global.document;
  }
}

const ENTRIES = [
  chartEntry("solo", 0.9, "1.000000", true, "model"),
  chartEntry("fused", 0.802, "15.888575", false, "fusion"),
  chartEntry("mystery", 0.5, "3.000000", false, "pipeline"),
];

function renderPage(page, entries) {
  return C.render({
    section: page.section,
    container: page.container,
    meta: fakeNode("span"),
    entries: entries || ENTRIES,
    formatScore,
    formatCost: L.formatCost,
  });
}

function groupFor(page, kind) {
  return page.container.querySelectorAll(".pareto-chart__point")
    .find((group) => group.getAttribute("data-kind") === kind);
}

function tooltipOf(page) {
  return page.figure.querySelector(".pareto-chart-tooltip");
}

function tooltipText(page) {
  const texts = [];
  const walk = (node) => {
    if (node.textContent) texts.push(node.textContent);
    node.children.forEach(walk);
  };
  walk(tooltipOf(page));
  return texts;
}

test("every drawn point states its composition type and its index as attributes", () => {
  // The stylesheet dims by data-kind and the tooltip finds its data by data-index; a point
  // missing either would stay bright under a highlight or show another point's details.
  withFakeDocument(() => {
    const page = fakePage();
    renderPage(page);
    const groups = page.container.querySelectorAll(".pareto-chart__point");
    assert.deepEqual(
      groups.map((group) => [group.getAttribute("data-index"), group.getAttribute("data-kind")]),
      [["0", "model"], ["1", "fusion"], ["2", "unknown"]],
    );
  });
});

test("pointing at a point shows its details in the same turn, with no timer", () => {
  withFakeDocument(() => {
    const page = fakePage();
    renderPage(page);
    assert.equal(tooltipOf(page).hidden, true);

    // The handler has returned by the next line: nothing was awaited and no timer was run, so
    // a visible tooltip here means the details did not wait on a delay.
    groupFor(page, "fusion").children[0].dispatch("pointerover");

    assert.equal(tooltipOf(page).hidden, false);
    assert.deepEqual(tooltipText(page), [
      "fused", "Type", "Fusion", "Score", "0.802", "Cost", "$15.89", "Pareto", "Not on the frontier",
    ]);
  });
});

test("the tooltip is placed beside the hovered marker, inside the figure", () => {
  withFakeDocument(() => {
    const page = fakePage();
    renderPage(page);
    const group = groupFor(page, "fusion");
    group.rect = { left: 690, right: 700, top: 200, bottom: 210, width: 10, height: 10 };

    group.dispatch("pointerover");

    assert.equal(tooltipOf(page).style.left, "482px");
    assert.equal(tooltipOf(page).style.top, "112px");
  });
});

test("leaving the point hides the tooltip, but moving within the point does not", () => {
  withFakeDocument(() => {
    const page = fakePage();
    renderPage(page);
    const group = groupFor(page, "model");
    const shape = group.children[group.children.length - 1];

    shape.dispatch("pointerover");
    // The highest-score point has two shapes (ring and marker); crossing between them is not
    // leaving the point, so the details must not flicker off.
    shape.dispatch("pointerout", { relatedTarget: group.children[0] });
    assert.equal(tooltipOf(page).hidden, false);

    shape.dispatch("pointerout", { relatedTarget: null });
    assert.equal(tooltipOf(page).hidden, true);
  });
});

test("the native <title> is removed once the instant tooltip is attached", () => {
  // Left in place, the browser would show its own delayed tooltip on top of the instant one.
  withFakeDocument(() => {
    const page = fakePage();
    renderPage(page);
    assert.equal(page.container.querySelectorAll("title").length, 0);
  });
});

test("a page without the chart figure keeps the native <title> as its tooltip", () => {
  // attach() must change nothing when it cannot show its own tooltip, or a reader would be
  // left with no point details at all.
  withFakeDocument(() => {
    const section = fakeNode("section");
    const container = section.appendChild(fakeNode("div"));
    C.render({
      section,
      container,
      meta: fakeNode("span"),
      entries: ENTRIES,
      formatScore,
      formatCost: L.formatCost,
    });
    assert.equal(container.querySelectorAll("title").length, ENTRIES.length);
  });
});

test("pointing at a legend type previews it, and leaving clears the preview", () => {
  withFakeDocument(() => {
    const page = fakePage();
    renderPage(page);

    page.buttons.fusion.dispatch("pointerenter", { pointerType: "mouse" });
    assert.equal(page.container.getAttribute("data-highlight-kind"), "fusion");
    // A preview is not a pin: the button must not read as pressed.
    assert.equal(page.buttons.fusion.getAttribute("aria-pressed"), "false");

    page.buttons.fusion.dispatch("pointerleave");
    assert.equal(page.container.getAttribute("data-highlight-kind"), null);
  });
});

test("clicking a legend type pins it, and a second click clears it", () => {
  withFakeDocument(() => {
    const page = fakePage();
    renderPage(page);

    page.buttons.fusion.dispatch("click");
    assert.equal(page.container.getAttribute("data-highlight-kind"), "fusion");
    assert.equal(page.buttons.fusion.getAttribute("aria-pressed"), "true");
    assert.equal(page.buttons.model.getAttribute("aria-pressed"), "false");

    page.buttons.model.dispatch("click");
    assert.equal(page.container.getAttribute("data-highlight-kind"), "model");
    assert.equal(page.buttons.fusion.getAttribute("aria-pressed"), "false");
    assert.equal(page.buttons.model.getAttribute("aria-pressed"), "true");

    page.buttons.model.dispatch("click");
    assert.equal(page.container.getAttribute("data-highlight-kind"), null);
    assert.equal(page.buttons.model.getAttribute("aria-pressed"), "false");
  });
});

test("a preview wins over the pinned type and hands back to it on leave", () => {
  withFakeDocument(() => {
    const page = fakePage();
    renderPage(page);

    page.buttons.fusion.dispatch("click");
    page.buttons.model.dispatch("pointerenter", { pointerType: "mouse" });
    assert.equal(page.container.getAttribute("data-highlight-kind"), "model");

    page.buttons.model.dispatch("pointerleave");
    assert.equal(page.container.getAttribute("data-highlight-kind"), "fusion");
  });
});

test("a touch does not start a preview, so the tap that unpins leaves nothing dimmed", () => {
  // A touch fires pointerenter with the tap and no pointerleave until the next tap elsewhere.
  withFakeDocument(() => {
    const page = fakePage();
    renderPage(page);

    page.buttons.fusion.dispatch("pointerenter", { pointerType: "touch" });
    page.buttons.fusion.dispatch("click");
    page.buttons.fusion.dispatch("pointerenter", { pointerType: "touch" });
    page.buttons.fusion.dispatch("click");

    assert.equal(page.container.getAttribute("data-highlight-kind"), null);
  });
});

test("a redraw keeps the pinned type and does not wire the legend buttons twice", () => {
  // Switching revision redraws the chart into the same container. A second set of click
  // handlers would pin and unpin in one click, so the highlight could never be set again.
  withFakeDocument(() => {
    const page = fakePage();
    renderPage(page);
    page.buttons.fusion.dispatch("click");

    page.container.children.length = 0;
    renderPage(page);

    assert.equal(page.container.getAttribute("data-highlight-kind"), "fusion");
    assert.equal(page.buttons.fusion.listeners.click.length, 1);
    assert.equal(page.figure.querySelectorAll(".pareto-chart-tooltip").length, 1);

    page.buttons.fusion.dispatch("click");
    assert.equal(page.container.getAttribute("data-highlight-kind"), null);
  });
});

test("a cost n/a point shows its own details, not those of a priced point", () => {
  // Cost n/a points are drawn after every priced point, so their index starts at the number of
  // priced points. An index that restarted at 0 would show the first priced point's name,
  // score and cost on a submission that never reported a cost.
  withFakeDocument(() => {
    const page = fakePage();
    renderPage(page, ENTRIES.concat([chartEntry("no-cost", 0.7, null, false, "fusion")]));
    const groups = page.container.querySelectorAll(".pareto-chart__point");
    const unpriced = groups[groups.length - 1];
    assert.equal(unpriced.getAttribute("data-index"), "3");

    unpriced.dispatch("pointerover");

    const text = tooltipText(page);
    assert.equal(text[0], "no-cost");
    assert.ok(text.includes("Not reported"));
    assert.ok(text.includes("Excluded, cost not reported"));
  });
});

test("the pointer leaving the chart, or a cancelled touch, hides the tooltip", () => {
  // Neither event passes through a point's own pointerout: a touch that turns into a scroll is
  // cancelled, and a fast pointer can leave the chart without a pointerout on the point. A
  // tooltip left up would then describe a point nobody is pointing at.
  ["pointerleave", "pointercancel"].forEach((type) => {
    withFakeDocument(() => {
      const page = fakePage();
      renderPage(page);
      groupFor(page, "fusion").dispatch("pointerover");
      assert.equal(tooltipOf(page).hidden, false);

      page.container.querySelector("svg").dispatch(type);

      assert.equal(tooltipOf(page).hidden, true, type);
    });
  });
});

test("a redraw hides a tooltip that was showing", () => {
  // Switching revision replaces every point. The tooltip element is reused, so one left
  // visible would keep showing a point of the chart that is gone.
  withFakeDocument(() => {
    const page = fakePage();
    renderPage(page);
    groupFor(page, "fusion").dispatch("pointerover");
    assert.equal(tooltipOf(page).hidden, false);

    renderPage(page);

    assert.equal(tooltipOf(page).hidden, true);
  });
});

test("a submission name that looks like markup is shown as text, never built into elements", () => {
  // Names are community input shown on a public page. Written as HTML, this name would add an
  // <img> whose error handler runs script for every visitor who points at the point.
  const hostile = "<img src=x onerror=1>";
  withFakeDocument(() => {
    const page = fakePage();
    renderPage(page, [
      chartEntry("solo", 0.9, "1.000000", true, "model"),
      chartEntry(hostile, 0.8, "2.000000", false, "fusion"),
    ]);

    groupFor(page, "fusion").dispatch("pointerover");

    const name = tooltipOf(page).children[0];
    assert.equal(name.textContent, hostile);
    assert.equal(name.children.length, 0);
    assert.equal(tooltipOf(page).querySelectorAll("img").length, 0);
  });
});

test("the tooltip still attaches when the chart script loads before the interaction script", () => {
  // In the browser each script finds the other through a global. If the chart script read that
  // global once, at load, swapping the two script tags would turn the tooltip and the legend
  // off for good with nothing reported. This loads the two files in that wrong order.
  const portal = path.join(__dirname, "..", "..", "portal");
  const context = {
    document: { createElementNS: (_ns, tag) => fakeNode(tag), createElement: fakeNode },
  };
  context.self = context;
  vm.createContext(context);
  ["leaderboard-logic.js", "pareto-chart.js", "pareto-chart-interaction.js"].forEach((file) => {
    vm.runInContext(fs.readFileSync(path.join(portal, file), "utf8"), context, { filename: file });
  });

  const page = fakePage();
  context.SFParetoChart.render({
    section: page.section,
    container: page.container,
    meta: fakeNode("span"),
    entries: ENTRIES,
    formatScore,
    formatCost: L.formatCost,
  });

  // attach ran: it is the only code that removes the native <title> and adds the tooltip.
  assert.equal(page.container.querySelectorAll("title").length, 0);
  assert.ok(tooltipOf(page));
});

test("tooltipPosition keeps a tall tooltip inside the figure when neither side fits", () => {
  // A wrapped submission name can fit in the figure but not above or below its marker.
  // Fractional figure heights must not round the tooltip's bottom outside the figure.
  [300, 300.75].forEach((height) => {
    const host = { width: 343, height };
    const size = { width: 220, height: 220 };
    const position = I.tooltipPosition(
      { left: 30, right: 40, top: 110, bottom: 120 }, host, size,
    );

    assert.ok(position.top >= 0);
    assert.ok(position.top + size.height <= host.height, `figure height ${height}`);
  });
});

test("hovering a wrapped submission name keeps the measured tooltip within its figure", () => {
  withFakeDocument(() => {
    const page = fakePage();
    page.figure.rect = { left: 16, right: 359, top: 100, bottom: 400.75, width: 343, height: 300.75 };
    const name = "long-fusion-".repeat(20);
    renderPage(page, [
      chartEntry(name, 0, "1", true, "fusion"),
      chartEntry("normal", 1, "4", true, "model"),
    ]);
    const group = groupFor(page, "fusion");
    group.rect = { left: 46, right: 56, top: 210, bottom: 220, width: 10, height: 10 };
    const tooltip = tooltipOf(page);
    tooltip.offsetWidth = 220;
    tooltip.offsetHeight = 220;

    group.dispatch("pointerover");

    assert.equal(tooltip.hidden, false);
    assert.equal(tooltipText(page)[0], name);
    const top = Number.parseFloat(tooltip.style.top);
    assert.ok(top >= 0);
    assert.ok(top + tooltip.offsetHeight <= page.figure.rect.height);
  });
});

test("tooltip containment accounts for the figure border and fractional rendered height", () => {
  [
    { hostHeight: 407.4140625, tooltipHeight: 233.1484375 },
    { hostHeight: 400.1, tooltipHeight: 220.49 },
  ].forEach(({ hostHeight, tooltipHeight }) => {
    withFakeDocument(() => {
      const page = fakePage();
      page.figure.clientTop = 1;
      page.figure.rect = { left: 16, right: 359, top: 100, bottom: 100 + hostHeight, width: 343, height: hostHeight };
      renderPage(page);
      const group = groupFor(page, "fusion");
      group.rect = { left: 46, right: 56, top: 300, bottom: 310, width: 10, height: 10 };
      const tooltip = tooltipOf(page);
      tooltip.offsetHeight = Math.round(tooltipHeight);
      tooltip.rect.height = tooltipHeight;

      group.dispatch("pointerover");

      // CSS top starts inside the figure's border; offsetHeight rounds away fractions.
      const bottom = page.figure.clientTop + Number.parseFloat(tooltip.style.top) + tooltipHeight;
      assert.ok(bottom <= hostHeight, `tooltip bottom ${bottom}, figure height ${hostHeight}`);
    });
  });
});

for (const pinned of [null, "model"]) {
  test(`redraw preserves Fusion hover until leave with ${pinned || "nothing"} pinned`, () => {
    withFakeDocument(() => {
      const page = fakePage();
      renderPage(page);
      if (pinned) page.buttons[pinned].dispatch("click");
      page.buttons.fusion.dispatch("pointerenter", { pointerType: "mouse" });

      // INVARIANT: redraw does not imply pointerleave; the same legend remains under the mouse.
      for (let redraw = 0; redraw < 3; redraw += 1) {
        renderPage(page);
        assert.equal(page.container.getAttribute("data-highlight-kind"), "fusion");
        assert.equal(page.container.getAttribute("data-pinned-kind"), pinned);
        assert.equal(page.buttons.model.getAttribute("aria-pressed"), pinned ? "true" : "false");
        assert.equal(page.buttons.fusion.getAttribute("aria-pressed"), "false");
      }

      page.buttons.fusion.dispatch("pointerleave");
      assert.equal(page.container.getAttribute("data-highlight-kind"), pinned);
      renderPage(page);
      assert.equal(page.container.getAttribute("data-highlight-kind"), pinned);
      for (const event of ["pointerenter", "pointerleave", "click"]) {
        assert.equal(page.buttons.fusion.listeners[event].length, 1);
      }

      page.buttons.fusion.dispatch("click");
      assert.equal(page.container.getAttribute("data-highlight-kind"), "fusion");
      page.buttons.fusion.dispatch("click");
      assert.equal(page.container.getAttribute("data-highlight-kind"), null);
    });
  });
}

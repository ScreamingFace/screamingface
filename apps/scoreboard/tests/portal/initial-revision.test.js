/* Initial HTML and later API responses must describe the same revision. */
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const PORTAL = path.join(__dirname, "../../portal");
const ORIGIN = "https://board.test";
const LATEST = "a41c09e2aaaaaaaa";
const PREVIOUS = "32a91cf1e087f719";

function makeNode(tag) {
  const node = {
    tag,
    children: [],
    attrs: {},
    style: {},
    className: "",
    hidden: false,
    textContent: "",
    value: "",
    parentNode: null,
    previousElementSibling: null,
    classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
    get firstChild() {
      return this.children[0] || null;
    },
    appendChild(child) {
      if (child.tag === "#fragment") {
        child.children.slice().forEach((grandchild) => this.appendChild(grandchild));
        child.children = [];
        return child;
      }
      this.children.push(child);
      child.parentNode = this;
      return child;
    },
    insertBefore(child, ref) {
      const at = this.children.indexOf(ref);
      this.children.splice(at < 0 ? this.children.length : at, 0, child);
      child.parentNode = this;
      return child;
    },
    removeChild(child) {
      this.children.splice(this.children.indexOf(child), 1);
      return child;
    },
    setAttribute(name, value) {
      this.attrs[name] = String(value);
    },
    getAttribute(name) {
      return name in this.attrs ? this.attrs[name] : null;
    },
    removeAttribute(name) {
      delete this.attrs[name];
    },
    addEventListener() {},
    focus() {},
    querySelector: () => null,
    querySelectorAll: () => [],
  };
  return node;
}

function entry(spec_id, score) {
  return {
    rank: 1,
    spec_id,
    score,
    run_cost_usd: "1.000000",
    on_pareto_frontier: false,
    submitted_at: "2026-10-06T12:00:00Z",
    authors: ["alice"],
    ran_with_providers: ["openai"],
    latest_submission_id: "11111111-1111-1111-1111-111111111111",
  };
}

function board(entries, revision = LATEST, baselines = []) {
  return { benchmark: { id: "hle", display_name: "HLE", description: "", revision, visibility: "public" }, entries, baselines };
}

const REVISIONS = {
  benchmark_id: "hle",
  revisions: [
    {
      revision: LATEST,
      first_seen_at: "2026-11-17T12:00:00Z",
      first_seen_inferred: false,
      until: null,
      case_count: 100,
      case_count_inferred: false,
      result_count: 3,
      current: true,
    },
    {
      revision: PREVIOUS,
      first_seen_at: "2026-10-09T09:00:00Z",
      first_seen_inferred: false,
      until: "2026-11-17T12:00:00Z",
      case_count: 100,
      case_count_inferred: false,
      result_count: 1,
      current: false,
    },
  ],
};

const OPEN_FRONTIER = { frontier_available: true, open_share: 0.5, open_count: 1, closed_count: 1 };
const NO_FRONTIER = { frontier_available: false };

const LATEST_BOARD = "/v1/leaderboard/hle?top=50";
const PREVIOUS_BOARD = "/v1/leaderboard/hle?top=50&revision=" + PREVIOUS;
const LATEST_FRONTIER = "/v1/leaderboard/hle/frontier";
const PREVIOUS_FRONTIER = "/v1/leaderboard/hle/frontier?revision=" + PREVIOUS;
const LIST = "/v1/leaderboard/hle/revisions";

const tick = () => new Promise((resolve) => setTimeout(resolve, 5));

// Opens benchmark.html?id=hle with every board, frontier and revision-list answer held until
// `answer(path, body)` releases it.
function openPage(search, initialRevision = PREVIOUS) {
  const query = search || "?id=hle";
  const ids = {};
  const byId = (id) => {
    if (!ids[id]) {
      ids[id] = makeNode("div");
      ids[id].id = id;
    }
    return ids[id];
  };
  const crumbNav = makeNode("nav");
  crumbNav.previousElementSibling = makeNode("span");
  crumbNav.appendChild(byId("crumb-benchmark"));
  byId("leaderboard-wrap").hidden = true;
  byId("revision-selector").hidden = true;
  byId("revision-select").hidden = true;

  const requested = new URLSearchParams(query).get("revision");
  const initialKey = LATEST_BOARD + (requested ? "&revision=" + encodeURIComponent(requested) : "");
  byId("portal-data").textContent = JSON.stringify({
    [initialKey]: board([entry("initial-row", 0.4)], initialRevision),
  });
  const requests = [];
  const waiting = {};
  const location = {
    href: ORIGIN + "/benchmark.html" + query,
    pathname: "/benchmark.html",
    search: query,
    hash: "",
    protocol: "https:",
    origin: ORIGIN,
  };
  const context = {
    URL,
    URLSearchParams,
    Promise,
    JSON,
    Math,
    Number,
    setTimeout,
    navigator: {},
    console: { log() {}, warn() {}, error() {} },
    SFParetoChart: { render() {} },
    history: {
      replaceState(_state, _title, url) {
        const next = new URL(url, location.href);
        location.search = next.search;
        location.href = next.href;
      },
    },
    document: {
      readyState: "complete",
      title: "",
      createElement: makeNode,
      createElementNS: (_ns, tag) => makeNode(tag),
      createDocumentFragment: () => makeNode("#fragment"),
      createTextNode: (text) => ({ textContent: String(text) }),
      getElementById: byId,
      querySelector: () => null,
      querySelectorAll: () => [],
      addEventListener() {},
    },
    fetch: (url) => {
      const key = url.replace(ORIGIN, "");
      requests.push(key);
      if (key === "/v1/benchmarks") {
        return Promise.resolve({ ok: true, status: 200, text: async () => '{"benchmarks":[]}' });
      }
      return new Promise((resolve) => {
        (waiting[key] = waiting[key] || []).push(resolve);
      });
    },
    location,
  };
  context.window = context;
  context.self = context;
  vm.createContext(context);
  for (const file of ["leaderboard-logic.js", "main.js", "revision-selector.js", "external-results.js", "run-menu.js", "benchmark.js"]) {
    vm.runInContext(fs.readFileSync(path.join(PORTAL, file), "utf8"), context, { filename: file });
  }

  async function answer(key, body) {
    for (let i = 0; i < 40 && !(waiting[key] && waiting[key].length); i++) await tick();
    assert.ok(waiting[key] && waiting[key].length, "the page asked for " + key);
    waiting[key].shift()({ ok: true, status: 200, text: async () => JSON.stringify(body) });
    await tick();
  }

  async function fail(key, status) {
    for (let i = 0; i < 40 && !(waiting[key] && waiting[key].length); i++) await tick();
    assert.ok(waiting[key] && waiting[key].length, "the page asked for " + key);
    waiting[key].shift()({ ok: false, status, text: async () => "" });
    await tick();
  }

  // The reader picks a revision in the dropdown.
  function choose(revision) {
    const select = byId("revision-select");
    select.value = revision;
    select.onchange();
  }

  return { ids, answer, fail, choose, location, requests };
}

const PINNED_LATEST_BOARD = LATEST_BOARD + "&revision=" + LATEST;
const PINNED_LATEST_FRONTIER = LATEST_FRONTIER + "?revision=" + LATEST;

test("a bump after HTML generation refreshes the table to the selected revision", async () => {
  const page = openPage();
  await tick();
  assert.equal(page.ids["summary-best"].textContent, "0.4");
  await page.answer(LIST, REVISIONS);
  assert.equal(page.ids["revision-select"].value, LATEST);
  assert.equal(page.ids["leaderboard-wrap"].hidden, true);
  await page.answer(PINNED_LATEST_BOARD, board([entry("new-row", 0.9)]));
  await page.answer(PINNED_LATEST_FRONTIER, OPEN_FRONTIER);
  assert.equal(page.ids["summary-best"].textContent, "0.9");
  assert.equal(page.ids["leaderboard-wrap"].hidden, false);
  // The earlier frontier can finish last without overwriting the reconciled revision.
  await page.answer(PREVIOUS_FRONTIER, NO_FRONTIER);
  assert.equal(page.ids["summary-frontier-card"].hidden, false);
  assert.equal(page.requests.filter(p => p === LATEST_BOARD).length, 0);
  assert.equal(page.requests.filter(p => p === PINNED_LATEST_BOARD).length, 1);
});

test("an unchanged Latest uses the initial table once and pins its frontier", async () => {
  const page = openPage(undefined, LATEST);
  await page.answer(LIST, REVISIONS);
  await page.answer(PINNED_LATEST_FRONTIER, OPEN_FRONTIER);
  assert.equal(page.ids["summary-best"].textContent, "0.4");
  assert.equal(page.requests.filter(p => p.startsWith(LATEST_BOARD)).length, 0);
  assert.equal(page.ids["revision-select"].value, LATEST);
});

test("an explicit older revision keeps its initial rows after a bump", async () => {
  const page = openPage("?id=hle&revision=" + PREVIOUS);
  await page.answer(LIST, REVISIONS);
  await page.answer(PREVIOUS_FRONTIER, OPEN_FRONTIER);
  assert.equal(page.ids["summary-best"].textContent, "0.4");
  assert.equal(page.ids["revision-select"].value, PREVIOUS);
  assert.equal(page.requests.filter(p => p.startsWith(LATEST_BOARD)).length, 0);
});

test("a failed revision list cannot mix the initial table with Latest's frontier", async () => {
  const page = openPage();
  await page.fail(LIST, 503);
  await page.answer(PREVIOUS_FRONTIER, OPEN_FRONTIER);
  assert.equal(page.ids["summary-best"].textContent, "0.4");
  assert.equal(page.requests.filter(p => p === LATEST_FRONTIER).length, 0);
});

test("a user choice supersedes a pending automatic revision refresh", async () => {
  const page = openPage();
  await page.answer(LIST, REVISIONS);
  page.choose(PREVIOUS);
  await page.answer(PREVIOUS_BOARD, board([entry("chosen-row", 0.7)], PREVIOUS));
  await page.answer(PINNED_LATEST_BOARD, board([entry("late-row", 0.9)]));
  await page.answer(PINNED_LATEST_FRONTIER, OPEN_FRONTIER);
  assert.equal(page.ids["summary-best"].textContent, "0.7");
  assert.equal(page.ids["revision-select"].value, PREVIOUS);
  assert.equal(new URLSearchParams(page.location.search).get("revision"), PREVIOUS);
});

test("unversioned initial rows never read a newly registered frontier", async () => {
  const page = openPage(undefined, null);
  await page.fail(LIST, 503);
  assert.equal(page.ids["summary-best"].textContent, "0.4");
  assert.equal(page.requests.filter(p => p.startsWith(LATEST_FRONTIER)).length, 0);
});

test("first registration refreshes unversioned initial rows with a pinned frontier", async () => {
  const page = openPage(undefined, null);
  await page.answer(LIST, { revisions: [REVISIONS.revisions[0]] });
  await page.answer(PINNED_LATEST_BOARD, board([entry("registered-row", 0.9)]));
  await page.answer(PINNED_LATEST_FRONTIER, OPEN_FRONTIER);
  assert.equal(page.ids["summary-best"].textContent, "0.9");
  assert.equal(page.requests.filter(p => p === LATEST_FRONTIER).length, 0);
});

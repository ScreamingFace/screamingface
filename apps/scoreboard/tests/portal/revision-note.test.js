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
function openPage(search, initialRevision) {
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
  if (initialRevision !== undefined) byId("portal-data").textContent = JSON.stringify({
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

// OME-2001: explanations describe the board actually loaded, never a pending selection.
function withRevisionNotes(latestNote, previousNote) {
  return { ...REVISIONS, revisions: REVISIONS.revisions.map((row, i) => ({
    ...row, note: i === 0 ? latestNote : previousNote,
  })) };
}

for (const listFirst of [true, false]) {
  test(`revision explanation appears after both reads, list first=${listFirst}`, async () => {
    const page = openPage();
    const list = () => page.answer(LIST, withRevisionNotes("New grading.", "Old grading."));
    const results = () => page.answer(LATEST_BOARD, board([]));
    if (listFirst) { await list(); await results(); } else { await results(); await list(); }
    assert.equal(page.ids["revision-change-note"].textContent, "What changed: New grading.");
    assert.equal(page.ids["revision-change-note"].hidden, false);
    page.choose(PREVIOUS);
    assert.equal(page.ids["revision-change-note"].hidden, true);
    await page.answer(PREVIOUS_BOARD, board([], PREVIOUS));
    assert.equal(page.ids["revision-change-note"].textContent, "What changed: Old grading.");
    assert.equal(page.ids["revision-change-note"].hidden, false);
  });
}

test("late board response cannot replace the selected revision's explanation", async () => {
  const page = openPage();
  await page.answer(LIST, withRevisionNotes("New grading.", "Old grading."));
  page.choose(PREVIOUS);
  await page.answer(PREVIOUS_BOARD, board([], PREVIOUS));
  await page.answer(LATEST_BOARD, board([]));
  assert.equal(page.ids["revision-change-note"].textContent, "What changed: Old grading.");
});

for (const missing of [null, "", "  ", 42, {}]) {
  test(`a revision without a text note clears its predecessor: ${JSON.stringify(missing)}`, async () => {
    const page = openPage();
    await page.answer(LIST, withRevisionNotes("New grading.", missing));
    await page.answer(LATEST_BOARD, board([]));
    page.choose(PREVIOUS);
    await page.answer(PREVIOUS_BOARD, board([], PREVIOUS));
    assert.equal(page.ids["revision-change-note"].hidden, true);
    assert.equal(page.ids["revision-change-note"].textContent, "");
  });
}

test("notes are plain text and cannot introduce HTML", async () => {
  const page = openPage();
  const note = '<img src=x onerror="alert(1)">';
  await page.answer(LIST, withRevisionNotes(note, null));
  await page.answer(LATEST_BOARD, board([]));
  assert.equal(page.ids["revision-change-note"].textContent, "What changed: " + note);
  assert.deepEqual(page.ids["revision-change-note"].children, []);
});

test("failed board load does not retain the old explanation", async () => {
  const page = openPage();
  await page.answer(LIST, withRevisionNotes("New grading.", "Old grading."));
  await page.answer(LATEST_BOARD, board([]));
  page.choose(PREVIOUS);
  await page.fail(PREVIOUS_BOARD, 500);
  assert.equal(page.ids["revision-change-note"].hidden, true);
  assert.equal(page.ids["revision-change-note"].textContent, "");
});

test("a board revision absent from the list does not borrow Latest's note", async () => {
  const page = openPage();
  await page.answer(LIST, withRevisionNotes("New grading.", "Old grading."));
  await page.answer(LATEST_BOARD, board([], "cccccccccccccccc"));
  assert.equal(page.ids["revision-change-note"].hidden, true);
});

// OME-2001: enhancing initial HTML must keep its explanation until replacing that board.
test("initial explanation survives an unavailable revision list", async () => {
  const page = openPage(undefined, PREVIOUS);
  const note = makeNode("p");
  note.textContent = "What changed: Earlier grading.";
  page.ids["revision-change-note"] = note;
  await page.fail(LIST, 503);
  assert.equal(note.textContent, "What changed: Earlier grading.");
  assert.equal(note.hidden, false);
});

test("a revision bump clears the initial explanation until refreshed results arrive", async () => {
  const page = openPage(undefined, PREVIOUS);
  const note = makeNode("p");
  note.textContent = "What changed: Earlier grading.";
  page.ids["revision-change-note"] = note;
  await page.answer(LIST, { revisions: REVISIONS.revisions.map(row => ({
    ...row, note: row.current ? "New grading." : "Earlier grading.",
  })) });
  assert.equal(note.hidden, true);
  assert.equal(note.textContent, "");
  await page.answer(PINNED_LATEST_BOARD, board([]));
  assert.equal(note.textContent, "What changed: New grading.");
  assert.equal(note.hidden, false);
});

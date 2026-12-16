/* Tests for the benchmark page's overview (OME-2159).
 *
 * Runs on Node's built-in runner; NAMED EXPLICITLY in the scoreboard card gate list and in
 * scoreboard-tests.yml (OME-798). A dedicated file because the append-only gate cannot parse a
 * .js edit to prove it is additive.
 *
 * A benchmark description is one paragraph of up to ~2,500 characters, and readers skip it. A
 * benchmark that publishes an overview shows one summary sentence, a strip of facts and one fold
 * per topic instead. Two layers are pinned here: the rule that turns the API's benchmark into what
 * the page shows (overviewModel in leaderboard-logic.js) and the drawing of it (renderOverview and
 * showBenchmarkText in benchmark.js, loaded for real with the real main.js into a `vm` context
 * behind a fake DOM).
 *
 * INVARIANT: a benchmark with no usable overview shows its description exactly as before.
 * INVARIANT: every value reaches the page as text, and an address becomes a link only after the
 * portal's own http(s) check.
 */
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const PORTAL = path.join(__dirname, "..", "..", "portal");
const L = require("../../portal/leaderboard-logic.js");

// The shape /v1/leaderboard serves for EnigmaEval, shortened to two sections.
function enigmaEval() {
  return {
    id: "enigmaeval",
    description: "The long paragraph the page printed before.",
    case_count: 1161,
    dataset_url: "https://huggingface.co/datasets/example/enigmaeval",
    provenance: {
      paper_url: "https://arxiv.org/abs/2502.08859",
      harness_url: null,
      homepage_url: "https://example.org/enigmaeval",
    },
    overview: {
      summary: "Puzzle-hunt puzzles with no stated instructions.",
      caveat: "Not comparable to the paper: its numbers are on the first release.",
      facts: [
        { label: "Graded by", value: "code, exact match" },
        { label: "Attempts", value: "1 per Case" },
      ],
      sections: [
        { title: "What it tests", points: ["Long puzzles.", "Most come with pictures."] },
        { title: "Licences", points: ["Ring Toss states no licence."] },
      ],
      answer_format: {
        sentence: "Answer format: end the reply with the answer in tags.",
        accepted: ["<answer>sun</answer>"],
        rejected: ["SUN", "The answer is sun."],
      },
      canary: "enigmaeval:6h1k:26b5c67b",
    },
  };
}

// Stand-in for the portal's link check (httpUrlOrNull in main.js): accepts https addresses only.
// The page-wiring tests below use the real one.
function httpsOnly(value) {
  return typeof value === "string" && value.indexOf("https://") === 0 ? value : null;
}

// ---- the rule ----------------------------------------------------------------------------------

test("a benchmark with no overview has no model, so the page keeps the plain description", () => {
  const benchmark = enigmaEval();
  delete benchmark.overview;
  assert.equal(L.overviewModel(benchmark, httpsOnly), null);
  assert.equal(L.overviewModel({ overview: null }, httpsOnly), null);
});

test("an overview with no summary or no usable section is ignored whole, never drawn half", () => {
  // WHY: the summary replaces the description. A page with the summary and nothing under it, or
  // folds under no summary, would show less than the paragraph it replaced.
  const noSummary = enigmaEval();
  noSummary.overview.summary = "  ";
  assert.equal(L.overviewModel(noSummary, httpsOnly), null);

  const noSections = enigmaEval();
  noSections.overview.sections = [{ title: "Empty", points: [] }, { points: ["No title."] }];
  assert.equal(L.overviewModel(noSections, httpsOnly), null);
});

test("the Cases fact comes first and is read from the benchmark, not from the overview text", () => {
  // WHY: the count belongs to the revision on screen. Written into the overview by hand it went
  // stale once already (1,158 on the page while 1,161 were served).
  const model = L.overviewModel(enigmaEval(), httpsOnly);
  assert.deepEqual(model.facts, [
    { label: "Cases", value: "1,161" },
    { label: "Graded by", value: "code, exact match" },
    { label: "Attempts", value: "1 per Case" },
  ]);
});

test("on an older revision the Cases fact follows that revision's count", () => {
  // WHY: the overview text is the same for every revision, so the count is the one number that
  // must come from the revision on screen. EnigmaEval still lists a revision with 1,158 Cases.
  const older = enigmaEval();
  older.case_count = 1158;
  const model = L.overviewModel(older, httpsOnly);
  assert.deepEqual(model.facts[0], { label: "Cases", value: "1,158" });
  assert.equal(/\d/.test(model.summary), false);
});

test("folds are the sections in order, then Answer format, then Sources", () => {
  const model = L.overviewModel(enigmaEval(), httpsOnly);
  assert.deepEqual(
    model.folds.map((fold) => [fold.title, fold.hint]),
    [
      ["What it tests", "2 points"],
      ["Licences", "1 point"],
      ["Answer format", "3 examples"],
      ["Sources", "3 links"],
    ]
  );
  assert.equal(model.summary, "Puzzle-hunt puzzles with no stated instructions.");
  assert.equal(model.caveat, "Not comparable to the paper: its numbers are on the first release.");
  assert.equal(model.canary, "enigmaeval:6h1k:26b5c67b");
});

test("the answer format drops the lead-in its fold title already says and marks each reply", () => {
  const answer = L.overviewModel(enigmaEval(), httpsOnly).folds[2];
  assert.equal(answer.lead, "End the reply with the answer in tags.");
  assert.deepEqual(answer.examples, [
    { reply: "<answer>sun</answer>", counts: true },
    { reply: "SUN", counts: false },
    { reply: "The answer is sun.", counts: false },
  ]);
});

test("a judge-graded answer format shows its sentence and says it has no example replies", () => {
  // WHY: no test has paid a judge to grade a quoted reply, so none is claimed.
  const benchmark = enigmaEval();
  benchmark.overview.answer_format = { sentence: "No fixed format.", accepted: [], rejected: null };
  const answer = L.overviewModel(benchmark, httpsOnly).folds[2];
  assert.equal(answer.lead, "No fixed format.");
  assert.equal(answer.hint, "no example replies");
  assert.deepEqual(answer.examples, []);
});

test("a link the portal's check refuses is left out, and no links means no Sources fold", () => {
  const benchmark = enigmaEval();
  benchmark.provenance.paper_url = "javascript:alert(1)";
  const sources = L.overviewModel(benchmark, httpsOnly).folds[3];
  assert.deepEqual(
    sources.links.map((link) => link.label),
    ["Website", "Dataset"]
  );
  assert.equal(sources.hint, "2 links");

  benchmark.provenance = null;
  benchmark.dataset_url = null;
  const titles = L.overviewModel(benchmark, httpsOnly).folds.map((fold) => fold.title);
  assert.equal(titles.includes("Sources"), false);
});

test("optional parts the API serves as null are simply not shown", () => {
  const benchmark = enigmaEval();
  Object.assign(benchmark.overview, { caveat: null, facts: null, answer_format: null, canary: null });
  benchmark.case_count = 0;
  const model = L.overviewModel(benchmark, httpsOnly);
  assert.equal(model.caveat, null);
  assert.equal(model.canary, null);
  assert.deepEqual(model.facts, []);
  assert.deepEqual(
    model.folds.map((fold) => fold.title),
    ["What it tests", "Licences", "Sources"]
  );
});

// ---- the page wiring ---------------------------------------------------------------------------

// A node with just enough DOM for the overview: children, text, a class list and attributes.
// Setting innerHTML throws, so a renderer that wrote markup would fail here.
function makeNode(tag) {
  const classes = new Set();
  const node = {
    tag,
    hidden: false,
    className: "",
    textContent: "",
    attrs: {},
    children: [],
    classes,
    classList: {
      add: (name) => classes.add(name),
      remove: (name) => classes.delete(name),
      contains: (name) => classes.has(name),
    },
    get firstChild() {
      return this.children[0] || null;
    },
    appendChild(child) {
      this.children.push(child);
      return child;
    },
    removeChild(child) {
      this.children.splice(this.children.indexOf(child), 1);
    },
    setAttribute(name, value) {
      this.attrs[name] = String(value);
    },
  };
  Object.defineProperty(node, "innerHTML", {
    set() {
      throw new Error("the overview must be written as text, never as markup");
    },
  });
  return node;
}

// Every node under `root`, depth first.
function walk(root) {
  return root.children.reduce((found, child) => found.concat([child], walk(child)), []);
}

function withClass(root, className) {
  return walk(root).filter((node) => node.className.split(" ").includes(className));
}

// Loads the real main.js and benchmark.js. The document says it is still loading, so neither
// page's start-up runs and no fetch is needed.
function loadPage(logic = L) {
  const window = { SFLeaderboardLogic: logic, SFRunMenu: { close() {} }, addEventListener() {} };
  const document = {
    readyState: "loading",
    createElement: makeNode,
    getElementById: () => null,
    addEventListener() {},
  };
  const context = { window, document, URL };
  for (const file of ["main.js", "benchmark.js"]) {
    vm.runInNewContext(fs.readFileSync(path.join(PORTAL, file), "utf8"), context);
  }
  return window.SFBenchmarkPage;
}

function makePage() {
  return { desc: makeNode("p"), fold: makeNode("div"), overview: Object.assign(makeNode("div"), { hidden: true }) };
}

test("a benchmark with an overview shows its summary where the description was, and the overview under it", () => {
  const page = makePage();
  loadPage().showBenchmarkText(enigmaEval(), page.desc, page.fold, page.overview);

  assert.equal(page.desc.textContent, "Puzzle-hunt puzzles with no stated instructions.");
  assert.equal(page.fold.classes.has("has-overview"), true);
  assert.equal(page.overview.hidden, false);
  assert.deepEqual(
    withClass(page.overview, "board-overview__fact").map((fact) => fact.children.map((part) => part.textContent)),
    [
      ["Cases", "1,161"],
      ["Graded by", "code, exact match"],
      ["Attempts", "1 per Case"],
    ]
  );
  assert.equal(
    withClass(page.overview, "board-overview__caveat")[0].children[1].textContent,
    "Not comparable to the paper: its numbers are on the first release."
  );
  assert.deepEqual(
    withClass(page.overview, "board-overview__title").map((title) => title.textContent),
    ["What it tests", "Licences", "Answer format", "Sources"]
  );
  assert.equal(withClass(page.overview, "board-overview__canary")[0].children[1].textContent, "enigmaeval:6h1k:26b5c67b");
});

test("the folds share one name, so opening one closes the one that was open", () => {
  // WHY: the leaderboard table sits under the overview. Exclusive folds keep it at most one
  // fold's height away, however many a reader opens in turn.
  const page = makePage();
  loadPage().showBenchmarkText(enigmaEval(), page.desc, page.fold, page.overview);
  const folds = withClass(page.overview, "board-overview__fold");
  assert.equal(folds.length, 4);
  assert.deepEqual([...new Set(folds.map((fold) => fold.attrs.name))], ["benchmark-overview"]);
  assert.equal(
    folds.some((fold) => "open" in fold.attrs),
    false
  );
});

test("an example reply is drawn as text with a tick or a cross and the words for it", () => {
  // WHY the words: the mark alone is colour and shape; "Counts" / "Scores 0" is what a screen
  // reader and a colour-blind reader get.
  const page = makePage();
  loadPage().showBenchmarkText(enigmaEval(), page.desc, page.fold, page.overview);
  const rows = withClass(page.overview, "board-overview__examples")[0].children;
  assert.deepEqual(
    rows.map((row) => [row.children[0].className, row.children[1].textContent, row.children[2].textContent]),
    [
      ["markbox sm markbox--ok", "<answer>sun</answer>", "Counts"],
      ["markbox sm markbox--bad", "SUN", "Scores 0"],
      ["markbox sm markbox--bad", "The answer is sun.", "Scores 0"],
    ]
  );
});

test("only an http(s) address becomes a source link, checked by the portal's real link check", () => {
  const benchmark = enigmaEval();
  benchmark.provenance.homepage_url = "javascript:alert(1)";
  benchmark.dataset_url = "https://user:secret@example.org/data";
  const page = makePage();
  loadPage().showBenchmarkText(benchmark, page.desc, page.fold, page.overview);
  const anchors = walk(page.overview).filter((node) => node.tag === "a");
  assert.deepEqual(
    anchors.map((anchor) => [anchor.textContent, anchor.attrs.href, anchor.attrs.rel]),
    [["Paper", "https://arxiv.org/abs/2502.08859", "noopener noreferrer"]]
  );
});

test("a benchmark without an overview shows its description as before and an empty, hidden overview", () => {
  const page = makePage();
  const show = loadPage().showBenchmarkText;
  // First a benchmark with an overview, then one without: the revision switch redraws in place,
  // so nothing of the first may be left behind.
  show(enigmaEval(), page.desc, page.fold, page.overview);
  const plain = enigmaEval();
  delete plain.overview;
  show(plain, page.desc, page.fold, page.overview);

  assert.equal(page.desc.textContent, "The long paragraph the page printed before.");
  assert.equal(page.fold.classes.has("has-overview"), false);
  assert.equal(page.overview.hidden, true);
  assert.equal(page.overview.children.length, 0);
});

test("clearing a pending revision removes its old facts and fetching it again restores them", () => {
  const page = makePage();
  const api = loadPage();
  const show = (benchmark) => api.showBenchmarkText(benchmark, page.desc, page.fold, page.overview);
  show(enigmaEval());
  show(null);
  assert.equal(page.fold.hidden, true);
  assert.equal(page.desc.textContent, "");
  assert.equal(page.overview.hidden, true);
  assert.equal(page.overview.children.length, 0);
  show(enigmaEval());
  assert.equal(page.fold.hidden, false);
  assert.equal(page.overview.hidden, false);
});

test("overview summaries remain fully visible when they exceed three lines", () => {
  const page = makePage();
  const api = loadPage();
  const button = makeNode("button");
  button.addEventListener = () => {};
  page.desc.scrollHeight = 110;
  page.desc.clientHeight = 83;
  const sync = api.initDescriptionFold(page.fold, page.desc, button);
  api.showBenchmarkText(enigmaEval(), page.desc, page.fold, page.overview);
  sync(!page.overview.hidden);
  assert.equal(page.fold.classes.has("is-clamped"), false);
  assert.equal(button.hidden, true);
});

test("mixed portal versions fall back to the full description and can clear it on switch", () => {
  const page = makePage();
  const benchmark = enigmaEval();
  for (const [logic, node] of [[{ ...L, overviewModel: undefined }, page.overview], [L, null]]) {
    const { showBenchmarkText } = loadPage(logic);
    showBenchmarkText(benchmark, page.desc, page.fold, node);
    assert.equal(page.desc.textContent, benchmark.description);
    assert.equal(page.fold.classes.has("has-overview"), false);
    assert.equal(page.overview.hidden, true);
    showBenchmarkText(null, page.desc, page.fold, node);
    assert.equal(page.fold.hidden, true);
  }
});

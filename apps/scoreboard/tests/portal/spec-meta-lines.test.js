/* Tests for the lines the per-submission page shows above its history: no reproduced count.
 *
 * Runs on Node's built-in runner, named explicitly in the scoreboard gate line and in
 * scoreboard-tests.yml like the sibling portal suites. Loads the REAL main.js and spec.js into a
 * `vm` context behind a small fake DOM and serves the score detail the page reads.
 *
 * The page no longer shows how many times a score was reproduced (the owner decided the count is
 * not displayed; the API still returns `reproduction_count`). The checks compare the WHOLE list of
 * lines the page added, so any extra line, the count included, fails them.
 */
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const PORTAL = path.join(__dirname, "..", "..", "portal");
const PAGE = "https://board.test/spec.html?benchmark=hle&spec=spec-1";
const SCORE_ID = "11111111-1111-1111-1111-111111111111";
const PAPER = "https://arxiv.org/abs/2610.01234";
const EDITED = "2026-10-06T12:30:00Z";

function makeNode(tag) {
  const handlers = {};
  const node = {
    tag,
    children: [],
    attrs: {},
    className: "",
    hidden: false,
    textContent: "",
    parentNode: null,
    get firstChild() {
      return this.children[0] || null;
    },
    appendChild(child) {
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
    addEventListener(name, callback) { (handlers[name] ||= []).push(callback); },
    fire(name) { for (const callback of handlers[name] || []) callback({ target: this }); },
    querySelector() {
      return null;
    },
  };
  return node;
}

async function renderSpecPage(score, specId = "spec-1") {
  const page = new URL(PAGE);
  page.searchParams.set("spec", specId);
  const requests = [];
  const writes = [];
  const ids = {};
  for (const id of [
    "spec-status",
    "spec-content",
    "spec-id",
    "spec-benchmark",
    "back-link",
    "history-body",
    "best-score",
    "submission-count",
    "run-region",
  ]) {
    ids[id] = makeNode("div");
  }
  const bodies = {
    "/v1/benchmarks": { benchmarks: [{ id: "hle", display_name: "HLE" }] },
    ["/v1/leaderboard/hle/history?spec_id=" + encodeURIComponent(specId) + "&limit=20"]: {
      submissions: [
        {
          id: SCORE_ID,
          submitted_at: "2026-10-06T12:00:00Z",
          submitted_by: "alice",
          authors: ["alice"],
          score: 0.5,
          total_questions: 10,
        },
      ],
    },
    // The portal reads score detail anonymously (e003f254a).
    ["/v1/public/scores/" + SCORE_ID]: score,
  };
  const context = {
    URL,
    URLSearchParams,
    Promise,
    JSON,
    Math,
    setTimeout,
    navigator: { clipboard: { writeText: async (text) => { writes.push(text); } } },
    console,
    document: {
      readyState: "complete",
      title: "",
      createElement: makeNode,
      createTextNode: (text) => ({ textContent: String(text) }),
      getElementById: (id) => ids[id] || null,
      addEventListener() {},
    },
    fetch: async (url) => {
      requests.push(new URL(url, PAGE));
      const key = url.replace("https://board.test", "");
      if (!(key in bodies) || bodies[key] === null) return { ok: false, status: 404, text: async () => "" };
      return { ok: true, status: 200, text: async () => JSON.stringify(bodies[key]) };
    },
    location: {
      href: page.href,
      search: page.search,
      protocol: "https:",
      origin: "https://board.test",
    },
  };
  context.window = context;
  vm.createContext(context);
  for (const file of ["leaderboard-logic.js", "main.js", "run-menu.js", "spec.js"]) {
    vm.runInContext(fs.readFileSync(path.join(PORTAL, file), "utf8"), context, { filename: file });
  }
  await new Promise((resolve) => setTimeout(resolve, 25));
  return { content: ids["spec-content"], portal: context.ScorePortal, ids, requests, writes };
}

const LAST = "2026-10-07T08:00:00Z";

test("a reproduced score adds no line to the page", async () => {
  const { content } = await renderSpecPage({
    id: SCORE_ID,
    url4_expression: "url4://x",
    reproduction_count: 3,
    last_reproduced_at: LAST,
  });

  assert.deepEqual(content.children, []);
});

test("beside a paper link and an edit time, only those two lines render", async () => {
  const { content, portal } = await renderSpecPage({
    id: SCORE_ID,
    url4_expression: "url4://x",
    paper_url: PAPER,
    metadata_updated_at: EDITED,
    reproduction_count: 4,
    last_reproduced_at: LAST,
  });

  const lines = content.children.map((line) => ({
    className: line.className,
    texts: [line.textContent, ...line.children.map((child) => child.textContent)],
  }));
  assert.deepEqual(lines, [
    { className: "meta mono", texts: ["Paper: ", PAPER] },
    { className: "meta mono", texts: ["Metadata edited " + portal.formatDate(EDITED)] },
  ]);
});


for (const specId of [
  "OpenRouter Auto Router Beta - 537/541 graded (partial) - 2026-11-25",
  "模型/50%?part=1#result",
  "recipe%2Fversion",
  "external-results/123e4567-e89b-12d3-a456-426614174000",
]) {
  test("history page preserves the recipe in a query parameter: " + specId, async () => {
    const { ids, requests } = await renderSpecPage({ id: SCORE_ID, url4_expression: "url4://x" }, specId);
    const history = requests.filter((url) => url.pathname === "/v1/leaderboard/hle/history");
    assert.equal(history.length, 1);
    assert.equal(history[0].searchParams.get("spec_id"), specId);
    assert.equal(history[0].searchParams.get("limit"), "20");
    assert.equal(ids["spec-id"].textContent, specId);
    assert.equal(ids["spec-content"].hidden, false);
    assert.equal(ids["history-body"].children.length, 1);
  });
}


function descendants(node) {
  return [node, ...(node.children || []).flatMap(descendants)];
}

for (const capture of ["complete", "partial", null]) {
  test("history Run menu uses newest score detail, capture=" + capture, async () => {
    const expression = "url4://latest/model?value=1&question=hello";
    const frozenCopy = "123e4567-e89b-12d3-a456-426614174000";
    const { ids, requests, writes } = await renderSpecPage({
      id: SCORE_ID, spec_id: "spec-1", url4_expression: expression,
      capture_status: capture, frozen_copy_id: frozenCopy, paper_url: PAPER, authors: null,
    });
    const region = ids["run-region"];
    assert.equal(region.hidden, false);
    assert.equal(region.children[0].tag, "div");
    const nodes = descendants(region);
    const byLabel = label => nodes.find(n => n.attrs?.["aria-label"] === label);
    const replay = byLabel("Copy replay code for spec-1");
    assert.ok(byLabel("Run spec-1"));
    assert.equal(Boolean(replay.disabled), capture !== "complete");
    const model = byLabel("Copy model code for spec-1");
    model.fire("click");
    await Promise.resolve();
    assert.deepEqual(writes, [require("../../portal/leaderboard-logic.js").runModelSnippet(expression)]);
    assert.equal(model.textContent, "Copied");
    assert.equal(nodes.filter(n => n.tag === "details").length, capture === "complete" ? 4 : 3);
    assert.equal(requests.filter(u => u.pathname === "/v1/public/scores/" + SCORE_ID).length, 1);
    assert.equal(requests.filter(u => u.pathname === "/v1/leaderboard/hle").length, 0);
    if (capture === "complete") {
      replay.fire("click");
      await Promise.resolve();
      assert.equal(writes[1], require("../../portal/leaderboard-logic.js").reproduceSnippet(frozenCopy));
    }
    const edit = byLabel("Copy edit code for submission " + SCORE_ID);
    edit.fire("click");
    await Promise.resolve();
    const preview = byLabel("Full Python for Edit submission").textContent;
    assert.equal(writes.at(-1), preview);
    assert.equal(preview, [
      "from screamingface import leaderboards",
      "",
      "# Uncomment and fill in the fields you want to change.",
      "leaderboards.edit(",
      '    "' + SCORE_ID + '",',
      '    # Public credits: "alice"',
      "    # Replace each ... with that author's full email in quotes.",
      "    # authors=[...],",
      "    # paper_url=" + JSON.stringify(PAPER) + ",",
      ")",
    ].join("\n"));
  });
}

test("complete capture without a frozen copy keeps replay unavailable", async () => {
  const { ids } = await renderSpecPage({ id: SCORE_ID, url4_expression: "url4://latest", capture_status: "complete" });
  const replay = descendants(ids["run-region"]).find(n => n.attrs?.["aria-label"] === "Copy replay code for spec-1");
  assert.ok(replay);
  assert.equal(replay.disabled, true);
});


test("unreadable public detail leaves an explicit paper URL prompt in the edit preview", async () => {
  const { ids, requests, writes } = await renderSpecPage(null);
  const nodes = descendants(ids["run-region"]);
  const preview = nodes.find(n => n.attrs?.["aria-label"] === "Full Python for Edit submission").textContent;
  assert.equal(preview, [
    "from screamingface import leaderboards",
    "",
    "# Uncomment and fill in the fields you want to change.",
    "leaderboards.edit(",
    '    "' + SCORE_ID + '",',
    '    # Public credits: "alice"',
    "    # Replace each ... with that author's full email in quotes.",
    "    # authors=[...],",
    "    # Saved paper URL unavailable.",
    '    # paper_url=input("New paper URL: "),',
    ")",
  ].join("\n"));
  nodes.find(n => n.attrs?.["aria-label"] === "Copy edit code for submission " + SCORE_ID).fire("click");
  await Promise.resolve();
  assert.equal(writes.at(-1), preview);
  assert.equal(requests.filter(u => u.pathname.startsWith("/v1/scores/")).length, 0);
});
